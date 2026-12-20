from copy import deepcopy

import pytest
from test_flow import month

from ledger import database, rules
from ledger.edition import Edition
from ledger.model import CATEGORIES, Result


def tea(name="餐饮", value="喜茶", key="tea"):
    return {
        "op": "rule",
        "rule": {
            "编号": key,
            "名称": "饮品",
            "方向": "支出",
            "适用": "全部",
            "字段": "交易对方",
            "方式": "包含",
            "值": value,
            "分类": name,
            "优先级": 1,
        },
    }


def example():
    s = database.fresh()
    for i in range(17):
        k = str(i)
        s["entries"][k] = ["茶", "2026-01-01", "支出", "餐饮" if i < 3 else "其他", 1000 + i, "甲"]
        s["details"].append(
            {
                "原因": "有效交易",
                "说明": "早餐" if i < 3 else "",
                "对方": "喜茶" if i < 16 else "别家",
                "处理结果": "入账主行",
                "事件编号": k,
                "平台": "微信",
                "规则编号": "内置-餐饮" if i < 3 else "分类待完善",
            }
        )
    s["overrides"] = {"3": {"分类": "其他"}, "4": {"分类": "其他"}, "5": {"金额": 1005}}
    rules.seed(s)
    return s


def test_tea_preview():
    s = example()
    p = rules.preview(s, tea())
    assert (p["hits"], p["same"], p["protected"], len(p["changes"])) == (16, 3, 2, 11)
    assert "5" in p["changes"] and "16" not in p["changes"]
    cmd = tea() | {"selected": ["5"], "token": p["token"]}
    with pytest.raises(ValueError):
        rules.apply(example(), cmd)
    with pytest.raises(ValueError):
        rules.apply(s, cmd | {"selected": ["3"]})
    assert not s["config"]["分类规则"]
    result = Result(entries=deepcopy(s["entries"]), details=deepcopy(s["details"]))
    rules.apply(s, cmd)
    rules.freeze(s, result)
    assert s["entries"]["5"][3] == "其他"
    assert result.entries["5"][3] == "餐饮" and result.entries["6"][3] == "其他"
    s["entries"] = result.entries
    assert "5" in rules.preview(s, tea("购物", "新商户"))["changes"]
    with pytest.raises(ValueError):
        rules.apply(s, cmd)


def test_scope_and_inactive():
    a, b = example(), example()
    rules.apply(a, {"op": "category", "side": "支出", "name": "  爱好  "})
    with rules.scope(a):
        assert "爱好" in CATEGORIES["支出"]
        with rules.scope(b):
            assert "爱好" not in CATEGORIES["支出"]
        rules.apply(a, {"op": "category", "side": "支出", "old": "爱好", "active": False})
        assert "爱好" in CATEGORIES["支出"] and "爱好" not in rules.names(a, "支出")
        with pytest.raises(ValueError):
            rules.apply(a, tea("爱好"))
    assert "爱好" not in CATEGORIES["支出"]
    with pytest.raises(ValueError):
        rules.apply(a, {"op": "category", "side": "支出", "old": "其他", "active": False})


def test_conflict_and_history():
    s = example()
    rules.apply(s, tea())
    p = rules.preview(s, tea("购物", key="other"))
    assert not p["changes"] and p["conflicts"]
    rules.apply(s, tea("购物", key="other"))
    origin = rules.evaluate(s, s["details"][0], "支出")
    assert origin["conflict"] and "冲突" in origin["reason"]


def test_refund_and_rename(tmp_path):
    a = Edition(tmp_path / "账本")
    s = a.run(a.preview([month(tmp_path / "账单.csv")]))
    key = next(iter(s["entries"]))
    a.rules(tea("购物", "小店"))
    b = a.run(a.preview([month(tmp_path / "退.csv", True)]))
    assert b["entries"][key][3:5] == ["餐饮", 7000]
    a.edit(key, [*b["entries"][key][:3], "医疗", 7000, "甲"])
    c = a.rules({"op": "category", "side": "支出", "old": "医疗", "name": "健康"})
    assert c["entries"][key][3] == "健康"
    assert c["batches"][c["batch"]]["changes"][key][0][3] == "医疗"
    assert not rules.preview(c, tea("购物", "小店"))["changes"]
    assert a.run()["entries"] == c["entries"]


