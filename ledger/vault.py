"""Portable ledger backups. The caller holds the book's exclusive write lock."""

import hashlib
import json
import os
import shutil
import sqlite3
import stat
from contextlib import closing, suppress
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile
from zlib import error as ZlibError

from . import database
from .model import hash_file
from .store import safe

DB = database.DB
CONFIG = database.CONFIG
PREFS = database.PREFS
ORIGINALS = "data/原始账单/"
EXPORTS = "data/导出/"
BACKUPS = "data/备份"
MANIFEST = "manifest.json"


def _allowed(name):
    if name in {CONFIG, PREFS, DB}:
        return True
    parts = name.split("/")
    return (
        name.startswith((ORIGINALS, EXPORTS))
        and "\\" not in name
        and all(
            part
            and not part.startswith((".", "~$"))
            and not os.path.isreserved(part)
            and ":" not in part
            and part[-1] not in ". "
            for part in parts
        )
        and Path(name).suffix.lower() in {".xlsx", ".csv", ".json", ".txt", ".xls"}
    )


def _inventory(root):
    paths = {CONFIG: safe(root, CONFIG)}
    if safe(root, PREFS).is_file():
        paths[PREFS] = safe(root, PREFS)
    for folder in (ORIGINALS, EXPORTS):
        base = safe(root, folder)
        if not base.exists():
            continue

        # Do not silently drop inaccessible originals or reports.
        def fail(error):
            raise error

        for directory, _, files in base.walk(on_error=fail):
            for file in files:
                name = (directory / file).relative_to(root).as_posix()
                if _allowed(name):
                    paths[name] = safe(root, name)
    return paths


def _describe(paths):
    return {name: {"size": p.stat().st_size, "sha256": hash_file(p)} for name, p in paths.items()}


def _readonly(path):
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))


