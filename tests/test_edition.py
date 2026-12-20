from pathlib import Path

import pytest
from openpyxl import load_workbook

from ledger import database as db
from ledger import vault
from ledger.edition import Edition, upgrade
from ledger.exchange import increment
from ledger.portable import Portable

ROW = ["超市", "2026-03-30 18:20:00", "支出", "家用", 10000, "甲"]


def test_upgrade(tmp_path):
    old = Portable(tmp_path / "old")
    old.create()
    before = old.add(ROW)
    original = (old.root / db.DB).read_bytes()
    root = upgrade(old.root, tmp_path / "new")
    app = Edition(root)
    s = app.state()
    assert s["version"] == 3 and s["entries"] == before["entries"]
    assert (old.root / db.DB).read_bytes() == original
    assert s["finance"] == {}
    old_backup = next((root / vault.BACKUPS).glob("升级前-*.zip"))
    assert db.load(vault.restore(old_backup, tmp_path / "old_backup")) == before
    assert vault.restore(app.backup(tmp_path / "snapshot.zip"), tmp_path / "back")
    assert db.load(tmp_path / "back") == s
    with pytest.raises(ValueError):
        upgrade(old.root, root)


def test_manual_export(tmp_path):
    app = Edition(tmp_path / "账本")
    app.create()
    a = app.add(ROW)
    k = next(iter(a["entries"]))
    b = app.edit(k, [*ROW[:4], 7000, "甲"])
    assert not list(app.root.rglob("*.xlsx"))
    assert increment(b, a["batch"], b["batch"])["new"][k][4] == 7000
    assert increment(b, b["batch"], b["batch"])["changes"][k][0][4] == 10000
    path = tmp_path / "新增.xlsx"
    app.export(path, options={"mode": "delta", "start": a["batch"], "end": b["batch"]})
    with load_xlsx(path) as x:
        assert x.sheetnames == ["新增支出", "新增收入", "历史变更"]
        assert x.active["E2"].value == 70 and x.active["E2"].number_format == "#,##0.00"
    app.export(tmp_path / "all.xlsx")
    with load_xlsx(tmp_path / "all.xlsx") as x:
        assert len(x.sheetnames) == 5


def load_xlsx(path: Path):
    from contextlib import closing

    return closing(load_workbook(path))


def test_exclude_and_undo(tmp_path):
    app = Edition(tmp_path / "账本")
    app.create()
    a = app.add(ROW)
    k = next(iter(a["entries"]))
    s = app.exclude(k, "借贷本金")
    assert not s["entries"] and k in s["omitted"]
    assert app.run()["omitted"][k] == ROW
    assert app.include(k)["entries"][k] == ROW
    t = app.delete([k])
    assert app.reverse(t["batch"])["entries"][k] == ROW
    with pytest.raises(ValueError):
        app.reverse(t["batch"])


def test_release_without_value_change():
    v = [*ROW[:4], 8000, "甲"]
    s = {
        "batches": {
            "a": {"changes": {"k": [ROW, v]}, "new": {}},
            "b": {"changes": {}, "new": {}, "disputes": {"k": 8000}},
            "c": {"changes": {}, "new": {}, "disputes": {}},
        },
        "journal": [{"id": x} for x in "abc"],
    }
    assert increment(s, "a", "b")["held"] == {"k": 8000}
    assert increment(s, "c", "c")["earlier"] == "a"
    assert increment(s, "a", "c")["changes"] == {"k": [ROW, v]}


def test_financial_isolation(tmp_path):
    from ledger import finance

    app = Edition(tmp_path / "module")
    app.create()
    a = app.add(ROW)
    b = app.finance({"op": "product", "name": "工资卡", "id": "p", "amount": 3200000, "date": "2025-03-01"})
    c = app.finance({"op": "loan", "name": "周", "amount": 20000, "date": "2025-03-01"})
    with pytest.raises(ValueError):
        app.finance({"op": "draft", "date": "2025-03-01", "values": {}}, b["revision"])
    d = app.finance({"op": "snapshot", "date": "2025-05-01", "values": {"p": 3300000}})
    assert c["batch"] == a["batch"] == d["batch"]
    assert d["entries"] == a["entries"]
    assert finance.totals(d)["net"] == 3320000
    assert app.run()["finance"] == d["finance"]
    copy = Edition(upgrade(app.backup(tmp_path / "备份.zip"), tmp_path / "单独副本"))
    assert copy.state()["finance"] == d["finance"]