def test_settings_filter(qtbot, tmp_path):
    from PySide6.QtWidgets import QWidget

    from ledger.rules_ui import HistoryPreview, Settings

    host = QWidget()
    qtbot.addWidget(host)
    host.state = s = example()
    host.root = tmp_path
    page = Settings(host)
    qtbot.addWidget(page)
    page.reload()
    assert page.tabs.count() == 6 and page.rules.rowCount() == 14
    page.search.setText("购物")
    assert page.rules.rowCount() == 1
    s["entries"]["15"][5] = "乙"
    p = HistoryPreview(host, rules.preview(s, tea()), True)
    qtbot.addWidget(p)
    assert not p.selected
    p.filters[1].setCurrentText("乙")
    p.mark(True)
    assert p.selected == ["15"]


def test_history_apply_and_stale(tmp_path):
    app = Edition(tmp_path / "账本")
    app.create()
    app.rules({"op": "category", "side": "支出", "name": "饮品"})
    app.rules(tea("饮品", "小店"))
    s = app.run(app.preview([month(tmp_path / "补导.csv")]))
    key = next(iter(s["entries"]))
    assert s["entries"][key][3] == "饮品"
    cmd = tea("购物", "小店")
    p = rules.preview(s, cmd)
    cmd.update(token=p["token"], selected=[key])
    new = app.rules(cmd)
    assert new["entries"][key][3] == "购物"
    assert not new["overrides"] and "历史勾选" in rules.reason(new, key)
    with pytest.raises(ValueError):
        app.rules(cmd)
    assert app.state() == new
    again = app.run(app.preview([month(tmp_path / "退.csv", True)]))
    assert again["entries"][key][3:5] == ["购物", 7000]
    app.rules({"op": "category", "side": "支出", "old": "购物", "active": False})
    app.edit(key, ["修改简述", *again["entries"][key][1:]])
    with pytest.raises(ValueError):
        app.add(again["entries"][key])
    assert app.state()["entries"][key][3] == "购物"
    m = app.rules({"op": "category", "side": "支出", "old": "购物", "target": "饮品"})
    assert m["entries"][key][3] == "饮品" and m["config"]["分类规则"][0]["分类"] == "饮品"


def test_identification_only(tmp_path):
    from ledger.identity import bind

    app = Edition(tmp_path / "家庭账")
    s = app.create()
    bill = app.preview([month(tmp_path / "账单.csv")])[0]
    cfg = deepcopy(s["config"])
    bind(bill, cfg, "甲")
    b = app.identity(cfg)
    assert not b["entries"] and not b["files"] and not b["batches"]
    assert len(app.run([bill])["entries"]) == 1


def test_fully_offset_and_restored():
    s = example()
    item = s["entries"]["6"]
    rules.freeze(s, Result())
    s["entries"].pop("6")
    rules.apply(s, tea())
    r = Result(entries={"6": [*item[:3], "餐饮", *item[4:]]}, details=deepcopy(s["details"]))
    rules.freeze(s, r)
    assert r.entries["6"] == item


def test_category_order_and_retired_rules():
    s = example()
    rules.apply(s, {"op": "category", "side": "支出", "name": "早茶", "order": 0})
    assert rules.names(s, "支出")[0] == "早茶"
    cmd = tea("早茶")
    rules.apply(s, cmd)
    hit = rules.evaluate(s, s["details"][7], "支出")
    assert hit["rules"] == ["tea"]
    rules.apply(s, {"op": "category", "side": "支出", "old": "早茶", "active": False})
    assert not rules.evaluate(s, s["details"][7], "支出")["rules"]
    cmd["rule"]["启用"] = False
    rules.apply(s, cmd)
    rules.apply(s, {"op": "category", "side": "支出", "old": "早茶", "active": True, "order": 2})
    assert rules.names(s, "支出")[2] == "早茶"
    assert not rules.evaluate(s, s["details"][7], "支出")["rules"]


