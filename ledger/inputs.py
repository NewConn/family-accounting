"""Portable source catalog. Cache parsed rows in SQLite and never derive identity from edits."""

import shutil
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from . import vault
from .base import add_members
from .identity import bind, coverage, suggest
from .manual import _record, read_history
from .model import Bill, Row, hash_file, uid
from .sources import archive_name
from .store import safe

ORIGINALS = "data/原始账单"


def place(root, source, relative, digest, rollback=None):
    path = safe(root, relative)
    if not path.is_relative_to(safe(root, ORIGINALS)):
        raise ValueError("原件路径无效")
    if path.is_file() and hash_file(path) == digest:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(uuid4().hex + ".tmp")
    try:
        shutil.copyfile(source, tmp)
        if hash_file(tmp) != digest or path.exists():
            raise ValueError(f"{source.name} 已变动或与原件冲突，请重新读取。")
        tmp.rename(path)
        if rollback is not None:
            rollback.callback(path.unlink, missing_ok=True)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def _archive_filename(name):
    return "_" + name if name.startswith((".", "~$")) else name


def register(root, s, path, rows, rel, batch, platform, digest, rollback=None, **extra):
    if digest in s["files"]:
        raise ValueError("已导入相同文件")
    folder, _, name = rel.rpartition("/")
    rel = f"{folder}/{_archive_filename(name)}"
    if not rel.startswith(vault.ORIGINALS) or not vault._allowed(rel):
        raise ValueError(f"原件归档路径不支持备份，请检查文件名和格式：{path.name}")
    place(root, path, rel, digest, rollback)
    s["files"][digest] = {"原文件名": path.name, "归档路径": rel, "平台": platform, "批次": batch, **extra}
    s["raw"][digest] = [asdict(r) for r in rows]
    return rel


def history(root, s, path, batch, rollback=None):
    path = Path(path)
    if s["history"]:
        raise ValueError("此账本已有初始历史，不能重复载入。")
    rows = read_history(path)
    digest = rows[0].source
    rel = f"{ORIGINALS}/历史账/{path.name}"
    rel = register(root, s, path, rows, rel, batch, "历史", digest, rollback)
    s.update(history=rel, history_hash=digest, history_batch=batch)
    for r in rows:
        val = [r.product, r.time, r.direction, r.kind, r.cents, r.member]
        s["entries"][r.order] = val
        s["archived"][r.order] = val
        s["archive_refs"][r.order] = f"初始历史 第{r.line}行"
    add_members(s["config"], (r.member for r in rows if r.member != "未标明"))
    return len(rows)


def platform_files(root, s, bills, bindings, batch, rollback=None):
    cfg = s["config"]
    incoming = {}
    for b in bills:
        if not b.path.is_file() or hash_file(b.path) != b.digest:
            raise ValueError(f"{b.path.name} 已移动或变动，请重新预览。")
        if b.digest not in s["files"]:
            incoming[b.digest] = b
    selected = sorted(incoming.values(), key=lambda b: (b.platform, b.digest))
    defaults = {b.digest: suggest(b, cfg, selected) for b in selected}
    occupied = {v["归档路径"].removeprefix("data/") for v in s["files"].values()}
    for b in selected:
        owner, account, why = defaults[b.digest]
        name, chosen, remember = bindings.get(b.digest, (owner, account, False))
        if not name:
            raise ValueError(f"{b.path.name} 需要选择成员（{why}）")
        aid = bind(b, cfg, name, chosen, remember)
        # Resolve collisions on the filename that will actually be backed up.
        target = b.path.with_name(_archive_filename(b.path.name))
        part = archive_name(replace(b, path=target), batch, occupied)
        rel = register(
            root, s, b.path, b.rows, "data/" + part, batch, b.platform, b.digest, rollback, **bill_fields(b)
        )
        occupied.add(rel.removeprefix("data/"))
        cfg["文件归属"][b.digest] = {
            "平台": b.platform,
            "所属成员": name,
            "账户编号": aid,
            "原文件名": b.path.name,
            "批次": batch,
            "归档路径": rel,
            "确认方式": why if name == owner else "手动选择",
        }
    return len(selected), len(bills) - len(selected)


def bill_fields(b):
    return {
        "成员": b.member,
        "账户编号": b.account_id,
        "起始时间": b.start,
        "终止时间": b.end,
        "导出时间": b.exported,
        "声明笔数": b.declared,
        "范围": b.scope,
        "完整": b.complete,
    }


def manual_row(key, v):
    return _record("手工", "manual-" + key, "手工账单", 2, key, v)


def template(root, s, path, batch, rollback=None):
    path = Path(path)
    digest = hash_file(path)
    if digest in s["files"]:
        return 0
    rows = read_history(path)
    for r in rows:
        r.platform = "手工"
        r.order = "M" + uid(digest, r.line)
        if r.member == "未标明":
            raise ValueError(f"第 {r.line} 行需填写实际成员。")
    add_members(s["config"], (r.member for r in rows))
    rel = f"{ORIGINALS}/{batch}/{path.stem[:76]}_手工_{datetime.now():%Y-%m-%d}.xlsx"
    register(root, s, path, rows, rel, batch, "手工", digest, rollback)
    return len(rows)


def catalog(s):
    rows = []
    sources = []
    bills = []
    for digest, info in s["files"].items():
        items = [Row(**row) for row in s["raw"][digest]]
        rec = {"文件名": info["原文件名"], "文件摘要": digest, "实读笔数": len(items), **info}
        rows.extend(items)
        if info["平台"] in ("微信", "支付宝"):
            bills.append(
                Bill(
                    Path(info["原文件名"]),
                    digest,
                    info["平台"],
                    "",
                    "",
                    info["起始时间"],
                    info["终止时间"],
                    info["导出时间"],
                    [],
                    complete=info["完整"],
                    member=info["成员"],
                    account_id=info["账户编号"],
                )
            )
        elif items:
            rec.update(起始时间=min(r.time for r in items), 终止时间=max(r.time for r in items))
        sources.append(rec)
    for key, v in s["manual"].items():
        r = manual_row(key, v)
        rows.append(r)
        sources.append(
            {
                "文件名": "程序录入",
                "文件摘要": r.source,
                "实读笔数": 1,
                "平台": "手工",
                "成员": r.member,
                "起始时间": r.time,
                "终止时间": r.time,
            }
        )
    s["sources"] = sources
    s["coverage"] = coverage(bills, s["config"])
    return rows
