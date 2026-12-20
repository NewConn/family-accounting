"""One-way isolated conversion from a 0.1 folder, no writes to the old ledger."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from . import archive, inputs, vault
from . import database as db
from .base import CONFIG, MANUAL, STATE, read_state
from .books import write_changes, write_list, write_report
from .config import load_config
from .engine import calculate
from .identity import bind
from .manual import read_manual
from .model import Result, hash_file
from .readers import read_bill
from .store import safe


def _manifest(root):
    names = [STATE, CONFIG, MANUAL]
    paths = [root / n for n in names] + [
        p for n in ("原始账单", "历史账", "本地记录", "输出/批次") for p in (root / n).rglob("*")
    ]
    return {p: hash_file(p) for p in paths if p.is_file()}


def _convert(src, root):
    old = read_state(src)
    if not (src / STATE).is_file() or (src / ".ledger-txn").exists():
        raise ValueError("请选择已正常关闭的旧版数据目录。")
    if old["batch"]:
        last = safe(src, f"本地记录/{old['batch']}.json")
        if hash_file(last) != old["batch_hash"]:
            raise ValueError("原批次摘要不符，请核实旧账。")
    s = db.initialize(root)
    cfg = s["config"] = load_config(src)
    if old.get("manual_exists"):
        if not (src / MANUAL).is_file():
            raise ValueError("旧手工账单缺失。")
        doc = read_manual(src / MANUAL, old["manual"], [m["姓名"] for m in cfg["成员"]])
        if doc.snapshot != old["manual"]:
            changed = [str(r.line) for r in doc.rows if doc.snapshot[r.order] != old["manual"].get(r.order)]
            raise ValueError(
                "旧手工表有尚未整理的修改，请先在旧程序确认并整理。行号 " + "、".join(changed[:20])
            )
    if old["history"]:
        path = safe(src, old["history"])
        if hash_file(path) != old["history_hash"]:
            raise ValueError("旧历史账摘要不符。")
        inputs.history(root, s, path, old.get("history_batch", old["batch"]))
    for digest, info in old["files"].items():
        p = safe(src, info["归档路径"])
        if not p.is_relative_to(safe(src, "原始账单")) or hash_file(p) != digest:
            raise ValueError(f"旧原件不符，请核对 {p.name}")
        b = read_bill(p)
        rec = cfg["文件归属"][digest]
        bind(b, cfg, rec["所属成员"], rec["账户编号"])
        rel = "data/" + p.relative_to(src).as_posix()
        rel = inputs.register(
            root, s, p, b.rows, rel, info["批次"], b.platform, digest, **inputs.bill_fields(b)
        )
        s["files"][digest]["原文件名"] = info["原文件名"]
        rec["归档路径"] = rel
    for key in (
        "manual",
        "entries",
        "batch",
        "archived",
        "locked",
        "opened",
        "links",
        "seen",
        "held",
        "archive_refs",
        "undo",
        "review",
        "issues",
        "batch_info",
    ):
        if key in old:
            s[key] = old[key]
    for p in (src / "本地记录/清单版本").glob("*.json"):
        rec = json.loads(p.read_text(encoding="utf8"))
        if rec.get("token") == p.stem:
            s["versions"][p.stem] = rec
    for p in (src / "本地记录").glob("????????-*.json"):
        rec = json.loads(p.read_text(encoding="utf8"))
        s["batches"][p.stem] = {
            "kind": "旧版",
            "time": rec.get("time", ""),
            "new": rec["new"],
            "changes": rec["changes"],
        }
    for d in ("本地记录", "输出/批次"):
        for p in (src / d).rglob("*"):
            if p.is_file() and p.suffix.lower() in (".xlsx", ".json") and not p.name.startswith("~$"):
                rel = p.relative_to(src)
                out = safe(root, Path(db.OUTPUT) / "旧版留底" / rel)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(safe(src, rel), out)
    rows = inputs.catalog(s)
    result = calculate(rows, cfg, s)
    if result.entries != old["entries"] or result.links != old["links"] or result.held != set(old["held"]):
        raise ValueError("重算结果与原账不符，请先用旧版整理后再迁移。")
    s.update(details=result.details, questions=result.issues, issues=len(result.issues))
    archive.refresh(s)
    if s["pending"] != old["pending"]:
        raise ValueError("待归档清单与旧版不符。")
    output = root / db.REPORT
    output.parent.mkdir(parents=True, exist_ok=True)
    write_report(
        output,
        Result(s["entries"], s["details"], s["questions"], s["links"], set(s["held"])),
        s["coverage"],
        s["sources"],
    )
    for group, items in s["pending"].items():
        if not items:
            continue
        p = root / db.PENDING / (group + ".xlsx")
        p.parent.mkdir(parents=True, exist_ok=True)
        if group == "旧账更正":
            write_changes(p, items, s["archived"], s["archive_refs"])
        else:
            write_list(p, items)
        s["pending_files"][group] = {"token": archive.versions(s)[group], "hash": hash_file(p)}
    db.save(root, s, 0)
    after = db.load(root)
    if any(after[k] != old[k] for k in ("entries", "archived", "pending", "locked", "links", "manual")):
        raise ValueError("迁移校验失败。")
    vault.backup(root)


def migrate(source, target):
    src = Path(source).resolve()
    dest = Path(target).resolve()
    if (
        dest.is_relative_to(src)
        or src.is_relative_to(dest)
        or (dest.exists() and (not dest.is_dir() or any(dest.iterdir())))
    ):
        raise ValueError("请选用旧账目录以外的空目录。")
    check = _manifest(src)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as t:
        root = Path(t) / "转换"
        _convert(src, root)
        if check != _manifest(src) or (src / ".ledger-txn").exists():
            raise ValueError("旧账在读取期间发生变化，请重新迁移。")
        if dest.exists():
            dest.rmdir()
        root.rename(dest)
    return dest