def test_entry_dialog_rule(qtbot, tmp_path):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QWidget

    from ledger.rules_ui import from_entry

    host = QWidget()
    qtbot.addWidget(host)
    host.state = example()
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().accept())
    command = from_entry(host, "0", host.state["entries"]["0"])
    assert command["rule"]["字段"] == "交易对方"
    assert command["rule"]["值"] == "喜茶"
    assert not host.state["config"]["分类规则"]


def test_conflict_new_order(tmp_path):
    app = Edition(tmp_path / "家庭账")
    app.rules(tea("家用", "小店"))
    app.rules(tea("购物", "小店", "shopping"))
    s = app.run(app.preview([month(tmp_path / "账单.csv")]))
    key = next(iter(s["entries"]))
    assert s["entries"][key][3:5] == ["其他", 10000]
    assert "冲突" in rules.reason(s, key)
    assert not s["held"]
    cmd = tea("购物", "小店", "shopping") | {"delete": True}
    p = rules.preview(s, cmd)
    after = app.rules(cmd | {"selected": [key], "token": p["token"]})
    assert after["entries"][key][3:5] == ["家用", 10000]


def test_single_decision_and_builtin_reset(tmp_path):
    app = Edition(tmp_path / "家庭账")
    s = app.run(app.preview([month(tmp_path / "餐饮.csv")]))
    key = next(iter(s["entries"]))
    d = s["details"][0]
    decision = {"对象编号": d["对象编号"], "证据指纹": d["证据指纹"], "动作": "单笔改分类", "分类": "家用"}
    changed = app.run(decisions=[decision])
    assert changed["entries"][key][3] == "家用"
    assert rules.preview(changed, tea("娱乐", "小店"))["protected"] == 1
    assert "单笔改分类" in rules.reason(changed, key)
    cfg = deepcopy(changed["config"])
    cfg["核对决定"][0]["启用"] = False
    assert app.run(config=cfg)["entries"][key][3] == "餐饮"
    app.rules(tea("家用", "别家"))
    builtin = next(r for r in s["registry"]["builtin"] if r["分类"] == "餐饮")
    new = app.rules({"op": "rule", "rule": builtin | {"启用": False}})
    assert new["entries"][key][3] == "餐饮"
    after = app.rules({"op": "reset"})
    assert after["config"]["分类规则"] == new["config"]["分类规则"]
    assert after["registry"]["builtin"] == s["registry"]["builtin"]


def test_migration_preserves_match(tmp_path):
    from ledger.edition import upgrade
    from ledger.portable import Portable

    old = Portable(tmp_path / "旧版")
    cfg = old.create()["config"]
    cfg["分类规则"].append({"方向": "支出", "字段": "商品", "方式": "包含", "值": "早餐", "分类": "交通"})
    before = old.run(old.preview([month(tmp_path / "餐饮.csv")]), config=cfg)
    current = Edition(upgrade(old.root, tmp_path / "迁移")).state()
    key = next(iter(current["entries"]))
    assert current["entries"] == before["entries"]
    assert "早餐" in rules.reason(current, key)
    assert not current["registry"]["origins"][key]["protected"]


def test_identity_cannot_leak_into_classification(tmp_path):
    app = Edition(tmp_path / "账本")
    path = month(tmp_path / "转账.csv")
    path.write_text(
        path.read_text(encoding="gb18030").replace("餐饮美食", "转账").replace("商户,早餐", "998877,早餐"),
        encoding="gb18030",
    )
    s = app.run(app.preview([path]))
    key = next(iter(s["entries"]))
    cfg = deepcopy(s["config"])
    cfg["成员"].append(
        {"姓名": "乙", "编号": "B", "账户": [{"编号": "A002", "平台": "支付宝", "账号": "998877"}]}
    )
    before = app.identity(cfg)
    after = app.rules(tea())
    assert after["entries"] == before["entries"]
    assert after["details"] == before["details"]
    assert not after["batches"][after["batch"]]["changes"]
    cmd = tea("购物", "小店")
    p = rules.preview(after, cmd)
    selected = app.rules(cmd | {"token": p["token"], "selected": [key]})
    row = before["entries"][key].copy()
    row[3] = "购物"
    assert selected["entries"] == {key: row}
    assert selected["batches"][selected["batch"]]["changes"] == {key: [before["entries"][key], row]}
    row[3] = "家用"
    assert app.edit_rule(key, row, tea("家用", "别家", "combined"))["entries"] == {key: row}


