"""Per-book category registry, frozen event assignments and opt-in history previews."""

import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from uuid import uuid4

from .categories import _FIELDS, _RULES
from .model import CURRENT_BOOK, DEFAULT_CATEGORIES, Result, uid

PALETTE = [
    "#16776C",
    "#437DC0",
    "#DA9044",
    "#8466B5",
    "#C76271",
    "#228EAA",
    "#74A34E",
    "#B8683F",
    "#558B82",
    "#AC7EAC",
    "#566E99",
    "#899699",
]
FIELDS = {"party": "对方", "product": "说明", "note": "备注", "kind": "类型", "method": "支付方式"}
BUILTIN_FIELD = "备注与商品 → 对方 → 交易类型"


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _default_id(side, name):
    return "C" + uid(side, name)


def _defaults(state):
    cats = state["registry"]["categories"]
    return [
        {
            "编号": "内置-" + name,
            "名称": "内置 · " + name,
            "方向": side,
            "平台": "全部",
            "字段": BUILTIN_FIELD,
            "方式": "包含",
            "值": words,
            "优先级": i,
            "启用": True,
            "分类编号": _default_id(side, name),
            "分类": cats[_default_id(side, name)]["name"],
        }
        for side, group in _RULES.items()
        for i, (name, words) in enumerate(group.items(), 1)
    ]


def _find(s, side, name):
    return next(
        (k for k, c in s["registry"]["categories"].items() if (c["side"], c["name"]) == (side, name)), None
    )


def _primary(details):
    return {d["事件编号"]: d for d in details if d["处理结果"] in ("入账主行", "不计收支")}


def _position(cats, key, index):
    side = cats[key]["side"]
    group = [k for k, item in cats.items() if item["side"] == side and k != key]
    group.insert(max(0, index), key)
    for i, k in enumerate(group):
        cats[k]["order"] = i
    ordered = sorted(cats.items(), key=lambda item: (item[1]["side"] != "支出", item[1]["order"]))
    cats.clear()
    cats.update(ordered)


def _origin(cid, reason, ids=(), protected=False, conflict=False):
    return {"id": cid, "reason": reason, "rules": list(ids), "protected": protected, "conflict": conflict}


def _protected(s, v, reason):
    cid = _find(s, v[2], v[3])
    if not cid:
        raise ValueError(f"分类「{v[3]}」与收支方向不符。")
    return _origin(cid, reason, protected=True)


def _single(s):
    return {
        c["对象编号"]: c
        for c in s["config"]["核对决定"]
        if c["动作"] == "单笔改分类" and c.get("启用", True)
    }


def seed(s):
    if "registry" in s:
        return
    reg = s["registry"] = {"categories": {}, "origins": {}, "external": _default_id("支出", "人情")}
    for side, items in DEFAULT_CATEGORIES.items():
        for i, name in enumerate(items):
            reg["categories"][_default_id(side, name)] = {
                "name": name,
                "side": side,
                "color": PALETTE[i],
                "active": True,
                "builtin": True,
                "fallback": name == "其他",
                "order": i,
            }
    reg["builtin"] = _defaults(s)
    used = {r["编号"] for r in reg["builtin"]} | {"家庭代付", "单笔改分类", "分类待完善"}
    for i, r in enumerate(s["config"]["分类规则"]):
        k = str(r.get("编号", i))
        if k in used or not k or "、" in k:
            k = "R" + uid(i, r)
        used.add(k)
        r.update(编号=k, 分类编号=_find(s, r.get("方向"), r.get("分类")))
        r.setdefault("名称", f"自定义 {i + 1}")
    primary = _primary(s["details"])
    single = _single(s)
    # Historical rows removed by a refund or deletion can return after upgrade.
    previous = {}
    prior_categories = {}
    for item in s["journal"]:
        for key, before in item.get("before", {}).items():
            after = item.get("after", {}).get(key)
            if before and after and before[3] != after[3] and before[2] == after[2]:
                prior_categories[key] = before
        for section in ("before", "after"):
            for k, v in item.get(section, {}).items():
                if v:
                    previous[k] = v
    for key, v in (previous | s["entries"] | s.get("omitted", {})).items():
        d = primary.get(key, {})
        rule = d.get("规则编号", "")
        decision = single.get(d.get("对象编号")) or single.get(key)
        if decision and decision.get("分类") == v[3] and "分类" not in s["overrides"].get(key, {}):
            origin = _protected(s, v, "单笔改分类 · 已保护")
            prior = prior_categories.get(key)
            if d.get("平台") in ("微信", "支付宝"):
                origin["previous"] = evaluate(s, d, v[2])
            elif d.get("平台") in ("历史", "手工") and _find(s, v[2], d.get("类型")):
                origin["previous"] = _protected(s, [*v[:3], d["类型"]], "原始指定分类 · 已保护")
            if prior and origin.get("previous", {}).get("id") != _find(s, prior[2], prior[3]):
                origin["previous"] = _protected(s, prior, "旧账变更前分类 · 已保护")
            if "previous" not in origin:
                origin["previous"] = _protected(s, v, "原分类依据不足，暂不能还原，请到全部流水手动改类")
        elif (
            "分类" in s["overrides"].get(key, {})
            or key in single
            or d.get("平台") not in ("微信", "支付宝")
            or not rule
            or rule == "单笔改分类"
        ):
            origin = _protected(s, v, "原有指定分类或依据不足 · 已保护")
        else:
            current = evaluate(s, d, v[2])
            if current["id"] == _find(s, v[2], v[3]) and rule == "、".join(
                current["rules"] or ["分类待完善"]
            ):
                origin = current
            else:
                origin = _protected(s, v, "旧分类依据无法核实 · 已保护")
        reg["origins"][key] = origin


