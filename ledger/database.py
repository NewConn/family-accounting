"""Portable database. Changes are committed under one revision, exports are replaceable."""

import json
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from .base import empty_state
from .config import check_config
from .store import dump, safe

DB = "data/ledger.db"
CONFIG = "config/config.json"
PREFS = "config/preferences.json"
OUTPUT = "data/导出"
REPORT = OUTPUT + "/家庭流水账.xlsx"
PENDING = OUTPUT + "/待归档"
MAPS = (
    "manual",
    "links",
    "archived",
    "overrides",
    "conflicts",
    "versions",
    "batches",
    "reports",
    "decisions",
)
SEQS = ("details", "questions", "journal")
SCHEMA = """
PRAGMA user_version=2;
CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE entries(id TEXT PRIMARY KEY, description TEXT NOT NULL, occurred TEXT NOT NULL,
 side TEXT NOT NULL CHECK(side in ('收入','支出')), category TEXT NOT NULL,
 cents INTEGER NOT NULL CHECK(cents>0 AND typeof(cents)='integer'), member TEXT NOT NULL);
CREATE INDEX by_date ON entries(occurred);
CREATE INDEX by_member ON entries(member,side);
CREATE TABLE files(digest TEXT PRIMARY KEY,path TEXT NOT NULL UNIQUE,info TEXT NOT NULL,rows_hash TEXT NOT NULL);
CREATE TABLE original_rows(digest TEXT REFERENCES files(digest),seq INTEGER,value TEXT NOT NULL,
 PRIMARY KEY(digest,seq));
CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
"""


def encode(x):
    return json.dumps(x, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def fresh():
    s = empty_state()
    s.update(
        version=2,
        book_id=uuid4().hex,
        revision=0,
        generation=0,
        raw={},
        deleted=[],
        seen=[],
        config={"版本": 1, "成员": [], "文件归属": {}, "分类规则": [], "核对决定": []},
        config_version=1,
        review={},
        pending_files={},
        archive_refs={},
        last_report="",
        stale=[],
        opened={},
    )
    s.update({k: {} for k in MAPS})
    s.update({k: [] for k in SEQS})
    return s


def _connect(root, mode):
    path = safe(Path(root), DB)
    if mode != "rwc" and not path.is_file():
        raise ValueError("未找到 data/ledger.db，请打开已有账本或恢复备份。")
    con = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=3)
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA trusted_schema=OFF")
    return con


def _check(con):
    version = con.execute("pragma user_version").fetchone()[0]
    if version not in (2, 3):
        raise ValueError("账本数据库版本不兼容，请使用对应版本的程序。")
    return version


def _pairs(con, table):
    return {k: json.loads(v) for k, v in con.execute(f"SELECT key,value FROM {table}")}


def _rows_hash(rows):
    return sha256(encode(rows).encode()).hexdigest()


def load(root):
    with closing(_connect(root, "ro")) as con:
        con.execute("BEGIN")
        version = _check(con)
        s = _pairs(con, "meta")
        s["entries"] = {k: v for k, *v in con.execute("SELECT * FROM entries")}
        s["files"] = {d: json.loads(v) for d, v in con.execute("SELECT digest,info FROM files")}
        s["raw"] = {k: [] for k in s["files"]}
        for digest, value in con.execute("SELECT digest,value FROM original_rows ORDER BY digest,seq"):
            s["raw"][digest].append(json.loads(value))
        for digest, path, checksum in con.execute("SELECT digest,path,rows_hash FROM files"):
            if _rows_hash(s["raw"][digest]) != checksum or path != s["files"][digest]["归档路径"]:
                raise ValueError("来源行或归档路径校验失败，请恢复备份。")
        for source in s.get("sources", []):
            key = source["文件摘要"]
            if not key.startswith("manual-") and len(s["raw"].get(key, ())) != source["实读笔数"]:
                raise ValueError("来源行数与实读笔数不符，请恢复备份。")
        s["config"] = check_config(_pairs(con, "settings"))
        for k in MAPS:
            s[k] = _pairs(con, k)
        for k in SEQS:
            s[k] = [json.loads(v) for (v,) in con.execute(f"SELECT value FROM {k} ORDER BY seq")]
        if s.get("version") != version or not s.get("book_id") or not isinstance(s.get("revision"), int):
            raise ValueError("账本版本不一致或结构不完整，请恢复备份。")
        if version == 3:
            _check_modern(s)
        return s


