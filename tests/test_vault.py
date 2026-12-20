import hashlib
import json
import sqlite3
from contextlib import closing
from zipfile import ZipFile

import pytest

from ledger import database, vault

DB = "data/ledger.db"
SOURCE = "data/原始账单/一 月/交易.csv"
CONFIG = "config/config.json"
OUTPUT = "data/导出/家庭流水账.xlsx"


@pytest.fixture
def book(tmp_path):
    root = tmp_path / "我的 账本"
    state = database.initialize(root)
    for name, content in {
        SOURCE: b"original",
        OUTPUT: b"report",
        "data/导出/~$lock.xlsx": b"",
        "data/导出/x.tmp": b"",
        "app/test.exe": b"",
    }.items():
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
    digest = hashlib.sha256(b"original").hexdigest()
    state["files"][digest] = {"归档路径": SOURCE}
    state["raw"][digest] = []
    state["entries"]["one"] = ["水果", "2026-12-01 10:00", "支出", "饮食", 100, "甲"]
    database.save(root, state, 0)
    return root


def test_roundtrip(book, tmp_path):
    with closing(sqlite3.connect(book / DB)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("INSERT INTO entries VALUES ('two','午餐','2026-12-01 12:00','支出','饮食',200,'乙')")
        db.commit()
        archive = vault.backup(book)
    target = tmp_path / "恢复 空目录"
    target.mkdir()
    assert vault.restore(archive, target) == target
    assert {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()} == {
        CONFIG,
        DB,
        "config/preferences.json",
        SOURCE,
        OUTPUT,
    }
    assert database.load(target)["entries"] == database.load(book)["entries"]
    assert len(database.load(target)["entries"]) == 2
    assert (target / SOURCE).read_bytes() == b"original"
    assert (target / OUTPUT).read_bytes() == b"report"
    with pytest.raises(ValueError):
        vault.restore(archive, book)
    assert (book / SOURCE).read_bytes() == b"original"


def test_backup_rotation(book):
    auto = vault.backup(book)
    manual = auto.with_name("我保留的.zip")
    assert vault.backup(book, manual) == manual
    (book / OUTPUT).write_bytes(b"regenerated")
    assert vault.backup(book) == auto
    (book / CONFIG).write_text('{"setting":1}')
    assert vault.backup(book) != auto
    for i in range(1, 11):
        with closing(sqlite3.connect(book / DB)) as db:
            db.execute("UPDATE meta SET value=? WHERE key='generation'", (i,))
            db.commit()
        latest = vault.backup(book)
    items = vault.list_backups(book)
    assert len(items) == 11
    assert items[0]["path"] == latest
    assert items[0]["time"] and items[0]["count"] == 1
    assert manual.is_file() and not auto.exists()


def rewrite(path, name, payload, update):
    with ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files[name] = payload
    if update:
        manifest = json.loads(files["manifest.json"])
        manifest["files"][name] = {"sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}
        files["manifest.json"] = json.dumps(manifest)
    with ZipFile(path, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)


@pytest.mark.parametrize("update", [True, False])
def test_tampered_payload(book, tmp_path, update):
    path = vault.backup(book)
    rewrite(path, SOURCE, b"tampered", update)
    with pytest.raises(ValueError, match="原件" if update else "摘要"):
        vault.restore(path, tmp_path / "target")
    assert not (tmp_path / "target").exists()
    assert vault.backup(book) != path


def test_incomplete_schema(book, tmp_path):
    path = vault.backup(book)
    with closing(sqlite3.connect(book / DB)) as db:
        db.execute("DROP TABLE settings")
    rewrite(path, DB, (book / DB).read_bytes(), True)
    with pytest.raises(ValueError):
        vault.restore(path, tmp_path / "target")
    assert not (tmp_path / "target").exists()


@pytest.mark.parametrize(
    "name",
    [
        "../escape",
        "data/导出/../escape.csv",
        OUTPUT + "/child.csv",
        "data/原始账单/../x",
        "app/run.exe",
        SOURCE.upper(),
        "data/导出/A.xlsx:stream",
        "data/导出/NUL.xlsx",
    ],
)
def test_invalid_archive(book, tmp_path, name):
    path = vault.backup(book)
    rewrite(path, name, b"extra", True)
    with pytest.raises(ValueError):
        vault.restore(path, tmp_path / "target")
    assert not (tmp_path / "target").exists()
    assert not (tmp_path / "escape").exists()
    assert vault.backup(book) != path


def test_reject_changed_source(book, tmp_path):
    first = vault.backup(book)
    (book / SOURCE).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="原件"):
        vault.backup(book)
    assert list(first.parent.glob("*.zip")) == [first]
    assert (vault.restore(first, tmp_path / "恢复") / SOURCE).read_bytes() == b"original"


def test_reject_corrupt_zip_and_unknown_schema(book, tmp_path):
    path = vault.backup(book)
    path.write_bytes(b"bad zip")
    with pytest.raises(ValueError):
        vault.restore(path, tmp_path / "target")
    with closing(sqlite3.connect(book / DB)) as db:
        db.execute("PRAGMA user_version=3")
    with pytest.raises(ValueError, match="版本"):
        vault.backup(book)


def test_failed_publish_keeps_previous_backup(book, monkeypatch):
    previous = vault.backup(book)
    (book / CONFIG).write_text('{"setting":2}')

    def fail(*args):
        raise PermissionError("disk")

    monkeypatch.setattr(ZipFile, "write", fail)
    with pytest.raises(PermissionError):
        vault.backup(book)
    assert list(previous.parent.iterdir()) == [previous]
    assert database.load(book)["entries"]["one"][4] == 100