@contextmanager
def scope(s):
    seed(s)
    token = CURRENT_BOOK.set(s)
    try:
        yield
    finally:
        CURRENT_BOOK.reset(token)


def names(s, side, active=True):
    seed(s)
    return [
        c["name"]
        for c in s["registry"]["categories"].values()
        if c["side"] == side and (not active or c["active"])
    ]


def color(s, side, name):
    seed(s)
    return s["registry"]["categories"].get(_find(s, side, name), {}).get("color", "#899699")


def reason(s, key):
    return s.get("registry", {}).get("origins", {}).get(key, {}).get("reason", "分类依据不足")


def manual(s, key, values):
    if s["entries"].get(key, [])[2:4] == values[2:4]:
        return
    if values[3] not in names(s, values[2]):
        raise ValueError("请选择启用中的分类。")
    s["registry"]["origins"][key] = _protected(s, values, "人工指定 · " + _now().replace("T", " "))


def all_rules(s):
    return [*s["config"]["分类规则"], *s["registry"]["builtin"]]


def _target(s, r):
    return r.get("分类编号") or _find(s, r.get("方向"), r.get("分类"))


def _match(d, side, r):
    if r.get("编号") == "家庭代付":
        return (0, "家庭代付") if d.get("角色") == "家外代付" and side == "支出" else None
    if r.get("方向") != side or r.get("平台") not in (None, "", "全部", d.get("平台")):
        return None
    mode, value = r.get("方式"), r.get("值")
    if not isinstance(value, str) or not value or mode not in ("包含", "精确"):
        return None
    if r.get("字段") == BUILTIN_FIELD:
        for rank, key in enumerate(("备注", "说明", "对方", "类型")):
            text = d.get(key, "")
            if hit := next((x for x in value.split("|") if x and x in text), None):
                return max(0, rank - 1), key + "包含「" + hit + "」"
        return None
    key = FIELDS.get(_FIELDS.get(str(r.get("字段"))))
    if key:
        text = d.get(key, "")
        if text == value or mode == "包含" and value in text:
            return 0, key + mode + "「" + value + "」"
    return None