def test_category_impact_preview(qtbot):
    from ledger.rules_ui import CategoryPreview

    s = example()
    s["registry"]["origins"]["1"]["protected"] = True
    s["overrides"]["0"] = {"分类": "餐饮"}
    s["registry"]["origins"]["0"]["protected"] = True
    s["registry"]["origins"]["5"]["previous"] = s["registry"]["origins"]["2"].copy()
    s["registry"]["external"] = rules._find(s, "支出", "餐饮")
    cmd = {"op": "category", "side": "支出", "old": "餐饮", "target": "家用"}
    p = rules.category_impact(s, cmd)
    assert len(p["entries"]) == 3 and p["manual"] == 1 and p["protected"] == 1
    assert len(p["previous"]) == 1 and p["external"] and len(p["rules"]) == 1
    dialog = CategoryPreview(None, cmd, p)
    qtbot.addWidget(dialog)
    assert dialog.entries.rowCount() == 3
    assert dialog.rules.rowCount() == 2
    assert dialog.previous.rowCount() == 1


@pytest.mark.parametrize("recalculate", [False, True])
def test_migrated_single_decision_restores_prior(tmp_path, recalculate):
    from ledger.edition import upgrade
    from ledger.portable import Portable

    old = Portable(tmp_path / "旧版")
    s = old.run(old.preview([month(tmp_path / "账单.csv")]))
    key = next(iter(s["entries"]))
    d = s["details"][0]
    decision = {"对象编号": d["对象编号"], "证据指纹": d["证据指纹"], "动作": "单笔改分类", "分类": "家用"}
    old.run(decisions=[decision])
    app = Edition(upgrade(old.root, tmp_path / "迁移"))
    s = app.run() if recalculate else app.state()
    cfg = deepcopy(s["config"])
    cfg["核对决定"][0]["启用"] = False
    assert app.run(config=cfg)["entries"][key][3] == "餐饮"


def test_omitted_decision_rename(tmp_path):
    app = Edition(tmp_path / "账本")
    s = app.run(app.preview([month(tmp_path / "账单.csv")]))
    key = next(iter(s["entries"]))
    d = s["details"][0]
    decision = {"对象编号": d["对象编号"], "证据指纹": d["证据指纹"], "动作": "单笔改分类", "分类": "家用"}
    app.run(decisions=[decision])
    app.exclude(key)
    s = app.rules({"op": "category", "side": "支出", "old": "家用", "name": "家庭"})
    assert s["config"]["核对决定"][0]["分类"] == "家庭"
    assert s["omitted"][key][3] == "家庭"
    assert app.include(key)["entries"][key][3] == "家庭"


def test_paused_rule_and_reset_external():
    s = example()
    rules.apply(s, tea("购物"))
    rules.apply(s, {"op": "category", "side": "支出", "old": "购物", "active": False})
    paused = s["config"]["分类规则"][0]
    p = rules.preview(s, {"op": "rule", "rule": paused})
    assert p["hits"] == 16 and not p["changes"]
    s["details"][8]["角色"] = "家外代付"
    rules.apply(s, {"op": "category", "side": "支出", "old": "人情", "target": "家用"})
    paused = rules.preview(s, {"op": "reset"})
    assert paused["hits"] == 1 and not paused["changes"]
    rules.apply(s, {"op": "category", "side": "支出", "old": "人情", "active": True})
    p = rules.preview(s, {"op": "reset"})
    assert set(p["changes"]) == {"8"}
    assert p["changes"]["8"]["rules"] == ["家庭代付"]