def _identity(snapshot, files):
    try:
        with _readonly(snapshot) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            if db.execute("PRAGMA user_version").fetchone() not in ((2,), (3,)):
                raise ValueError("不支持此账本版本。")
            if (
                db.execute("PRAGMA integrity_check").fetchone() != ("ok",)
                or db.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise ValueError("账本数据库完整性校验失败。")
            meta = dict(db.execute("SELECT key,value FROM meta WHERE key IN ('book_id','generation')"))
            book_id = json.loads(meta["book_id"])
            generation = json.loads(meta["generation"])
            if not isinstance(book_id, str) or not book_id or type(generation) is not int:
                raise ValueError("账本编号或版本无效。")
            for digest, path in db.execute("SELECT digest,path FROM files"):
                if (
                    not isinstance(path, str)
                    or not path.startswith(ORIGINALS)
                    or (path not in files or files[path]["sha256"] != digest)
                ):
                    raise ValueError(f"账本原件丢失或摘要不符：{path}")
            count = db.execute("SELECT COUNT(id) FROM entries").fetchone()[0]
    except (sqlite3.Error, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("账本数据库损坏或缺少关键记录。") from exc
    relevant = {k: v for k, v in files.items() if k == CONFIG or k.startswith(ORIGINALS)}
    fingerprint = hashlib.sha256(json.dumps(relevant, sort_keys=True).encode()).hexdigest()
    return {"book_id": book_id, "generation": generation, "fingerprint": fingerprint, "count": count}


def _manifest(archive):
    entries = archive.infolist()
    names = {item.filename.casefold() for item in entries}
    if len(names) != len(entries) or MANIFEST not in names:
        raise ValueError("备份缺少清单或路径重复。")
    if any(parent.as_posix() in names for name in names for parent in Path(name).parents):
        raise ValueError("备份文件与目录路径冲突。")
    if archive.getinfo(MANIFEST).file_size > 16 * 1024**2:
        raise ValueError("备份清单过大。")
    header = json.loads(archive.read(MANIFEST))
    if not isinstance(header, dict) or header.get("version") != 2:
        raise ValueError("备份版本不受支持。")
    files = header["files"]
    if not isinstance(files, dict) or not {DB, CONFIG} <= files.keys() or len(files) != len(entries) - 1:
        raise ValueError("备份缺少必要文件或清单不匹配。")
    for entry in entries:
        name = entry.filename
        if entry.orig_filename != name or stat.S_ISLNK(entry.external_attr >> 16):
            raise ValueError("备份包含非法路径。")
        if name != MANIFEST and (
            not _allowed(name) or name not in files or files[name]["size"] != entry.file_size
        ):
            raise ValueError(f"备份文件路径或大小不符：{name}")
    datetime.fromisoformat(header["time"])
    if type(header["count"]) is not int or not isinstance(header["book_id"], str):
        raise ValueError("备份清单信息无效。")
    return header


def _check(path, target=None, expected=None):
    """Always verify payloads before reusing a backup or publishing a restore."""
    try:
        with ZipFile(path) as archive:
            header = _manifest(archive)
            if expected is not None and header != expected:
                raise ValueError("备份清单已变化。")
            for name, record in header["files"].items():
                with archive.open(name) as src:
                    if target is None:
                        digest = hashlib.file_digest(src, "sha256").hexdigest()
                    else:
                        output = target / name
                        output.parent.mkdir(parents=True, exist_ok=True)
                        with output.open("xb") as dest:
                            shutil.copyfileobj(src, dest)
                        digest = hash_file(output)
                if digest != record["sha256"]:
                    raise ValueError(f"备份摘要不符：{name}")
            return header
    except (
        BadZipFile,
        KeyError,
        TypeError,
        RuntimeError,
        EOFError,
        ZlibError,
        json.JSONDecodeError,
    ) as exc:
        raise ValueError("备份文件损坏或清单不完整。") from exc


def _catalog(root):
    items = []
    for path in safe(root, BACKUPS).glob("*.zip"):
        if path.is_symlink():
            continue
        try:
            with ZipFile(path) as archive:
                header = _manifest(archive)
        except ValueError, KeyError, TypeError, RuntimeError, OSError, BadZipFile, EOFError, ZlibError:
            continue
        items.append((path, header))
    return sorted(items, key=lambda item: item[1]["time"], reverse=True)


def list_backups(root: Path) -> list[dict]:
    return [
        {"path": path, "time": header["time"], "count": header["count"]}
        for path, header in _catalog(root.resolve())
    ]


def backup(root: Path, destination: Path | None = None) -> Path:
    root = root.resolve()
    now = datetime.now()
    automatic = destination is None
    if automatic:
        destination = safe(root, BACKUPS) / f"自动-{now:%Y%m%d-%H%M%S-%f}-{uuid4().hex[:8]}.zip"
    elif destination.suffix.lower() != ".zip" or destination.exists():
        raise ValueError("请选择尚不存在的 ZIP 备份文件。")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix=".backup-") as temp:
        snapshot = Path(temp) / DB
        snapshot.parent.mkdir()
        with _readonly(safe(root, DB)) as source, closing(sqlite3.connect(snapshot)) as copy:
            source.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")
        paths = _inventory(root)
        paths[DB] = snapshot
        files = _describe(paths)
        identity = _identity(snapshot, files)
        _validate_book(Path(temp))
        old = []
        if automatic:
            for path, header in _catalog(root):
                if (
                    header.get("auto") == path.name
                    and path.name.startswith("自动-")
                    and header["book_id"] == identity["book_id"]
                ):
                    old.append(path)
                    if identity.items() <= header.items():
                        with suppress(ValueError, OSError):
                            _unpack(path, Path(temp) / uuid4().hex, expected=header)
                            return path
        header = dict(
            version=2,
            time=now.isoformat(timespec="microseconds"),
            files=files,
            auto=destination.name if automatic else None,
            **identity,
        )
        staged = Path(temp) / "archive.zip"
        with ZipFile(staged, "x", ZIP_DEFLATED) as archive:
            for name, file in paths.items():
                archive.write(file, name)
            archive.writestr(MANIFEST, json.dumps(header, ensure_ascii=False))
        _check(staged, expected=header)
        staged.rename(destination)
    for path in old[9:]:
        with suppress(OSError):
            path.unlink()
    return destination


def _validate_book(root):
    try:
        database.load(root)
    except (sqlite3.Error, KeyError, TypeError, IndexError) as exc:
        raise ValueError("账本数据库缺少必要的记录或表。") from exc


def _unpack(archive, stage, expected=None):
    header = _check(archive, target=stage, expected=expected)
    if not _identity(stage / DB, header["files"]).items() <= header.items():
        raise ValueError("备份账本与清单不一致。")
    _validate_book(stage)


def restore(archive: Path, target: Path) -> Path:
    if (
        target.is_symlink()
        or target.is_junction()
        or (target.exists() and (not target.is_dir() or any(target.iterdir())))
    ):
        raise ValueError("请将备份恢复到空目录。")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix=".restore-") as temp:
        stage = Path(temp) / "book"
        _unpack(archive, stage)
        for folder in (BACKUPS, ORIGINALS, EXPORTS):
            (stage / folder).mkdir(exist_ok=True)
        if target.exists():
            target.rmdir()
        stage.rename(target)
    return target