def evaluate(s, d, side):
    reg = s["registry"]
    fallback = _default_id(side, "其他")
    for builtin, group in [(False, s["config"]["分类规则"]), (True, reg["builtin"])]:
        if (
            builtin
            and side == "支出"
            and d.get("角色") == "家外代付"
            and reg["categories"][reg["external"]]["active"]
        ):
            return _origin(reg["external"], "家庭代付", ["家庭代付"])
        hits = []
        for i, r in enumerate(group):
            if not r.get("启用", True) or not (hit := _match(d, side, r)):
                continue
            cid = _target(s, r)
            priority = r.get("优先级", 100)
            if type(priority) != int or not reg["categories"].get(cid, {}).get("active"):
                continue
            hits.append(
                (
                    (hit[0], priority, i if builtin else 0),
                    cid,
                    str(r.get("编号", i)),
                    f"{r.get('名称', '自定义')} · {hit[1]}",
                )
            )
        if hits:
            best = min(h[0] for h in hits)
            winners = [h for h in hits if h[0] == best]
            conflict = len({h[1] for h in winners}) > 1
            desc = "、".join(h[3] for h in winners)
            return _origin(
                fallback if conflict else winners[0][1],
                ("同优先级冲突 · " if conflict else "") + desc,
                [h[2] for h in winners],
                conflict=conflict,
            )
    return _origin(fallback, "未匹配规则 · 其他")


def _annotate(d, origin):
    if d:
        d["规则编号"] = "、".join(origin["rules"]) or (
            "单笔改分类" if origin["protected"] else "分类待完善"
        )
        d["分类依据"] = origin["reason"]
        if not origin["conflict"] and origin["rules"] and d.get("原因") == "分类待完善":
            d["原因"] = "有效交易"


def project(s, keys):
    """Update current labels and attribution without touching sources, versions or refund evidence."""
    result = Result(
        entries=s["entries"].copy(),
        details=s["details"],
        issues=s["questions"],
        links=s["links"],
        held=set(s["held"]),
    )
    primary = _primary(result.details)
    reg = s["registry"]
    for k in keys:
        origin = reg["origins"][k]
        cat = reg["categories"][origin["id"]]
        row = result.entries.get(k) or s["omitted"].get(k)
        if not row:
            continue
        if cat["side"] != row[2]:
            raise ValueError("收支方向已变化，请刷新分类预览。")
        updated = [*row[:3], cat["name"], *row[4:]]
        if k in result.entries:
            result.entries[k] = updated
        else:
            s["omitted"][k] = s["excluded"][k]["row"] = updated
        _annotate(primary.get(k), origin)
    return result


def freeze(s, result):
    """Resolve only new events. Never change a list borrowed from the prior snapshot."""
    reg = s["registry"]
    primary = _primary(result.details)
    single = _single(s)
    for key, v in result.entries.items():
        d = primary.get(key, {})
        origin = reg["origins"].get(key)
        if origin and "previous" in origin and key not in single and d.get("对象编号") not in single:
            origin = reg["origins"][key] = origin["previous"]
        if not origin:
            if d.get("平台") not in ("微信", "支付宝") or "分类" in s["overrides"].get(key, {}):
                origin = _protected(s, v, "手工或历史指定 · 已保护")
            else:
                origin = evaluate(s, d, v[2])
            reg["origins"][key] = origin
        if (
            d.get("规则编号") == "单笔改分类" or key in single and single[key].get("分类") == v[3]
        ) and "分类" not in s["overrides"].get(key, {}):
            previous = origin.get("previous", origin)
            origin = _protected(s, v, "单笔改分类 · 已保护")
            origin["previous"] = previous
            reg["origins"][key] = origin
        category = reg["categories"][origin["id"]]
        if category["side"] != v[2]:
            origin = reg["origins"][key] = _protected(s, v, "方向变更 · 已保护")
            category = reg["categories"][origin["id"]]
        result.entries[key] = [*v[:3], category["name"], *v[4:]]
        _annotate(d, origin)


def _decisions(s, side, old):
    reg = s["registry"]
    directions = {k: reg["categories"][o["id"]]["side"] for k, o in reg["origins"].items()}
    for d in s["details"]:
        if "对象编号" in d:
            directions.setdefault(
                d["对象编号"], directions.get(d["事件编号"]) or d.get("有效方向") or d.get("原方向")
            )
    return [
        r
        for r in s["config"]["核对决定"]
        if r.get("分类") == old and (r.get("方向") or directions.get(r["对象编号"])) == side
    ]


