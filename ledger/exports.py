"""Publish a committed ledger revision. Failed jobs remain in SQLite for explicit retry."""

from collections import Counter
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from . import archive, books
from . import database as db
from .model import GROUPS, Result, hash_file
from .store import safe


def result_of(s):
    return Result(s["entries"], s["details"], s["questions"], s["links"], set(s["held"]))


def amount(rows, side):
    return sum(v[4] for v in rows if v and v[2] == side)


def report(s, old, new, changes, digests, history_count, template_count):
    info = s["batch_info"]
    by_file = {k: Counter() for k in digests}
    for row in s["details"]:
        key = row["文件摘要"]
        if key not in by_file:
            continue
        reason = row["原因"]
        kind = row["处理结果"]
        if kind == "排除":
            if "家庭转账" in reason or "可信转账" in reason:
                kind = "内部转账"
            elif "信用卡还款" in reason:
                kind = "信用卡还款"
            else:
                kind = "其他排除"
        by_file[key][kind] += 1
    stats = sum(by_file.values(), Counter())
    return {
        "time": datetime.now().isoformat(timespec="seconds"),
        "batch": s["batch"],
        **info,
        "历史载入": history_count,
        "模板载入": template_count,
        "本次读取": sum(stats.values()),
        "处理": dict(stats),
        "文件": [
            [s["files"][d]["原文件名"], s["files"][d]["平台"], sum(by_file[d].values()), dict(by_file[d])]
            for d in sorted(digests)
        ],
        "全账笔数": len(s["entries"]),
        "待核对": s["issues"],
        "待归档": sum(len(v) for v in s["pending"].values()),
        "移除": sum(v is None for v in changes.values()),
        "恢复": sum(v is not None and k not in old for k, v in changes.items()),
        **{"新增" + side + "笔数": sum(v[2] == side for v in new.values()) for side in ("收入", "支出")},
        **{"新增" + side: amount(new.values(), side) for side in ("收入", "支出")},
        **{
            side + "变动": amount(changes.values(), side) - amount((old.get(k) for k in changes), side)
            for side in ("收入", "支出")
        },
    }


def write_import(path, r):
    counts = [
        "新增文件",
        "跳过文件",
        "本次读取",
        "历史载入",
        "模板载入",
        "本次新增",
        "本次变更",
        "移除",
        "恢复",
        "全账笔数",
        "待核对",
        "待归档",
    ]
    if "待归档" not in r:
        counts.remove("待归档")
    sides = ["新增收入笔数", "新增收入", "新增支出笔数", "新增支出", "收入变动", "支出变动"]
    kinds = sorted(r["处理"])
    books._write(
        path,
        {
            "导入概览": [
                (
                    ["整理时间", "批次", "统计项", "笔数或份数"],
                    [27, 22, 24, 18],
                    [[r["time"], r["batch"], k, r[k]] for k in counts],
                ),
                (sides, [19] * 6, [[r[k] for k in sides]]),
            ],
            "文件去向": [
                (
                    ["文件名", "来源", "原始行数", *kinds],
                    [56, 15, 16, *([23] * len(kinds))],
                    [
                        [name, platform, n, *[values.get(k, 0) for k in kinds]]
                        for name, platform, n, values in r["文件"]
                    ],
                )
            ],
        },
    )


def export_copy(s, target, keys=None):
    target = Path(target)
    if target.suffix.lower() != ".xlsx":
        raise ValueError("请保存为 .xlsx 文件")
    with TemporaryDirectory(dir=target.parent) as t:
        tmp = Path(t) / "导出.xlsx"
        if keys is None:
            books.write_report(tmp, result_of(s), s["coverage"], s["sources"])
        else:
            books.write_list(tmp, {k: s["entries"][k] for k in keys})
        tmp.replace(target)
    return target


def _batch(root, s, key):
    item = s["batches"][key]
    directory = safe(root, f"{db.OUTPUT}/批次/{key}")
    if not item["new"] and not item["changes"]:
        return
    directory.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=directory) as tmp:
        _write_batch(Path(tmp), item, key)
        for p in Path(tmp).iterdir():
            p.replace(directory / p.name)


def _write_batch(directory, item, key):
    if item["new"]:
        books.write_list(directory / f"本批新增_{key}.xlsx", item["new"])
    if item["changes"]:
        changes = item["changes"]
        books.write_changes(
            directory / f"历史变更_{key}.xlsx",
            {k: v[1] for k, v in changes.items()},
            {k: v[0] for k, v in changes.items()},
            item.get("refs", {}),
        )


def pending_path(root, group):
    if group not in GROUPS:
        raise ValueError("未知归档组")
    return safe(root, Path(db.PENDING) / (group + ".xlsx"))


def stage_versions(s):
    archive.refresh(s)
    tokens = archive.versions(s)
    for group, items in s["pending"].items():
        if items:
            s["versions"].setdefault(
                tokens[group],
                {
                    "group": group,
                    "token": tokens[group],
                    "items": items,
                    "batch": s["batch"],
                    "saved": datetime.now().isoformat(timespec="seconds"),
                    "refs": {k: s["archive_refs"].get(k) for k in items},
                },
            )


def _pending(root, s, group):
    path = pending_path(root, group)
    items = s["pending"][group]
    data = s["pending_files"]
    if not items:
        if group in data:
            path.unlink(missing_ok=True)
            data.pop(group)
        return
    token = archive.versions(s)[group]
    if path.is_file() and data.get(group) == {"token": token, "hash": hash_file(path)}:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as t:
        p = Path(t) / path.name
        if group == "旧账更正":
            books.write_changes(p, items, s["archived"], s["archive_refs"])
        else:
            books.write_list(p, items)
        digest = hash_file(p)
        p.replace(path)
        data[group] = {"token": token, "hash": digest}


def publish(root, s):
    """Caller holds the book lock. Each workbook is replaced only after validation."""
    root = Path(root)
    failed = []
    for job in s["stale"]:
        try:
            out = safe(root, db.OUTPUT)
            out.mkdir(parents=True, exist_ok=True)
            if job in GROUPS:
                _pending(root, s, job)
            elif job == "全量账本":
                export_copy(s, safe(root, db.REPORT))
            elif job.startswith("报告/"):
                key = job.split("/")[1]
                path = safe(root, key_path(key))
                path.parent.mkdir(exist_ok=True, parents=True)
                with TemporaryDirectory(dir=path.parent) as t:
                    p = Path(t) / path.name
                    write_import(p, s["reports"][key])
                    p.replace(path)
            elif job.startswith("批次/"):
                _batch(root, s, job.split("/")[1])
            else:
                raise ValueError("未知导出任务")
        except Exception as exc:  # noqa: BLE001 - preserve and expose any failed post-commit job for retry
            failed.append(job)
            s.setdefault("export_errors", {})[job] = str(exc)
        else:
            s.get("export_errors", {}).pop(job, None)
    s["stale"] = failed


def key_path(key):
    return f"{db.OUTPUT}/导入报告/导入报告_{key}.xlsx"