@pytest.mark.parametrize("decision", ["keep", "platform"])
def test_actual_release(tmp_path, decision):
    from test_flow import month

    app = Edition(tmp_path / "账本")
    s = app.run(app.preview([month(tmp_path / "消费.csv")]))
    k = next(iter(s["entries"]))
    a = app.edit(k, [*s["entries"][k][:4], 8000, "甲"])
    b = app.run(app.preview([month(tmp_path / "退.csv", True)]))
    assert increment(b, a["batch"], b["batch"])["held"] == {k: 8000}
    c = app.resolve(k, decision)
    assert increment(c, c["batch"], c["batch"])["earlier"] == a["batch"]
    expected = 8000 if decision == "keep" else 7000
    assert increment(c, a["batch"], c["batch"])["changes"][k][1][4] == expected


def test_refund_during_exclusion(tmp_path):
    from test_flow import month

    app = Edition(tmp_path / "账本")
    s = app.run(app.preview([month(tmp_path / "消费.csv")]))
    k = next(iter(s["entries"]))
    app.edit(k, [*s["entries"][k][:4], 8000, "甲"])
    app.exclude(k)
    b = app.run(app.preview([month(tmp_path / "退.csv", True)]))
    assert not b["entries"] and not b["questions"]
    c = app.include(k)
    assert not c["entries"] and k in c["restoring"] and c["questions"]
    assert app.resolve(k, "platform")["entries"][k][4] == 7000


def test_filtered_export_and_locked_excel(tmp_path, monkeypatch):
    app = Edition(tmp_path / "账本")
    app.create()
    a = app.add(ROW)
    b = app.add(["咖啡", "2026-04-01", "支出", "餐饮", 500, "乙"])
    dest = tmp_path / "筛选.xlsx"
    opts = {"mode": "subset", "keys": list(a["entries"]), "sheets": ["月度收支", "分类统计", "处理明细"]}
    app.export(dest, options=opts)
    with load_xlsx(dest) as x:
        assert x.sheetnames == ["汇总", "月度收支", "分类统计"]
        assert x.active.max_row == 2
    data = dest.read_bytes()
    orig = Path.replace

    def blocked(path, t):
        if dest == t:
            raise PermissionError()
        return orig(path, t)

    monkeypatch.setattr(Path, "replace", blocked)
    with pytest.raises(ValueError, match="占用"):
        app.export(dest)
    assert dest.read_bytes() == data and app.state()["entries"] == b["entries"]
    assert len(app.state()["exports"]) == 1


def test_undo_with_other_edits(tmp_path):
    app = Edition(tmp_path / "book")
    s = app.add(ROW)
    k = next(iter(s["entries"]))
    deleted = app.delete([k])
    b = app.add(["另一个月", "2026-07-01", "支出", "交通", 500, "乙"])
    other = next(iter(b["entries"]))
    app.edit(other, ["更正", "2026-07-01", "支出", "购物", 1500, "乙"])
    result = app.reverse(deleted["batch"])
    assert result["entries"][k] == ROW
    assert result["entries"][other][3:] == ["购物", 1500, "乙"]
    with pytest.raises(ValueError):
        app.reverse(deleted["batch"])


def test_reject_undo_changed_key(tmp_path):
    app = Edition(tmp_path / "book")
    s = app.add(ROW)
    k = next(iter(s["entries"]))
    a = app.edit(k, [*ROW[:4], 8000, "甲"])
    app.edit(k, [*ROW[:4], 7000, "甲"])
    with pytest.raises(ValueError):
        app.reverse(a["batch"])
    assert app.state()["entries"][k][4] == 7000


