"""配置只读与结构校验。文件落盘由事务服务统一处理。"""

import json
from pathlib import Path


def _pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError(f"config.json 存在重复键「{k}」")
        result[k] = v
    return result


def check_config(config):
    def check(ok, field):
        if not ok:
            raise ValueError(f"config.json 的 {field} 缺失、重复或格式错误，请检查后重试")

    check(isinstance(config, dict) and config.get("版本") == 1, "版本")
    for key in ["成员", "分类规则", "核对决定"]:
        check(isinstance(config.get(key), list) and all(isinstance(x, dict) for x in config[key]), key)
    check(isinstance(config.get("文件归属"), dict), "文件归属")
    names, ids, accounts = set(), set(), set()
    for i, m in enumerate(config["成员"]):
        name = m.get("姓名")
        key = m.get("编号")
        check(
            isinstance(name, str) and name.strip() and name not in names and name not in ("未标明", "全家"),
            f"成员[{i}].姓名",
        )
        check(isinstance(key, str) and key and key not in ids, f"成员[{i}].编号")
        names.add(name)
        ids.add(key)
        check(isinstance(m.get("账户", []), list), f"成员[{i}].账户")
        for j, a in enumerate(m.get("账户", [])):
            label = f"成员[{i}].账户[{j}]"
            check(isinstance(a, dict) and a.get("平台") in ("微信", "支付宝"), label)
            check(
                isinstance(a.get("编号"), str) and a["编号"] and a["编号"] not in accounts, label + ".编号"
            )
            accounts.add(a["编号"])
            for field in ("账号", "实名"):
                check(isinstance(a.get(field, ""), str), label + "." + field)
            for field in ("昵称", "可信转账别名"):
                check(
                    isinstance(a.get(field, []), list)
                    and all(isinstance(x, str) for x in a.get(field, [])),
                    label + "." + field,
                )
    for k, v in config["文件归属"].items():
        check(isinstance(v, dict), f"文件归属[{k[:10]}]")
    for i, c in enumerate(config["核对决定"]):
        where = f"核对决定[{i}]"
        for key in ("对象编号", "证据指纹", "动作"):
            check(isinstance(c.get(key), str) and bool(c[key].strip()), where + "." + key)
        target = c.get("目标编号", "")
        check(
            isinstance(target, str)
            or (isinstance(target, list) and all(isinstance(k, str) for k in target)),
            where + ".目标编号",
        )
        check(isinstance(c.get("启用", True), bool), where + ".启用")
    for i, r in enumerate(config["分类规则"]):
        check(isinstance(r.get("启用", True), bool), f"分类规则[{i}].启用")
    return config


def load_config(root: Path) -> dict:
    path = root / "config.json"
    if not path.exists():
        return {"版本": 1, "成员": [], "文件归属": {}, "分类规则": [], "核对决定": []}
    try:
        return check_config(json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_pairs))
    except json.JSONDecodeError as e:
        raise ValueError(f"config.json 第 {e.lineno} 行第 {e.colno} 列无法解析，请检查逗号或双引号") from e
    except UnicodeError as e:
        raise ValueError("config.json 请另存为 UTF-8 编码") from e
