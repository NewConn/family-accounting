"""Convenience for the specific historical-gap decision. Others stay in config.json."""


def suggestions(result):
    by_event = {d["事件编号"]: d for d in result.details if d["处理结果"] == "待核对"}
    out = {}
    for q in result.issues:
        key = q["对象编号"]
        if key not in by_event or not q["原因"].startswith("历史区间内请核实"):
            continue
        d = by_event[key]
        out[key] = {
            "证据指纹": q["证据指纹"],
            "日期": q["日期"],
            "成员": q["涉及成员"],
            "收支": q["方向"],
            "金额": q["涉及金额"],
            "内容": " ".join(filter(None, [d["对方"], d["说明"]])),
            "候选": q["候选及来源"] or "没有直接候选",
        }
    return out


def accept_missing(config, options, keys):
    used = {
        c.get("对象编号")
        for c in config["核对决定"]
        if c.get("启用", True) and c.get("动作") != "单笔改分类"
    }
    for key in keys:
        if key not in options or key in used:
            raise ValueError(f"{key} 已有决定或已变更，请核对 config.json 后重算。")
        config["核对决定"].append(
            {"对象编号": key, "证据指纹": options[key]["证据指纹"], "动作": "确认是另一笔", "启用": True}
        )
        used.add(key)
