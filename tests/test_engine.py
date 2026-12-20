import json
from dataclasses import replace

import pytest

from ledger import archive
from ledger.engine import calculate
from ledger.model import Row


def bill(order="A", **kw):
    row = Row(
        "支付宝",
        "d" + order,
        2,
        "2026-03-30 10:00:00",
        "餐饮美食",
        "小店",
        "午餐",
        "支出",
        10000,
        "信用卡",
        "交易成功",
        order,
        "",
        account="1",
        member="甲",
        label="A",
    )
    return replace(row, **kw)


def refund(order="A_1", amount=3000, **kw):
    return replace(
        bill(order, status="退款成功", direction="收入", cents=amount, time="2026-04-02 10:00:00"), **kw
    )


def run(*rows, **cfg):
    result = calculate(list(rows), cfg, {})
    assert len(result.details) == len(rows)
    assert sorted(d["入账净额"] for d in result.details if d["入账净额"] is not None) == sorted(
        v[4] for v in result.entries.values()
    )
    return result


def amount(r):
    assert len(r.entries) == 1
    return next(iter(r.entries.values()))[4]


def pair():
    return bill(direction="不计收支", method="亲情卡"), bill(
        "B", kind="亲友代付", product="亲情卡", merchant="A", account="2", member="乙"
    )


def decision(r):
    return json.loads(r.issues[0]["JSON 示例"])


def test_family():
    a, b = pair()
    x = refund()
    y = refund("B*1", account="2", member="乙", merchant="A")
    r = run(a, b, x, y, replace(x, source="second"))
    assert amount(r) == 7000 and not r.issues
    assert next(iter(r.entries.values()))[5] == "甲"
    assert not run(
        replace(a, status="交易关闭"), b, replace(x, cents=10000), replace(y, cents=10000)
    ).entries
    assert not run(a, b, x, replace(y, cents=4000)).entries
    assert amount(run(a, b, y)) == 7000
    assert not run(b).entries
    choice = decision(run(b))
    choice["动作"] = "确认家里替外人付"
    assert amount(run(b, y, 核对决定=[choice])) == 7000
    choice = decision(run(a))
    choice["动作"] = "确认外人替家里付"
    r = run(a, x, 核对决定=[choice])
    assert not r.entries and not r.issues


def test_multiple():
    assert amount(run(bill(), refund("A*2", 2000), refund())) == 5000
    assert len(run(bill(), bill("B")).entries) == 2
    assert run(refund()).issues
    r = run(bill(), refund(amount=11000))
    assert r.issues and not r.entries
    assert amount(run(bill(), refund("AA_1"))) == 10000


def test_wx():
    a = bill(platform="微信", status="已退款(¥30.00)", exported="2026-04-03 12:00:00")
    x = refund("X", platform="微信", kind="小店-退款", status="已退款")
    assert amount(run(a, x)) == 7000
    r = run(a, replace(a, order="B"), x)
    assert len(r.entries) == 2 and r.issues
    assert amount(run(a, x, replace(x, order="Y", merchant="A", time="2026-05-01 12:00:00"))) == 4000
    assert not run(a, replace(x, cents=4000, merchant="A")).entries
    assert not run(replace(a, status="对方已退还")).entries


def test_manual_refund():
    x = refund("XX")
    c = decision(run(x))
    key = next(iter(run(bill()).entries))
    c["目标编号"] = key
    assert amount(run(bill(), x, 核对决定=[c])) == 7000
    assert amount(run(bill(), x, 核对决定=[dict(c, 启用=False)])) == 10000
    t = next(iter(run(bill("B")).entries))
    r = run(bill(), bill("B"), bill("C"), x, 核对决定=[c, dict(c, 目标编号=t)])
    assert amount(r) == 10000 and {key, t} <= r.held


def test_versions():
    a = bill(platform="微信", exported="2026-04-01 00:00:00")
    b = replace(a, status="已退款(¥30.00)", exported="2026-04-02 00:00:00")
    assert amount(run(b, a)) == 7000
    assert not run(a, b, replace(a, exported="2026-04-03 00:00:00")).entries
    c = replace(a, cents=700)
    r = run(a, c)
    assert not r.entries
    choice = decision(r)
    choice["目标编号"] = next(d["版本编号"] for d in r.details if d["原金额"] == 700)
    assert amount(run(c, a, 核对决定=[choice])) == 700
    assert not run(c, a, b, 核对决定=[choice]).entries