def _check_modern(s):
    from .finance import validate

    if not all(
        isinstance(s.get(k), dict) for k in ("registry", "finance", "omitted", "excluded", "undo_log")
    ) or not all(isinstance(s.get(k), list) for k in ("restoring", "exports", "activity")):
        raise ValueError("新版账本结构不完整，请从备份恢复。")
    try:
        registry = s["registry"]
        for key, row in s["entries"].items():
            origin = registry["origins"][key]
            category = registry["categories"][origin["id"]]
            if row[2:4] != [category["side"], category["name"]]:
                raise ValueError("流水与分类记录不一致，请恢复备份。")
        validate(s)
    except (KeyError, TypeError, AttributeError, IndexError) as e:
        raise ValueError("新版账本结构不完整，请从备份恢复。") from e


def _store(con, s):
    if s["version"] == 3:
        _check_modern(s)
    check_config(s["config"])
    other = set(MAPS + SEQS) | {"files", "raw", "entries", "config"}
    tables = {"meta": {k: v for k, v in s.items() if k not in other}, "settings": s["config"]}
    for table, values in {**tables, **{k: s[k] for k in MAPS}}.items():
        con.execute(f"DELETE FROM {table}")
        con.executemany(f"INSERT INTO {table} VALUES (?,?)", ((k, encode(v)) for k, v in values.items()))
    for table in SEQS:
        con.execute(f"DELETE FROM {table}")
        con.executemany(
            f"INSERT INTO {table} VALUES (?,?)", ((i, encode(v)) for i, v in enumerate(s[table]))
        )
    con.execute("DELETE FROM entries")
    con.executemany(
        "INSERT INTO entries VALUES (?,?,?,?,?,?,?)", ((k, *v) for k, v in s["entries"].items())
    )
    known = {k for (k,) in con.execute("SELECT digest FROM files")}
    if not known <= s["files"].keys() or s["raw"].keys() != s["files"].keys():
        raise ValueError("来源清单不完整")
    for d in s["files"].keys() - known:
        info = s["files"][d]
        con.execute(
            "INSERT INTO files VALUES (?,?,?,?)",
            (d, info["归档路径"], encode(info), _rows_hash(s["raw"][d])),
        )
        con.executemany(
            "INSERT INTO original_rows VALUES (?,?,?)",
            ((d, i, encode(v)) for i, v in enumerate(s["raw"][d])),
        )


def save(root, state, expected, meaningful=True):
    with closing(_connect(root, "rw")) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if _check(con) != state["version"]:
            raise ValueError("数据库与账本版本不符。")
        meta = _pairs(con, "meta")
        if (meta["revision"], meta["book_id"]) != (expected, state["book_id"]):
            raise ValueError("账本已变化，请刷新后重试。")
        revision = expected + 1
        generation = meta["generation"] + int(meaningful)
        _store(con, dict(state, revision=revision, generation=generation))
    state.update(revision=revision, generation=generation)
    return state


def initialize(root):
    root = Path(root)
    if any(
        (root / n).exists()
        for n in ("config.json", "本地记录", "手工账单.xlsx", "原始账单", "历史账", "输出")
    ):
        raise ValueError("检测到旧版账本，请使用迁移旧版。")
    if any(
        (root / n).exists() and (not (root / n).is_dir() or any((root / n).iterdir()))
        for n in ("config", "data")
    ):
        raise ValueError("目录已有配置或数据，请打开已有账本或恢复备份。")
    safe(root, DB).parent.mkdir(parents=True, exist_ok=True)
    s = fresh()
    with closing(_connect(root, "rwc")) as con, con:
        con.executescript(SCHEMA)
        for k in MAPS:
            con.execute(f"CREATE TABLE {k}(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        for k in SEQS:
            con.execute(f"CREATE TABLE {k}(seq INTEGER PRIMARY KEY,value TEXT NOT NULL)")
        _store(con, s)
    dump(safe(root, CONFIG), {"版本": 2, "自动备份保留": 10, "导出后打开": False})
    dump(safe(root, PREFS), {"版本": 2})
    return s


def promote(root, state):
    """Only used on a new or staged copy after 0.2 validation."""
    with closing(_connect(root, "rw")) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if _check(con) != 2 or state["version"] != 3:
            raise ValueError("迁移版本错误")
        _store(con, state)
        con.execute("PRAGMA user_version=3")
    return state