def category_impact(s, cmd):
    side, old = cmd["side"], cmd["old"]
    key = _find(s, side, old)
    reg = s["registry"]
    primary = _primary(s["details"])
    single = _single(s)
    rows = {}
    for j in s["journal"]:
        for name in ("before", "after"):
            rows.update({k: v for k, v in j.get(name, {}).items() if v})
    rows.update(s.get("omitted", {}))
    rows.update(s["entries"])
    result = {
        "entries": [],
        "previous": [],
        "manual": 0,
        "protected": 0,
        "external": reg["external"] == key,
        "rules": [r for r in all_rules(s) if _target(s, r) == key],
        "decisions": _decisions(s, side, old),
    }
    for k, origin in reg["origins"].items():
        if origin["id"] != key and origin.get("previous", {}).get("id") != key:
            continue
        d = primary.get(k, {})
        status = "计入" if k in s["entries"] else "不计收支" if k in s.get("omitted", {}) else "已移除"
        item = (k, rows.get(k), status)
        if origin.get("previous", {}).get("id") == key:
            result["previous"].append((*item, origin["previous"]["reason"]))
        if origin["id"] == key:
            if (
                "分类" in s["overrides"].get(k, {})
                or k in single
                or d.get("对象编号") in single
                or k in s["manual"]
                or d.get("平台") == "手工"
                or origin["reason"].startswith("人工指定")
            ):
                result["manual"] += 1
                source = "人工指定"
            elif origin["protected"]:
                result["protected"] += 1
                source = "其他保护"
            else:
                source = "自动分类"
            result["entries"].append((*item, source + " · " + origin["reason"]))
    return result


def _category(s, cmd):
    reg = s["registry"]
    cats = reg["categories"]
    side = cmd["side"]
    old = cmd.get("old", "")
    key = _find(s, side, old)
    if side not in DEFAULT_CATEGORIES or old and not key:
        raise ValueError("分类已变化，请刷新。")
    current = cats.get(key, {})
    name = cmd.get("name", old).strip()
    col = cmd.get("color", current.get("color", PALETTE[len(cats) % len(PALETTE)]))
    if not name or _find(s, side, name) not in (None, key) or not re.fullmatch(r"#[0-9a-fA-F]{6}", col):
        raise ValueError("请填写同方向内唯一的分类名称和有效颜色。")
    active = cmd.get("active", current.get("active", True))
    if current.get("fallback") and (name != old or not active or cmd.get("delete") or cmd.get("target")):
        raise ValueError("系统兜底分类不可改名、停用、删除或迁移。")
    if not key:
        key = "C" + uuid4().hex
        cats[key] = {
            "name": name,
            "side": side,
            "color": col,
            "active": True,
            "builtin": False,
            "fallback": False,
            "order": len(cats),
        }
        _position(cats, key, cmd.get("order", len(cats)))
        return "新增分类", []
    refs = [r for r in all_rules(s) if _target(s, r) == key]
    origins = [k for k, o in reg["origins"].items() if o["id"] == key]
    decisions = _decisions(s, side, old)
    if cmd.get("delete"):
        prior = any(o.get("previous", {}).get("id") == key for o in reg["origins"].values())
        if current["builtin"] or refs or origins or decisions or prior or reg["external"] == key:
            raise ValueError("内置或仍有引用的分类不能直接删除。")
        del cats[key]
        same = [item for item in cats.values() if item["side"] == side]
        for i, item in enumerate(same):
            item["order"] = i
        return "删除分类", []
    target = key
    if cmd.get("target"):
        target = _find(s, side, cmd["target"])
        if target == key or not target or not cats[target]["active"]:
            raise ValueError("请选择同方向的另一启用分类。")
        for k in origins:
            reg["origins"][k]["id"] = target
            reg["origins"][k]["reason"] += " · 分类迁移"
        for origin in reg["origins"].values():
            if origin.get("previous", {}).get("id") == key:
                origin["previous"]["id"] = target
        if reg["external"] == key:
            reg["external"] = target
        current["active"] = False
    else:
        current.update(name=name, color=col, active=active)
        if "order" in cmd:
            _position(cats, key, cmd["order"])
    for r in refs:
        r.update(分类=cats[target]["name"], 分类编号=target)
    for r in decisions:
        r["分类"] = cats[target]["name"]
    return ("迁移分类" if target != key else "修改分类"), origins if target != key or name != old else []


