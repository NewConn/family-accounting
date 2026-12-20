import json
from copy import deepcopy

import pytest
from openpyxl import load_workbook

from ledger import finance as f
from ledger import finance_excel as excel

A, B, C, D = ["2025-01-0" + n for n in "1234"]


@pytest.fixture
def book():
    return {"book_id": "abc", "finance": {}, "entries": {"old": [1]}, "revision": 3}


def add(s, op, id, amount, day=A, **kw):
    return f.apply(s, dict(op=op, id=id, date=day, amount=amount, **kw))


def snap(s, day, **fields):
    return f.apply(s, dict(op="snapshot", date=day, **fields))


def test_same_day_correction_freezes_order(book):
    add(book, "product", "p", 5000, name="活期")
    snap(book, B, values={"p": 10000})
    with pytest.raises(ValueError):
        add(book, "balance", "p", 12000, B)
    add(book, "balance", "p", 12000, B, confirm=True)
    snap(book, C, carry=True)
    old = deepcopy(f.snapshots(book)[-1])
    snap(book, B, values={"p": 9000}, reason="早上看错")
    first, last = f.snapshots(book)
    assert first["version"] == 2 and first["net"] == 9000
    assert last == old and last["net"] == 12000 and last["rows"][0]["date"] == B
    assert f.totals(book)["net"] == 12000
    assert f.compare(first, last)[0]["delta"] == 3000
    assert len(book["finance"]["snapshots"]) == 3
    assert book["entries"] == {"old": [1]}
    f.validate(book)


def test_past_draft_close_and_missing(book):
    add(book, "product", "p", None, name="卡")
    add(book, "balance", "p", 300, C)
    f.apply(book, {"op": "draft", "date": B, "values": {"p": 0}})
    saved = json.loads(json.dumps(book, ensure_ascii=False))
    assert not f.snapshots(saved) and f.totals(saved)["net"] == 300
    with pytest.raises(ValueError):
        snap(saved, B, carry=True)
    snap(saved, B, values={"p": 0})
    assert f.snapshots(saved)[0]["net"] == 0
    add(saved, "close", "p", 0, D, confirm=True)
    snap(saved, B, values={"p": 40}, reason="历史纠错")
    assert f.totals(saved)["net"] == 0
    assert not f.inventory(saved, D)
    with pytest.raises(ValueError):
        add(saved, "balance", "p", 99, D)
    f.validate(saved)


def test_loans_separate_people_and_validate_later_payments(book):
    add(book, "loan", "one", 3000000, name="小张", side="应收")
    person = book["finance"]["loans"]["one"]["person"]
    add(book, "loan", "two", 2000000, person=person, side="应收")
    with pytest.raises(ValueError):
        add(book, "loan", "three", 5000, name="小张", side="应收")
    add(book, "loan", "three", 5000, name="小张", alias="邻居", side="应付")
    for key in ("one", "two"):
        add(book, "payment", "r" + key, 1000000, C, loan=key, interest=50000)
    t = f.totals(book)
    assert (t["people"], t["receivable"], t["payable"], t["net"]) == (1, 3000000, 5000, 2995000)
    saved = deepcopy(book)
    with pytest.raises(ValueError):
        add(book, "payment", "old", 1000001, B, loan="two")
    with pytest.raises(ValueError):
        f.apply(book, {"op": "edit_loan", "id": "two", "amount": 1, "reason": "更正"})
    with pytest.raises(ValueError):
        f.apply(book, {"op": "void_loan", "id": "two", "reason": "更正"})
    assert saved == book
    add(book, "payment", "interest", 0, B, loan="two", interest=500)
    add(book, "payment", "final", 1000000, D, loan="two")
    assert f.totals(book)["receivable"] == 2000000
    f.apply(book, {"op": "void_payment", "id": "final", "reason": "重复"})
    assert f.totals(book)["receivable"] == 3000000
    f.validate(book)


def test_opening_unknown_partial_and_revise(book):
    add(book, "product", "p", 450, name="现金")
    add(book, "loan", "one", 300, C, name="甲", side="应付", opening=True)
    with pytest.raises(ValueError):
        snap(book, B, carry=True)
    snap(book, B, carry=True, partial=True)
    old = deepcopy(f.snapshots(book)[0])
    assert old["net"] is old["debts"] is old["payable"] is None
    assert old["assets"] == 450
    f.apply(book, {"op": "edit_loan", "id": "one", "date": A, "opening": False, "reason": "补齐"})
    assert f.stale(book, old)
    snap(book, B, carry=True, reason="已补")
    assert f.snapshots(book)[0]["net"] == 150 and book["finance"]["snapshots"][0] == old
    assert f.compare(old, f.snapshots(book)[0])[-1]["delta"] is None


def test_template_and_export(book, tmp_path):
    add(book, "product", "p", 134, name="=SUM(5)")
    add(book, "loan", "one", 300, name="个人备注", side="应收")
    path = tmp_path / "盘点.xlsx"
    excel.template(path, book, B)
    wb = load_workbook(path)
    sheet = wb["盘点模板"]
    cell = sheet.cell(2, sheet.max_column)
    cell.value = 0
    wb.save(path)
    assert excel.read(path, book, B) == {"p": 0}
    for value in ("=5+5", 1.001, -1):
        cell.value = value
        wb.save(path)
        with pytest.raises(ValueError, match="2"):
            excel.read(path, book, B)
    target = tmp_path / "资产.xlsx"
    excel.write(target, book, {"kind": "assets"})
    report = load_workbook(target)
    assert report.sheetnames == ["资产明细", "负债明细", "资产汇总"]
    values = [c.value for s in report for row in s for c in row]
    assert "=SUM(5)" in values and 1.34 in values and "个人备注" not in values
    assert all(c.data_type != "f" for s in report for row in s for c in row)