def test_transfer_and_card():
    a = bill(platform="微信", kind="转账", party="B", method="亲属卡", status="对方已收钱")
    payer = replace(
        a, kind="亲属卡交易", account="2", member="乙", label="B", method="零钱", status="支付成功"
    )
    b = replace(
        payer,
        order="Y",
        kind="转账",
        party="A",
        direction="收入",
        time="2026-03-30 10:56:04",
        status="已存入零钱",
    )
    r = run(a, b, payer)
    assert not r.entries and not r.issues
    assert amount(run(replace(a, party="外"), payer)) == 10000
    assert run(a, payer).issues


@pytest.mark.parametrize(
    "kw",
    [
        {"status": "交易失败"},
        {"status": "还款成功"},
        {"direction": "不计收支"},
        {"cents": 0},
        {"kind": "投资理财", "product": "基金赎回"},
    ],
)
def test_excluded(kw):
    r = run(bill(**kw))
    assert not r.entries and not r.issues


def test_category():
    a = bill(kind="信用借还", product="金融服务费")
    r = run(a)
    key, v = next(iter(r.entries.items()))
    assert v[3] == "财税"
    cfg = {"编号": "C", "字段": "商品", "方式": "包含", "方向": "支出", "值": "服务", "分类": "家用"}
    assert run(a, 分类规则=[cfg]).entries[key][3] == "家用"
    bad = run(a, 分类规则=[cfg, dict(cfg, 分类="娱乐")])
    assert bad.entries[key][3] == "其他" and bad.issues
    c = {
        "对象编号": key,
        "证据指纹": r.details[0]["证据指纹"],
        "动作": "单笔改分类",
        "方向": "支出",
        "分类": "购物",
    }
    assert run(a, refund(), 分类规则=[cfg], 核对决定=[c]).entries[key][3] == "购物"
    assert (
        next(iter(run(bill(kind="其他", direction="收入", product="活动红包")).entries.values()))[3]
        == "其他收入"
    )


def test_repeated_source_and_merchant_topup():
    a = bill(kind="商户消费", product="门店余额充值")
    r = run(a, a)
    assert amount(r) == 10000
    assert sum(d["处理结果"] == "重复版本" for d in r.details) == 1


def test_card_override_and_suspended_previous():
    a, b = pair()
    solo = run(b)
    c = decision(solo)
    c.update(动作="指定成员", 成员编号="m")
    cfg = {"成员": [{"编号": "m", "姓名": "甲"}], "核对决定": [c]}
    r = run(b, **cfg)
    assert amount(r) == 10000 and next(iter(r.entries.values()))[5] == "甲"
    assert amount(run(a, b, **cfg)) == 10000
    r = run(a, replace(b, cents=1))
    assert not r.entries and len(r.held) == 2


@pytest.mark.parametrize("locked", [True, False])
def test_late_consumer_keeps_payer_ledger_id(locked):
    consumer, payer = pair()
    choice = dict(decision(run(payer)), 动作="指定成员", 成员编号="m")
    cfg = {"成员": [{"编号": "m", "姓名": "甲"}], "核对决定": [choice]}
    state = {"entries": run(payer, **cfg).entries}
    (key,) = state["entries"]
    archive.refresh(state)
    group = "新增支出"
    token = archive.versions(state)[group]
    if locked:
        archive.lock_group(state, group, token)
    else:
        archive.confirm(state, {group: token})
    for amount in (0, 3000, 3000, 10000, 10000):
        rows = [payer, consumer] + ([refund(amount=amount)] if amount else [])
        result = calculate(rows, cfg, state)
        assert not result.issues
        assert {d["事件编号"] for d in result.details} == {key}
        assert len({d["对象编号"] for d in result.details}) == len(rows)
        assert {k: v[4] for k, v in result.entries.items()} == (
            {key: 10000 - amount} if amount < 10000 else {}
        )
        state.update(entries=result.entries, links=result.links)
        archive.refresh(state)
        if locked:
            assert archive.versions(state)[group] == token
            archive.confirm(state, {group: token})
            locked = False
        assert not state["pending"][group]
        assert state["pending"]["旧账更正"] == {key: result.entries.get(key)}