def _propose(s, cmd):
    trial = dict(
        s,
        registry=dict(s["registry"], builtin=deepcopy(s["registry"]["builtin"])),
        config=dict(s["config"], 分类规则=deepcopy(s["config"]["分类规则"])),
    )
    if cmd["op"] == "reset":
        defaults = _defaults(s)
        before = [r for r in trial["registry"]["builtin"] if r not in defaults]
        trial["registry"].update(builtin=defaults, external=_default_id("支出", "人情"))
        after = [r for r in defaults if r["编号"] in {x["编号"] for x in before}]
        if trial["registry"]["external"] != s["registry"]["external"]:
            after.append({"编号": "家庭代付"})
        return trial, before + after
    if cmd["op"] != "rule":
        raise ValueError("未知设置操作。")
    r = cmd["rule"].copy()
    key = r["编号"]
    old = next((x for x in all_rules(trial) if x["编号"] == key), None)
    builtin = old in trial["registry"]["builtin"]
    if cmd.get("delete"):
        if not old or builtin:
            raise ValueError("只能删除自定义规则。")
        trial["config"]["分类规则"].remove(old)
        return trial, [old]
    if (
        not key
        or not isinstance(r.get("名称"), str)
        or not r["名称"].strip()
        or not isinstance(r.get("值"), str)
        or not r["值"].strip()
        or r.get("方向") not in DEFAULT_CATEGORIES
        or r.get("字段") not in ([BUILTIN_FIELD] if builtin else _FIELDS)
        or r.get("方式") not in ("精确", "包含")
        or type(r.get("优先级", 100)) != int
        or r.get("平台", "全部") not in (None, "", "全部", "微信", "支付宝")
    ):
        raise ValueError("请完整填写规则名称、关键词、字段和优先级。")
    if r.get("分类") not in names(s, r["方向"]) and not (
        old and (old == r or old.get("分类") == r.get("分类") and not r.get("启用", True))
    ):
        raise ValueError("请选择启用中的分类。")
    r["分类编号"] = _find(s, r["方向"], r["分类"])
    if old:
        conditions = [old.copy(), r] if r.get("启用", True) else [old.copy()]
        old.clear()
        old.update(r)
    else:
        trial["config"]["分类规则"].append(r)
        conditions = [r]
    return trial, conditions


def preview(s, cmd):
    seed(s)
    trial, conditions = _propose(s, cmd)
    ids = {x["编号"] for x in conditions}
    result = {"hits": 0, "protected": 0, "same": 0, "conflicts": {}, "changes": {}}
    primary = _primary(s["details"])
    held = set(s["held"])
    single = _single(s)
    for key, v in s["entries"].items():
        if key in held or key not in primary:
            continue
        d = primary[key]
        origin = s["registry"]["origins"].get(key, {})
        if not ids.intersection(origin.get("rules", [])) and not any(
            _match(d, v[2], r) for r in conditions
        ):
            continue
        result["hits"] += 1
        if origin.get("protected", True) or key in single or "分类" in s["overrides"].get(key, {}):
            result["protected"] += 1
            continue
        new = evaluate(trial, d, v[2])
        if new["conflict"]:
            result["conflicts"][key] = new
        elif new["id"] == origin["id"]:
            result["same"] += 1
        else:
            result["changes"][key] = new
    result["token"] = uid(s["book_id"], s["revision"], all_rules(s), all_rules(trial), conditions, result)
    return result


def apply(s, cmd):
    seed(s)
    if cmd["op"] == "category":
        return _category(s, cmd)
    trial, _ = _propose(s, cmd)
    selected = list(dict.fromkeys(cmd.get("selected", [])))
    if selected or "token" in cmd:
        p = preview(s, cmd)
        if cmd.get("token") != p["token"] or not set(selected) <= p["changes"].keys():
            raise ValueError("账本、规则或可选流水已变化，请刷新预览后重新确认。")
        for k in selected:
            origin = p["changes"][k]
            origin["reason"] += f" · 历史勾选 {_now()}"
            s["registry"]["origins"][k] = origin
    s["registry"].update(builtin=trial["registry"]["builtin"], external=trial["registry"]["external"])
    s["config"]["分类规则"] = trial["config"]["分类规则"]
    return "分类规则", selected