def test_identity_separate_and_reimport(tmp_path):
    from copy import deepcopy

    from test_flow import month

    from ledger.identity import bind

    app = Edition(tmp_path / "账本")
    s = app.create()
    bill = app.preview([month(tmp_path / "原单.csv")])[0]
    cfg = deepcopy(s["config"])
    bind(bill, cfg, "甲")
    a = app.identity(cfg)
    assert not a["files"] and not a["entries"] and not a["batches"]
    b = app.run([bill])
    assert len(b["entries"]) == 1
    assert app.run([bill])["entries"] == b["entries"]


def test_customized_books(tmp_path):
    from ledger import rules

    app = Edition(tmp_path / "账本")
    app.create()
    app.rules({"op": "category", "side": "支出", "name": "零食"})
    row = [*ROW[:3], "零食", *ROW[4:]]
    s = app.add(row)
    dest = tmp_path / "六列.xlsx"
    k = next(iter(s["entries"]))
    app.export(dest, keys=[k])
    with load_xlsx(dest) as x:
        assert x.active["D2"].value == "零食"
    app.rules({"op": "category", "side": "支出", "old": "零食", "name": "零嘴"})
    app.export(tmp_path / "完整.xlsx")
    with load_xlsx(tmp_path / "完整.xlsx") as x:
        assert x.active["D2"].value == "零嘴"
    app.export(tmp_path / "早期.xlsx", batch=s["batch"])
    with load_xlsx(tmp_path / "早期.xlsx") as x:
        assert x.active["D2"].value == "零食"
    state = app.rules({"op": "category", "side": "支出", "old": "零嘴", "active": False})
    assert "零嘴" not in rules.names(state, "支出")
    assert app.edit(k, ["改简述", *state["entries"][k][1:]])["entries"][k][3] == "零嘴"
    with pytest.raises(ValueError):
        app.add([*ROW[:3], "零嘴", *ROW[4:]])
    other = Edition(tmp_path / "空账")
    assert "零嘴" not in rules.names(other.create(), "支出", active=False)


def test_increment_intersections_and_endpoint(tmp_path):
    app = Edition(tmp_path / "book")
    s = app.add(ROW)
    k = next(iter(s["entries"]))
    a = app.edit(k, [*ROW[:4], 7000, "甲"])
    b = app.edit(k, ROW)
    c = app.delete([k])
    d = app.reverse(c["batch"])
    assert not increment(d, a["batch"], b["batch"])["changes"]
    assert not increment(d, s["batch"], c["batch"])["new"]
    assert increment(d, c["batch"], c["batch"])["changes"][k] == [ROW, None]
    assert increment(d, d["batch"], d["batch"])["changes"][k] == [None, ROW]
    assert increment(d, s["batch"], a["batch"])["new"][k][4] == 7000
    app.export(tmp_path / "delta.xlsx", options={"mode": "delta", "start": a["batch"], "end": c["batch"]})
    assert increment(app.state(), s["batch"], a["batch"])["overlap"]
    with load_xlsx(tmp_path / "delta.xlsx") as x:
        assert x["历史变更"]["A2"].value == "移除"
        assert x["历史变更"]["G2"].value == 100
        assert x["新增支出"].max_row == 1


def test_no_finance_data_in_full_export(tmp_path):
    app = Edition(tmp_path / "账本")
    app.add(["=1+2", *ROW[1:]])
    app.finance({"op": "loan", "name": "私密借款人", "date": "2025-08-10", "amount": 1500})
    app.export(tmp_path / "all.xlsx")
    with load_xlsx(tmp_path / "all.xlsx") as x:
        assert x.active["A2"].data_type == "s"
        assert x.active["B2"].number_format == "yyyy-mm-dd hh:mm"
        for sh in x:
            assert all("私密借款人" not in str(cell.value) for row in sh for cell in row)


def test_incomplete_schema_rejected(tmp_path):
    import sqlite3

    app = Edition(tmp_path / "不完整")
    app.create()
    with sqlite3.connect(app.root / db.DB) as conn:
        conn.execute("DELETE FROM meta WHERE key='finance'")
    with pytest.raises(ValueError, match="结构"):
        app.state()