@pytest.mark.parametrize("source", ["entries", "seen", "archived", "locked"])
def test_card_identity_when_only_one_state_record_survives(source):
    consumer, payer = pair()
    choice = dict(decision(run(payer)), 动作="指定成员", 成员编号="m")
    cfg = {"成员": [{"编号": "m", "姓名": "甲"}], "核对决定": [choice]}
    solo = run(payer, **cfg).entries
    prior = {"entries": solo, "seen": list(solo), "archived": solo, "locked": {"新增支出": solo}}
    result = calculate([consumer, payer, refund()], cfg, {source: prior[source]})
    assert result.entries.keys() == solo.keys() and amount(result) == 7000
    assert next(iter(result.entries.values()))[5] == consumer.member


def test_transfer_alias():
    a = bill(kind="转账", counter="peer")
    cfg = {"成员": [{"编号": "m", "姓名": "甲", "账户": [{"平台": "支付宝", "账号": "peer"}]}]}
    assert not run(a, **cfg).entries
    assert amount(run(replace(a, kind="商户消费"), **cfg)) == 10000


def test_unsupported_and_exclusion():
    a = bill(status="未知")
    c = decision(run(a))
    c.update(方向="收入", 成员编号="m")
    assert amount(run(a, 成员=[{"编号": "m", "姓名": "乙"}], 核对决定=[c])) == 10000
    c.update(动作="排除", 说明="测试")
    r = run(a, 核对决定=[c])
    assert not r.entries and not r.issues
    c.update(证据指纹="bad")
    assert run(a, 核对决定=[c]).issues


def test_missing_order_distinct_evidence():
    a = bill("/", merchant="/")
    b = replace(a, source="second")
    r = run(a, b)
    assert not r.entries and len(r.issues) == 2
    c = decision(r)
    assert amount(run(a, b, 核对决定=[c])) == 10000
    r = run(a, bill("valid"))
    assert r.issues and amount(r) == 10000
    assert amount(run(replace(a, merchant="m"), replace(b, merchant="m"))) == 10000


def test_duplicate_by_decision_cycle():
    a, b = bill(), bill("B")
    r = run(a, b)
    c, d = [
        {"对象编号": x["事件编号"], "证据指纹": x["证据指纹"], "动作": "指定重复行的主单"}
        for x in r.details
    ]
    c["目标编号"], d["目标编号"] = d["对象编号"], c["对象编号"]
    assert not run(a, b, 核对决定=[c, d]).entries


def test_manual_card_pair():
    a, b = pair()
    b = replace(b, merchant="")
    r = run(a, b)
    assert not r.entries
    choice = next(json.loads(i["JSON 示例"]) for i in r.issues if i["建议动作"] == "指定代付对应的消费单")
    assert amount(run(a, b, 核对决定=[choice])) == 10000


@pytest.mark.parametrize("status", ["已取消", "未知", "退款失败"])
def test_invalid_wx_refund_evidence(status):
    a = bill(platform="微信", status="支付成功")
    x = refund("X", platform="微信", kind="小店-退款", status=status, merchant="A")
    r = run(a, x)
    assert (not r.entries and r.issues) or amount(r) == 10000


def test_wechat_later_unlinked_same_shop():
    a = bill(platform="微信", status="已退款(¥30.00)", exported="2026-04-03 12:00:00")
    x = refund("X", platform="微信", kind="小店-退款", status="已退款", time="2026-05-01 12:00:00")
    r = run(a, x)
    assert amount(r) == 7000 and r.issues
    c = decision(r)
    c["目标编号"] = next(iter(r.entries))
    assert amount(run(a, x, 核对决定=[c])) == 4000


def test_prior_history_link_explicit_exclusion():
    a = bill()
    h = bill("H1", platform="历史", product="小店午餐", kind="家用")
    r = run(a, h)
    key = next(iter(r.links))
    c = {"动作": "排除", "对象编号": key, "证据指纹": r.details[0]["证据指纹"], "说明": "误录"}
    for _ in range(2):
        r = calculate([a, h], {"核对决定": [c]}, {"entries": r.entries, "links": r.links})
        assert not r.entries and r.links == {key: "H1"}
        assert all(x["入账净额"] is None for x in r.details)
        assert any(x["处理结果"] == "排除" for x in r.details)
    assert list(run(a, h, 核对决定=[c]).entries) == ["H1"]


def test_wechat_refund_status_with_currency():
    a = bill(platform="微信", status="已退款(¥30.00)", exported="2026-04-03 12:00:00")
    x = refund("X", platform="微信", kind="小店-退款", status="已退款¥30.00")
    r = run(a, x)
    assert amount(r) == 7000 and not r.issues
    assert run(a, replace(x, status="已退款¥50.00")).issues
