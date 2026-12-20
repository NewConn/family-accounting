import sqlite3

import pytest

from ledger import database as db


def test_roundtrip(tmp_path):
    s = db.initialize(tmp_path)
    assert db.load(tmp_path) == s
    s["entries"]["a"] = ["早饭", "2026-01-02 12:00:00", "支出", "餐饮", 1300, "甲"]
    db.save(tmp_path, s, 0)
    assert s == db.load(tmp_path)
    with pytest.raises(ValueError):
        db.save(tmp_path, s, 0)
    with sqlite3.connect(tmp_path / db.DB) as con:
        assert con.execute("select cents from entries").fetchone() == (1300,)
        con.execute("pragma user_version=99")
    with pytest.raises(ValueError):
        db.load(tmp_path)


def test_missing_db(tmp_path):
    db.initialize(tmp_path)
    (tmp_path / db.DB).unlink()
    with pytest.raises(ValueError):
        db.initialize(tmp_path)


def test_missing_raw_rows(tmp_path):
    s = db.initialize(tmp_path)
    s["files"]["x"] = {"归档路径": "data/原始账单/一.csv"}
    s["raw"]["x"] = [{"line": 4}]
    db.save(tmp_path, s, 0)
    with sqlite3.connect(tmp_path / db.DB) as con:
        con.execute("delete from original_rows")
    with pytest.raises(ValueError, match="来源"):
        db.load(tmp_path)