def test_account_filter_and_loan_privacy(book, tmp_path):
    add(book, "product", "a", 5000000, name="活期", bank="银行", member="甲", account="借记卡", tail="1100")
    account = book["finance"]["products"]["a"]["account_id"]
    add(book, "product", "b", 10000000, name="定期", account_id=account, category="定期存款")
    assert f.totals(book)["net"] == 15000000
    assert f.totals(book)["available"] == 5000000
    add(book, "loan", "c", 1000000, name="同名", member="乙")
    add(book, "loan", "d", 2500, name="同名", alias="邻居", member="乙", note="私人")
    add(book, "payment", "p", 1000000, C, interest=50000, loan="c")
    add(book, "payment", "s", 500, C, loan="d", note="隐藏记录")
    assert f.totals(book)["receivable"] == 2000
    for kind, filters, count in [("assets", {"member": "甲"}, 2), ("loans", {"status": "已结清"}, 1)]:
        opts = excel.options(book, kind, **filters)
        assert opts["count"] == count
        target = tmp_path / f"{kind}.xlsx"
        excel.write(target, book, opts)
        report = load_workbook(target)
        values = [c.value for s in report for row in s for c in row]
        assert "私人" not in values and "隐藏记录" not in values and "同名 · 邻居" not in values
        if kind == "assets":
            assert 150000 in values and "乙" not in values
        else:
            assert 500 in values and 10000 in values and 0 in values


def test_temporal_validity_and_revisions(book, tmp_path):
    add(book, "product", "a", 200, name="活期")
    snap(book, B, carry=True)
    snap(book, D, carry=True)
    add(book, "balance", "a", 500, C)
    old = f.snapshots(book)[-1]
    assert f.stale(book, old) and old["net"] == 200
    snap(book, D, carry=True, reason="复核")
    now = f.snapshots(book)[-1]
    assert now["net"] == 500 and not f.stale(book, now)
    target = tmp_path / "快照.xlsx"
    excel.write(target, book, excel.options(book, "snapshots", ids=[old["id"], now["id"]]))
    wb = load_workbook(target)
    assert wb["盘点对比"]["F2"].value == 3
    assert wb["盘点明细"]["I3"].value.date().isoformat() == C
    restored = deepcopy(book)
    restored["finance"]["snapshots"][-1]["net"] = 0
    with pytest.raises(ValueError):
        f.validate(restored)
    for extra in ({"expected": 0}, {"book_id": "other"}):
        with pytest.raises(ValueError):
            snap(book, D, carry=True, reason="覆盖", **extra)


def test_template_checks_every_row(book, tmp_path):
    add(book, "product", "a", 100, name="现金")
    add(book, "product", "b", 100, name="现金")
    path = tmp_path / "模板.xlsx"
    excel.template(path, book, B)
    assert excel.read(path, book, B) == {"a": None, "b": None}
    wb = load_workbook(path)
    sheet = wb.active
    for col, value in [("A", "wrong"), ("B", "a"), ("B", "invalid"), ("C", C), ("F", "=1+1")]:
        cell = sheet[col + "3"]
        old = cell.value
        cell.value = value
        wb.save(path)
        with pytest.raises(ValueError, match="第 3 行"):
            excel.read(path, book, B)
        cell.value = old


def test_edit_payment_and_void(book):
    add(book, "loan", "a", 700, B, name="甲", due=C)
    add(book, "payment", "one", 400, B, loan="a")
    add(book, "payment", "two", 200, C, loan="a")
    assert f.totals(book)["overdue"] == 100
    for extra in ({"amount": 501}, {"date": A}, {"amount": 0}):
        with pytest.raises(ValueError):
            f.apply(book, dict(op="edit_payment", id="one", reason="修订", **extra))
    f.apply(book, {"op": "edit_payment", "id": "one", "amount": 500, "reason": "修订"})
    assert f.totals(book)["overdue"] == 0
    assert f.loans(book)[0]["status"] == "已结清"
    assert book["finance"]["log"][-1]["before"]["amount"] == 400
    f.validate(book)


def test_reassigned_person_marks_snapshot(book):
    from ledger.finance_forms import impact

    add(book, "loan", "a", 1000, name="甲")
    add(book, "loan", "b", 1000, name="乙")
    snap(book, B)
    before = deepcopy(book)
    frozen = f.snapshots(book)[0]
    f.apply(
        book,
        {
            "op": "edit_loan",
            "id": "a",
            "reason": "登记错人",
            "person": book["finance"]["loans"]["b"]["person"],
        },
    )
    assert f.totals(before)["net"] == f.totals(book)["net"]
    assert f.stale(book, frozen) and B in impact(before, book)
    assert f.snapshots(book)[0] == frozen


@pytest.mark.parametrize("initial", [None, 10000])
def test_same_day_later_product_not_in_revision(book, initial):
    add(book, "product", "p", 10000, name="原账户")
    snap(book, B, values={"p": 10000})
    add(book, "product", "q", initial, B, name="下午建档")
    assert not f.stale(book, f.snapshots(book)[0])
    snap(book, B, values={"p": 9000}, reason="修订早盘")
    assert [r["id"] for r in f.checklist(book, B)] == ["p"]
    assert f.snapshots(book)[0]["net"] == 9000
    assert f.totals(book)["net"] == 9000 + (initial or 0)
    add(book, "product", "r", 300, A, name="补建前一天")
    assert f.stale(book, f.snapshots(book)[0])
    snap(book, B, values={"p": 9000}, carry=True, reason="补建")
    assert f.snapshots(book)[0]["net"] == 9300
    f.validate(book)
