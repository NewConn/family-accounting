"""Attach selected files to verified original sources. No recursive imports."""

import re
import shutil

from .identity import bind, suggest
from .model import hash_file
from .readers import read_bill
from .store import safe


class MissingOriginal(ValueError):
    pass


def _clean(name):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .") or "账单"


def archive_name(bill, batch, occupied):
    day = f"{batch[:4]}-{batch[4:6]}-{batch[6:8]}"
    member = _clean(bill.member)
    stem = _clean(bill.path.stem)
    stem = re.sub(r"_" + re.escape(member) + r"(?:_\d{4}-\d\d-\d\d)?$", "", stem)
    stem = stem[:76].rstrip(". ") or "账单"
    suffix = f"_{member[:32]}_{day}{bill.path.suffix}"
    taken = {s.casefold() for s in occupied}
    for n in (0, 8, 16, 32, 64):
        tag = ("_" + bill.digest[:n]) if n else ""
        rel = f"原始账单/{batch}/{stem}{tag}{suffix}"
        if rel.casefold() not in taken:
            return rel
    raise ValueError("归档文件名无法区分，请检查重复内容。")


def import_sources(root, bills, bindings, cfg, state, batch, tx, temporary=False):
    """Update the trial state only. Caller commits or rolls back files and state together."""
    files = state["files"]
    bindings = bindings or {}
    archive = safe(root, "原始账单")
    occupied = {v["归档路径"] for v in files.values()}
    found = {}
    missing = {}
    for digest, record in files.items():
        p = safe(root, record["归档路径"])
        if not p.is_relative_to(archive):
            raise ValueError("原始账单目录不符，请恢复备份。")
        if not p.is_file() or hash_file(p) != digest:
            missing[digest] = record
        else:
            found[digest] = p
    if missing and archive.exists():
        for p in archive.rglob("*"):
            if (
                p.is_file()
                and p.suffix.lower() in (".xlsx", ".csv")
                and p.resolve().is_relative_to(archive)
                and p not in found.values()
            ):
                digest = hash_file(p)
                if digest in missing:
                    found[digest] = p
                    rec = missing.pop(digest)
                    rec["归档路径"] = p.relative_to(root).as_posix()
                    if digest in cfg["文件归属"]:
                        cfg["文件归属"][digest]["归档路径"] = rec["归档路径"]
    incoming = {}
    count = skipped = 0
    for b in bills:
        if not b.path.is_file() or hash_file(b.path) != b.digest:
            raise ValueError(f"{b.path.name} 已移动或变动，请移除后重新添加。")
        if b.digest in incoming or b.digest in found:
            skipped += 1
        else:
            incoming[b.digest] = b
            missing.pop(b.digest, None)
    if missing and not temporary:
        raise MissingOriginal(
            "已归档的原件丢失或被修改，请重新添加原件或恢复备份："
            + "、".join(x["原文件名"] for x in missing.values())
        )
    all_bills = []
    for digest, path in found.items():
        b = read_bill(path)
        if b.digest != digest:
            raise ValueError(f"归档原件已变化：{path.name}")
        if digest not in cfg["文件归属"]:
            raise ValueError(f"{path.name} 缺少归属，请从备份恢复 config.json 或文件归属")
        name, account, _ = suggest(b, cfg)
        bind(b, cfg, name, account)
        all_bills.append(b)
    selected = sorted(incoming.values(), key=lambda b: (b.platform, b.digest))
    # Suggestions are derived before assigning new bindings, independent of drag order.
    defaults = {b.digest: suggest(b, cfg, selected) for b in selected}
    for b in selected:
        digest = b.digest
        default, account, reason = defaults[digest]
        member, chosen, remember = bindings.get(digest, (default, account, False))
        if not member:
            raise ValueError(f"{b.path.name} 需要选择成员（{reason}）")
        aid = bind(b, cfg, member, chosen, remember)
        all_bills.append(b)
        if temporary:
            continue
        rel = archive_name(b, batch, occupied)
        if safe(root, rel).exists():
            raise ValueError(f"文件已存在，不能覆盖：{rel}")
        occupied.add(rel)
        tmp = tx.path(rel)
        shutil.copyfile(b.path, tmp)
        if hash_file(tmp) != digest:
            raise ValueError(f"{b.path.name} 已变化，请重新预览。")
        info = {"原文件名": b.path.name, "归档路径": rel, "批次": batch}
        files[digest] = info
        cfg["文件归属"][digest] = {
            **info,
            "所属成员": member,
            "账户编号": aid,
            "平台": b.platform,
            "确认方式": reason if default == member else "手动选择",
        }
        count += 1
    return all_bills, count, skipped


def source_rows(bills, state):
    records = []
    for b in bills:
        info = state["files"].get(b.digest, {})
        records.append(
            {
                "文件名": info.get("原文件名", b.path.name),
                "文件摘要": b.digest,
                "平台": b.platform,
                "成员": b.member,
                "账户编号": b.account_id,
                "起始时间": b.start,
                "终止时间": b.end,
                "声明笔数": b.declared,
                "实读笔数": len(b.rows),
                "范围": b.scope,
                "批次": info.get("批次", "临时"),
            }
        )
    return records
