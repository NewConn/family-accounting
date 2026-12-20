import json

from ledger.model import Result, Row, detail
from ledger.reconcile import merge


def item(key, amount=10000, name="甲", time="2026-03-30 10:36:00", desc="海边便利店"):
    return Row(
        "历史" if key.startswith("H") else "手工",
        "digest",
        2,
        time,
        "家用",
        "",
        desc,
        "支出",
        amount,
        "",
        "",
        key,
        "",
        member=name,
    )


def base(net=10000):
    r = item("P1", time="2026-03-30 10:36:16")
    r.platform = "微信"
    r.party = "海边便利店"
    return Result(
        {"P1": [r.party, r.time, "支出", "家用", net, r.member]},
        [detail(r, "P1", "有效", "入账主行", net, 10000 - net)],
    )


def test_history():
    r = base()
    merge(r, [item("H1")], {}, {})
    assert list(r.entries) == ["H1"]
    assert r.links["P1"] == "H1"
    assert sum(d["入账净额"] or 0 for d in r.details) == 10000
    p = {"entries": r.entries, "links": r.links}
    r = base(7000)
    merge(r, [item("H1")], {}, p)
    assert r.entries["H1"][4] == 7000
    r = base(0)
    r.entries.clear()
    r.details[0].update(入账净额=None, 处理结果="全额对冲主行")
    merge(r, [item("H1")], {}, p)
    assert r.entries == {}


def test_manual_duplicate_confirmation():
    r = base()
    merge(r, [item("M1")], {}, {})
    assert not r.entries and r.issues
    opt = json.loads(r.issues[0]["JSON 示例"])
    assert opt["动作"] == "关联已有流水"
    r = base()
    merge(r, [item("M1")], {"核对决定": [opt]}, {})
    assert list(r.entries) == ["M1"]
    assert r.links["P1"] == "M1"


def test_retain_explicit_manual_values():
    rows = [item("M1", desc="午餐"), item("M2", desc="餐费")]
    first = Result()
    merge(first, rows, {}, {})
    decision = json.loads(next(q for q in first.issues if q["对象编号"] == "M2")["JSON 示例"])
    decision.update(主记录="M1", 目标编号="M1")
    result = Result()
    merge(result, rows, {"核对决定": [decision]}, {})
    assert result.entries["M1"][0] == "午餐"


def test_manual_history_link_keeps_platform_refunds():
    rows = [item("H1"), item("M1")]
    first = base()
    merge(first, rows, {}, {})
    choice = json.loads(first.issues[0]["JSON 示例"])
    assert choice["对象编号"] == "M1" and choice["目标编号"] == "H1"
    for state in ({}, {"entries": first.entries, "links": first.links}):
        for net in (10000, 10000, 7000, 7000, 0, 0):
            r = base(net)
            if not net:
                r.entries.clear()
                r.details[0].update(入账净额=None, 处理结果="全额对冲主行")
            merge(r, rows, {"核对决定": [choice]}, state)
            assert not r.issues and not r.held
            assert r.links == {"P1": "H1", "M1": "H1"}
            assert {k: v[4] for k, v in r.entries.items()} == ({"H1": net} if net else {})
            assert sum(d["入账净额"] or 0 for d in r.details) == net
            state = {"entries": r.entries, "links": r.links}


def test_manual_history_link_competing_orders_keep_last_net():
    rows = [item("H1"), item("M1")]
    first = base()
    merge(first, rows, {}, {})
    config = {"核对决定": [json.loads(first.issues[0]["JSON 示例"])]}
    last = base(7000)
    merge(last, rows, config, {"entries": first.entries, "links": first.links})
    state = {"entries": last.entries, "links": last.links}
    for _ in range(2):
        r = base()
        r.details.append(dict(r.details[0], 事件编号="P2", 主记录="P2"))
        r.entries["P2"] = r.entries["P1"].copy()
        merge(r, rows, config, state)
        assert {"P1", "P2", "H1"} <= r.held
        assert r.entries == last.entries
        assert sum(d["入账净额"] or 0 for d in r.details) == 7000
        state = {"entries": r.entries, "links": r.links}


def test_ambiguous():
    r = base()
    merge(r, [item("H1"), item("H2")], {}, {})
    assert set(r.entries) == {"H1", "H2"}
    assert r.issues and "P1" in r.held


def test_unknown_no_guess():
    r = base()
    merge(r, [item("H1", name="未标明")], {}, {})
    assert r.entries["H1"][-1] == "未标明"
    assert "P1" not in r.entries
    assert r.issues


def test_keep_both():
    r = base()
    merge(r, [item("M1")], {}, {})
    opt = json.loads(r.issues[0]["JSON 示例"])
    opt["动作"] = "确认是另一笔"
    r = base()
    merge(r, [item("M1")], {"核对决定": [opt]}, {})
    assert len(r.entries) == 2 and not r.issues


def test_held_does_not_erase_prior():
    r = base()
    old = r.entries.copy()
    r.entries.clear()
    r.held.add("P1")
    r.details[0].update(处理结果="待核对", 入账净额=None)
    merge(r, [], {}, {"entries": old})
    assert r.entries == old and r.details[0]["入账净额"] == 10000


def test_previous_link_competes():
    r = base()
    old = {"H1": ["海边便利店", "2026-03-30 10:36:00", "支出", "家用", 7000, "甲"]}
    d = r.details[0].copy()
    d.update(事件编号="P2", 主记录="P2")
    r.details.append(d)
    r.entries["P2"] = list(r.entries["P1"])
    merge(r, [item("H1")], {}, {"entries": old, "links": {"P1": "H1"}})
    assert r.entries == old and "H1" in r.held


def test_link_target_cannot_be_used_twice():
    r = base(7000)
    d = r.details[0].copy()
    d.update(事件编号="P2", 主记录="P2", 入账净额=10000)
    r.details.append(d)
    r.entries["P2"] = list(base().entries["P1"])
    old = {"H1": ["海边便利店", "2026-03-30 10:36:00", "支出", "家用", 10000, "甲"]}
    actions = [
        {"对象编号": x["事件编号"], "动作": "关联已有流水", "证据指纹": x["证据指纹"], "目标编号": "H1"}
        for x in r.details
    ]
    merge(r, [item("H1")], {"核对决定": actions}, {"entries": old})
    assert r.held == {"H1", "P1", "P2"} and not r.links
    assert r.entries == old and sum(d["入账净额"] or 0 for d in r.details) == 10000


def test_manual_three_equal():
    r = Result()
    merge(r, [item(k) for k in ("M1", "M2", "M3")], {}, {})
    assert not r.entries and r.held == {"M1", "M2", "M3"}


def test_stale_manual_decision_keeps_prior_once():
    r = base()
    merge(r, [item("M1")], {}, {})
    config = {"核对决定": [json.loads(r.issues[0]["JSON 示例"])]}
    r = base()
    merge(r, [item("M1")], config, {})
    state = {"entries": r.entries, "links": r.links}
    assert state["links"] == {"P1": "M1"}
    for _ in range(2):
        r = base()
        merge(r, [item("M1", 9000)], config, state)
        assert r.held == {"M1", "P1"} and r.links == state["links"]
        assert r.entries == state["entries"]
        assert sum(d["入账净额"] or 0 for d in r.details) == 10000
        state = {"entries": r.entries, "links": r.links}
