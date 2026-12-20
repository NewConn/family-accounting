import pytest
from openpyxl import load_workbook
from test_flow import month

from ledger import database as db
from ledger.books import write_list
from ledger.migrate import migrate
from ledger.model import hash_file
from ledger.service import Ledger


def test_migrate(tmp_path):
    old = Ledger(tmp_path / "旧")
    p = tmp_path / "历史.xlsx"
    write_list(p, {"h": ["工资", "2025-01-01 11:00:00", "收入", "工作收入", 300, "乙"]})
    first = old.run(old.preview([month(tmp_path / "一.csv")]), history=p)
    original = {p: hash_file(p) for p in old.root.rglob("*") if p.is_file()}
    root = tmp_path / "新版 账本"
    migrate(old.root, root)
    s = db.load(root)
    assert first["entries"] == s["entries"] and first["pending"] == s["pending"]
    assert len(s["raw"]) == 2 and list((root / "data/备份").glob("*.zip"))
    assert original == {p: hash_file(p) for p in old.root.rglob("*") if p.is_file()}
    with pytest.raises(ValueError):
        migrate(old.root, root)
    manual = old.root / "手工账单.xlsx"
    b = load_workbook(manual)
    b.active.append(["早餐", "2026-01-01", "支出", "餐饮", 5, "甲"])
    b.save(manual)
    with pytest.raises(ValueError, match="手工"):
        migrate(old.root, tmp_path / "待确认")
