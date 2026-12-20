"""Manual exports from a single committed revision. Journal order, never wall-clock order."""

import shutil
from pathlib import Path
from tempfile import mkdtemp

from . import books, exports
from .model import HEAD


def timeline(s):
    return [
        j["id"] for j in s["journal"] if j["id"] in s["batches"] and not s["batches"][j["id"]].get("legacy")
    ]


def increment(s, start, end):
    ids = timeline(s)
    if start not in ids or end not in ids or ids.index(start) > ids.index(end):
        raise ValueError("请选择按操作先后排列的有效起止批次。")
    first, last = ids.index(start), ids.index(end)
    before = {}
    after = {}
    added = set()
    earlier = None
    previous = {}
    starts = {}
    held = {}
    for i, key in enumerate(ids[: last + 1]):
        b = s["batches"][key]
        disputed = b.get("disputes", {})
        if b.get("kind") != "载入历史":
            for k in b["new"]:
                starts[k] = i
            for k in b["changes"]:
                if k not in previous:
                    starts[k] = i
            if i >= first:
                for k, v in b["new"].items():
                    before.setdefault(k, None)
                    added.add(k)
                    after[k] = v
                for k, (a, v) in b["changes"].items():
                    before.setdefault(k, a)
                    after[k] = v
                for k in set(previous) - disputed.keys():
                    n = starts.get(k, first)
                    if n < first:
                        earlier = n if earlier is None else min(n, earlier)
                for k, cents in disputed.items():
                    if k not in previous or k in after:
                        held[k] = cents
        previous = disputed
    held = {k: previous[k] for k in held if k in previous}
    disputed_since = min((starts.get(k, first) for k in held), default=None)
    return {
        "since": ids[disputed_since] if disputed_since is not None else "",
        "new": {k: v for k, v in after.items() if k in added and v and k not in held},
        "changes": {
            k: [before[k], v]
            for k, v in after.items()
            if k not in added and v != before[k] and k not in held
        },
        "held": held,
        "earlier": ids[earlier] if earlier is not None else "",
        "overlap": any(
            set(ids[first : last + 1]).intersection(x.get("batches", [])) for x in s.get("exports", [])
        ),
        "batches": ids[first : last + 1],
    }


def selected(s, o):
    mode = o["mode"]
    if mode == "batch":
        return s["batches"][o["batch"]]["new"]
    rows = s["entries"]
    if mode == "all":
        return rows
    if mode == "subset":
        return {k: rows[k] for k in o["keys"]}
    if mode == "dates" and o["start"] <= o["end"]:
        return {k: v for k, v in rows.items() if o["start"] <= v[1][:10] <= o["end"]}
    raise ValueError("请检查日期范围。")


def summary(s, o):
    mode = o["mode"]
    if mode == "delta":
        d = increment(s, o["start"], o["end"])
        return {
            "mode": mode,
            "count": len(d["new"]) + len(d["changes"]),
            "sheets": ["新增支出", "新增收入", "历史变更"],
            "batches": d["batches"],
            "parts": [sum(row[2] == side for row in d["new"].values()) for side in ("支出", "收入")]
            + [len(d["changes"])],
            "held": d["held"],
            "since": d["since"],
            "earlier": d["earlier"],
            "overlap": d["overlap"],
        }
    if mode == "finance":
        return {"mode": mode, "count": o["count"], "sheets": o["sheets"], "scope": o["scope"]}
    if mode == "report":
        r = s["reports"][o["key"]]
        return {
            "mode": mode,
            "count": r["本次读取"],
            "sheets": ["导入概览", "文件去向"],
            "scope": r["time"],
        }
    possible = ["月度收支", "分类统计"] + (["待核对", "处理明细"] if mode == "all" else [])
    fields = o.get("sheets", possible if mode == "all" else [])
    rows = selected(s, o)
    dates = [v[1][:10] for v in rows.values()]
    scope = o.get("scope", "") or (f"{min(dates)} 至 {max(dates)}" if dates else "空表")
    if mode == "batch":
        key = o["batch"]
        scope = f"批次 {key}    ·    当时新增快照   {s['batches'][key]['time'].replace('T', ' ')}"
    if mode == "dates":
        scope = f"{o['start']} 至 {o['end']}"
    return {
        "mode": mode,
        "count": len(rows),
        "scope": scope,
        "sheets": ["汇总"] + [x for x in possible if x in fields],
        "batches": [o["batch"]] if mode == "batch" else [],
    }


def _summary(rows):
    return books.HEAD, books.WIDTHS, [rows[k] for k in books._ordered(rows)]


def _delta(path, d):
    sheets = {}
    for side in ("支出", "收入"):
        sheets["新增" + side] = [_summary({k: v for k, v in d["new"].items() if v[2] == side})]
    headers = ["操作", "事件编号"] + [prefix + h for prefix in ("更正前", "更正后") for h in HEAD]
    rows = []
    for k, (a, b) in d["changes"].items():
        op = "移除" if b is None else "核对后恢复" if a is None else "修改"
        rows.append([op, k, *(a or [None] * 6), *(b or [None] * 6)])
    sheets["历史变更"] = [(headers, [20, 40, *books.WIDTHS, *books.WIDTHS], rows)]
    books._write(path, sheets)


def _write(path, s, o):
    mode = o["mode"]
    if mode == "delta":
        _delta(path, increment(s, o["start"], o["end"]))
    elif mode == "report":
        exports.write_import(path, s["reports"][o["key"]])
    elif mode == "finance":
        from . import finance_excel

        finance_excel.write(path, s, o)
    elif mode == "all":
        books.write_report(path, exports.result_of(s), s["coverage"], s["sources"], summary(s, o)["sheets"])
    else:
        rows = selected(s, o)
        sheets = {"汇总": [_summary(rows)]}
        if mode != "batch" and o.get("sheets"):
            months, categories = books._stats(rows.values())
            if "月度收支" in o["sheets"]:
                sheets["月度收支"] = [(books.MONTH, [18] * 8, months)]
            if "分类统计" in o["sheets"]:
                sheets["分类统计"] = [(books.CATEGORY, [18] * 7, categories)]
        books._write(path, sheets)


def publish(root, s, path, o, record=None):
    return to_file(root, path, lambda temp: _write(temp, s, o), record)


def to_file(root, path, write, record=None):
    path = Path(path).resolve()
    root = Path(root).resolve()
    if (
        path.suffix.lower() != ".xlsx"
        or any(path.is_relative_to(root / f) for f in ("app", "config", "data"))
        and not path.is_relative_to(root / "data/导出")
    ):
        raise ValueError("请保存为 .xlsx 文件，选择导出目录或其他文档目录。")
    path.parent.mkdir(exist_ok=True, parents=True)
    folder = Path(mkdtemp(dir=path.parent))
    keep_backup = False
    try:
        temp = folder / "副本.xlsx"
        previous = folder / "原文件.xlsx"
        write(temp)
        try:
            if record is not None and path.is_file():
                shutil.copy2(path, previous)
            temp.replace(path)
        except PermissionError as exc:
            raise ValueError("文件被占用或无写入权限。请关闭 Excel 或选择其他文件名。") from exc
        if record is not None:
            try:
                record(path)
            except BaseException:
                if previous.exists():
                    try:
                        previous.replace(path)
                    except OSError as exc:
                        keep_backup = True
                        raise RuntimeError(f"导出失败，无法自动恢复。原文件保存在 {previous}") from exc
                else:
                    path.unlink(missing_ok=True)
                raise
    finally:
        if not keep_backup:
            shutil.rmtree(folder, ignore_errors=True)
    return path
