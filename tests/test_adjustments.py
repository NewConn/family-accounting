from dataclasses import replace

import pytest
from test_engine import bill, pair, refund

from ledger import adjustments, archive, books, database
from ledger.engine import calculate


def recalc(s, *rows):
    result = calculate(list(rows), s["config"], s)
    adjustments.apply(result, s)
    books._audit(result, [])
    s.update(
        entries=result.entries,
        details=result.details,
        questions=result.issues,
        held=sorted(result.held),
        links=result.links,
    )
    archive.refresh(s)
    return next(iter(result.entries), None)


def change(s, k, amount):
    v = s["entries"][k].copy()
    v[4] = amount
    adjustments.edit(s, k, v)


@pytest.mark.parametrize("choice,expected", [("keep", 8000), ("custom", 5000), ("platform", 7000)])
def test_refund_after_edit(choice, expected):
    s = database.fresh()
    a, b = pair()
    k = recalc(s, a, b)
    group = "新增支出"
    token = archive.versions(s)[group]
    archive.lock_group(s, group, token)
    change(s, k, 8000)
    assert s["entries"][k][4] == 10000
    x = refund()
    y = refund("B*1", account="2", member="乙", merchant="A")
    recalc(s, a, b, x, y)
    assert s["entries"][k][4] == 8000
    assert s["conflicts"][k] == {
        "original": 10000,
        "current": 8000,
        "refunded": 3000,
        "net": 7000,
        "new": 3000,
    }
    assert len(s["questions"]) == 1 and "现值已计入" in s["questions"][0]["原因"]
    archive.confirm(s, {group: token})
    assert not any(s["pending"].values())
    adjustments.resolve(s, k, choice, 5000)
    recalc(s, a, b, x, y, replace(x, source="another"))
    assert not s["questions"] and not s["conflicts"]
    assert s["pending"]["旧账更正"][k][4] == expected
    recalc(s, a, b, x, refund("A_2", 1000))
    if choice == "platform":
        assert not s["conflicts"] and s["entries"][k][4] == 6000
    else:
        assert s["conflicts"][k]["new"] == 1000
        assert s["entries"][k][4] == expected


def test_full_refund_and_edit_during_conflict():
    s = database.fresh()
    k = recalc(s, bill(), refund())
    change(s, k, 8000)
    rows = [bill(), refund(), refund("A_2", 7000)]
    recalc(s, *rows)
    assert s["conflicts"][k]["new"] == 7000
    for choice, value in [("", None), ("custom", 0), ("custom", True), ("custom", 1.5)]:
        with pytest.raises(ValueError):
            adjustments.resolve(s, k, choice, value)
    change(s, k, 4700)
    recalc(s, *rows)
    assert s["conflicts"][k]["current"] == 4700 and not any(s["pending"].values())
    adjustments.resolve(s, k, "platform")
    recalc(s, *rows)
    assert not s["entries"] and not s["questions"]


def test_fields_and_deleted_reimport():
    s = database.fresh()
    a = bill()
    k = recalc(s, a)
    v = ["改分类", "2026-05-01 10:01:02", "收入", "工作收入", 10000, "乙"]
    adjustments.edit(s, k, v)
    recalc(s, a, refund())
    v[4] = 7000
    assert s["entries"][k] == v and not s["conflicts"]
    s["archived"][k] = v
    change(s, k, 6000)
    rows = [a, refund(), refund("A_2", 500)]
    recalc(s, *rows)
    assert k in s["conflicts"]
    adjustments.delete(s, k)
    recalc(s, *rows, replace(a, source="再次导入"))
    assert not s["entries"] and not s["questions"] and not s["conflicts"]
    assert s["pending"]["旧账更正"] == {k: None}


def test_history_auto_link():
    s = database.fresh()
    h = bill("H", platform="历史", kind="购物")
    k = recalc(s, h)
    change(s, k, 8000)
    recalc(s, h, bill())
    recalc(s, h, bill(), refund())
    assert s["conflicts"][k]["net"] == 7000
    adjustments.delete(s, k)
    recalc(s, h, bill(), refund())
    assert not s["entries"] and not s["conflicts"]


def test_matching_status_and_refund_row_only_count_once():
    s = database.fresh()
    a = bill(status="已退款(30.00)", exported="2026-04-03 00:00:00")
    k = recalc(s, a)
    change(s, k, 6500)
    recalc(s, a, refund())
    assert s["entries"][k][4] == 6500 and not s["conflicts"]
    later = refund("A_2", 500, time="2026-04-04 00:00:00")
    recalc(s, a, refund(), later)
    assert s["conflicts"][k]["new"] == 500
    recalc(s, a, refund(), later, replace(later, order="A_3", source="dA_3"))
    assert s["conflicts"][k]["new"] == 1000 and len(s["questions"]) == 1


def test_explicit_duplicate_does_not_add_both_orders():
    s = database.fresh()
    a, b = bill(), bill("B")
    recalc(s, a, b)
    first, second = s["details"]
    k = first["事件编号"]
    change(s, k, 8000)
    s["config"]["核对决定"] = [
        {
            "动作": "指定合并主记录",
            "对象编号": second["事件编号"],
            "证据指纹": second["证据指纹"],
            "目标编号": k,
        }
    ]
    recalc(s, a, b, refund("A_1"), refund("B_1"))
    assert s["conflicts"][k]["net"] == 7000
    assert s["conflicts"][k]["refunded"] == 3000
    rows = [a, b, refund("A_1", 10000), refund("B_1", 10000)]
    recalc(s, *rows)
    assert s["conflicts"][k]["net"] == 0
    adjustments.resolve(s, k, "platform")
    recalc(s, *rows)
    assert not s["entries"]


def test_full_refund_after_exclusion_reversed():
    s = database.fresh()
    a = bill()
    k = recalc(s, a)
    change(s, k, 8000)
    s["config"]["核对决定"] = [
        {"动作": "排除", "对象编号": k, "证据指纹": s["details"][0]["证据指纹"], "说明": "重复"}
    ]
    recalc(s, a)
    assert not s["entries"]
    s["config"]["核对决定"].clear()
    recalc(s, a, refund(amount=10000))
    assert s["entries"][k][4] == 8000 and s["conflicts"][k]["net"] == 0
