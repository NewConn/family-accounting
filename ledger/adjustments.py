"""在来源核算完成后按稳定事件应用六列修改、删除和退款核对决定。"""

from collections import defaultdict

from .model import CATEGORIES, HEAD, Result, stamp, uid


def _amount(cents):
    if type(cents) is not int or not 0 < cents <= 999_999_999_999_999:
        raise ValueError("金额须为有效的正整数分。")
    return cents


def _evidence(rows):
    # 平台主行已合并双侧退款及累计状态，指定保留的重复来源只取主记录。
    # 历史账可以关联整组订单，这时要合计每笔订单各自已核算的退款。
    linked = []
    for d in rows:
        if d["平台"] not in ("支付宝", "微信"):
            continue
        if d["处理结果"] in ("入账主行", "全额对冲主行"):
            return [d]
        if d["处理结果"] == "历史或手工关联证据":
            linked.append(d)
    return linked


def _refunded(evidence):
    return sum(d["累计退款"] or 0 for d in evidence)


def _current(state, key):
    if key not in state["entries"] or key in state["deleted"]:
        raise ValueError("流水已变化或删除，请刷新。")
    return state["entries"][key]


def edit(state, key, values):
    old = _current(state, key)
    if len(values) != 6:
        raise ValueError("请填写六列流水。")
    desc, date, side, category, cents, member = values
    if not desc.strip() or not member.strip() or category not in CATEGORIES.get(side, ()):
        raise ValueError("请核实简述、收支、分类和所属成员。")
    values = [desc, stamp(date), side, category, _amount(cents), member]
    patch = {h: v for h, v, o in zip(HEAD, values, old) if v != o}
    if not patch:
        return
    if "收支" in patch:
        patch["分类"] = category
    if "金额" in patch and key not in state["conflicts"]:
        rows = (d for d in state["details"] if d["事件编号"] == key)
        patch["已核实退款"] = _refunded(_evidence(rows))
        patch["手改时流水"] = values
    state["overrides"].setdefault(key, {}).update(patch)


def delete(state, key):
    _current(state, key)
    state["deleted"].append(key)
    state["conflicts"].pop(key, None)


def resolve(state, key, choice, cents=None):
    _current(state, key)
    conflict = state["conflicts"].get(key)
    if not conflict or choice not in ("keep", "platform", "custom"):
        raise ValueError("请选择当前待核对的退款处理方式。")
    patch = state["overrides"][key]
    if choice == "platform":
        del patch["金额"], patch["已核实退款"], patch["手改时流水"]
        if not patch:
            del state["overrides"][key]
    else:
        if choice == "custom":
            patch["金额"] = _amount(cents)
        patch["已核实退款"] = conflict["refunded"]
    del state["conflicts"][key]


def _question(key, v, conflict, platform):
    return {
        "对象编号": key,
        "证据指纹": uid(key, conflict),
        "原因": "手改金额后退款发生变化，现值已计入，暂缓归档",
        "日期": v[1],
        "平台": platform,
        "涉及成员": v[5],
        "方向": v[2],
        "涉及金额": None,
        "疑似退款额": None,
        "候选及来源": f"当前 {v[4] / 100:.2f} 元，累计已退 {conflict['refunded'] / 100:.2f} 元，平台净额 {conflict['net'] / 100:.2f} 元",
        "建议动作": "在程序中核对退款",
        "JSON 示例": "",
    }


def apply(result: Result, state: dict):
    grouped = defaultdict(list)
    for d in result.details:
        grouped[d["事件编号"]].append(d)
    deleted = set(state["deleted"])
    for links in (state["links"], result.links):
        deleted.update(alias for alias, main in links.items() if main in deleted)
    conflicts = {}
    for key, rows in grouped.items():
        main = next((d for d in rows if d["处理结果"] in ("入账主行", "全额对冲主行")), None)
        aliases = {d["对象编号"] for d in rows if "对象编号" in d and d["角色"] != "退款"}
        if key in deleted or aliases & deleted:
            deleted.update(aliases | {key})
            result.entries.pop(key, None)
            for d in rows:
                if d is main or d["处理结果"] == "待核对":
                    d.update(处理结果="已删除", 原因="人工删除，保留原始凭证", 入账净额=None)
            continue
        patch = state["overrides"].get(key)
        if not patch or not main:
            continue
        v = result.entries.get(key)
        if v is None:
            if "金额" not in patch:
                continue
            # 全退时平台没有汇总行。撤销排除后，上批也可能没有有效六列。
            v = state["entries"].get(key, patch["手改时流水"])
        v = [patch.get(h, value) for h, value in zip(HEAD, v)]
        result.entries[key] = v
        main.update(处理结果="入账主行", 入账净额=v[4], 有效方向=v[2], 有效时间=v[1], 所属成员=v[5])
        main["原因"] += "，人工修改" + "、".join(h for h in HEAD if h in patch)
        if "金额" not in patch or key in result.held:
            continue
        evidence = _evidence(rows)
        refunded = _refunded(evidence)
        delta = refunded - patch["已核实退款"]
        if evidence and delta:
            gross = sum(d["原金额"] for d in evidence)
            conflicts[key] = {
                "original": gross,
                "refunded": refunded,
                "net": gross - refunded,
                "current": v[4],
                "new": delta,
            }
            result.held.add(key)
            result.issues.append(_question(key, v, conflicts[key], evidence[0]["平台"]))
    state["conflicts"] = conflicts
    state["deleted"] = sorted(deleted)
    result.held.difference_update(deleted)
    result.issues = [q for q in result.issues if q["对象编号"] not in deleted]
