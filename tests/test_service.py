import json
from pathlib import Path

import pytest
from openpyxl import load_workbook
from test_flow import month

from ledger.archive import versions
from ledger.base import MANUAL, REPORT
from ledger.books import write_list
from ledger.model import hash_file
from ledger.service import Ledger
from ledger.sources import MissingOriginal
from ledger.store import Transaction


def snapshot(root):
    return {p.relative_to(root): hash_file(p) for p in root.rglob("*") if p.is_file()}


def test_history_snapshot_once(tmp_path):
    x = tmp_path / "原表.xlsx"
    write_list(x, {"1": ["旧账", "2026-02-02 12:00:00", "支出", "家用", 8900, "未标明"]})
    ledger = Ledger(tmp_path / "账")
    first = ledger.run(history=x)
    assert first["entries"] == first["archived"]
    assert not any(first["pending"].values())
    assert first["batch_info"]["本次新增"] == 0
    assert ledger.run(history=x)["batch"] == first["batch"]
    x.write_bytes(b"changed")
    with pytest.raises(ValueError):
        ledger.run(history=x)
    local = ledger.root / first["history"]
    assert hash_file(local) == first["history_hash"]
    local.unlink()
    with pytest.raises(ValueError):
        ledger.run()


def test_locked_refund_and_manual_changes(tmp_path):
    ledger = Ledger(tmp_path / "账")
    path = ledger.ensure_manual(["乙"])
    book = load_workbook(path)
    book.active.append(["现金", "2026-04-01", "支出", "家用", 23, "乙"])
    book.save(path)
    original = hash_file(path)
    first = ledger.run(ledger.preview([month(tmp_path / "3.csv")]))
    assert first["batch"].endswith("-001")
    assert len(first["pending"]["新增支出"]) == 2
    assert original in [hash_file(p) for p in (ledger.root / "本地记录").rglob("*.xlsx")]
    token = versions(first)["新增支出"]
    ledger.lock_group("新增支出", token)
    changed = ledger.run(ledger.preview([month(tmp_path / "4.csv", True, True)]))
    assert changed["pending"] == first["pending"]
    assert changed["batch_info"]["本次变更"] == 1
    batch = changed["batch"]
    assert (ledger.root / f"输出/批次/{batch}/历史变更_{batch}.xlsx").exists()
    restarted = Ledger(ledger.root)
    confirmed = restarted.confirm({"新增支出": token})
    assert list(confirmed["pending"]["旧账更正"].values()) == [None]
    book = load_workbook(path)
    book.active.append(["买菜", "2026-04-04", "支出", "家用", 4, "乙"])
    book.save(path)
    state = restarted.run()
    assert len(state["pending"]["新增支出"]) == 1
    assert not state["pending"]["新增收入"]
    assert len(state["pending"]["旧账更正"]) == 1
    assert restarted.run()["batch"] == state["batch"]
    assert restarted.undo()["pending"]["新增支出"] == state["entries"]


def test_interrupted_install(tmp_path, monkeypatch):
    ledger = Ledger(tmp_path / "账")
    ledger.run(ledger.preview([month(tmp_path / "3.csv")]))
    book = load_workbook(ledger.root / MANUAL)
    book.active.append(["新账", "2026-04-04", "支出", "家用", 4, "甲"])
    book.save(ledger.root / MANUAL)
    before = snapshot(ledger.root)
    install = Transaction.install

    def fail(tx):
        install(tx)
        raise OSError("模拟写入中断")

    monkeypatch.setattr(Transaction, "install", fail)
    with pytest.raises(OSError, match="中断"):
        ledger.run(ledger.preview([month(tmp_path / "4.csv", True)]))
    assert snapshot(ledger.root) == before


def test_incomplete_export_only(tmp_path):
    ledger = Ledger(tmp_path / "账")
    before = snapshot(ledger.root)
    bills = ledger.preview([month(tmp_path / "3.csv")])
    assert snapshot(ledger.root) == before
    state = ledger.run(bills)
    (ledger.root / state["files"][bills[0].digest]["归档路径"]).unlink()
    before = snapshot(ledger.root)
    extra = ledger.preview([month(tmp_path / "4.csv", True)])
    with pytest.raises(MissingOriginal):
        ledger.run(extra)
    temp = Path(ledger.run(extra, temporary=True)["temporary"])
    assert "历史不完整" in temp.name
    after = snapshot(ledger.root)
    after.pop(temp.relative_to(ledger.root))
    assert after == before
    assert (ledger.root / REPORT).exists()


@pytest.mark.parametrize("name", ["config.json", MANUAL])
def test_external_edit_during_prepare(tmp_path, monkeypatch, name):
    ledger = Ledger(tmp_path / "账")
    path = ledger.ensure_manual(["甲"])
    book = load_workbook(path)
    book.active.append(["新账", "2026-04-04", "支出", "家用", 4, "甲"])
    book.save(path)
    before = snapshot(ledger.root)
    prepare = Transaction.prepare

    def edit(tx):
        (ledger.root / name).write_bytes(b"external")
        prepare(tx)

    monkeypatch.setattr(Transaction, "prepare", edit)
    with pytest.raises((RuntimeError, ValueError), match="修改"):
        ledger.run(members=["乙"])
    assert (ledger.root / name).read_bytes() == b"external"
    before[Path(name)] = hash_file(ledger.root / name)
    assert snapshot(ledger.root) == before


def test_batch_records_current_pending(tmp_path):
    ledger = Ledger(tmp_path / "账")
    for source in [month(tmp_path / "3.csv"), month(tmp_path / "4.csv", True)]:
        state = ledger.run(ledger.preview([source]))
        log = ledger.root / "本地记录" / (state["batch"] + ".json")
        record = json.loads(log.read_text(encoding="utf8"))
        assert record["pending"] == state["pending"]
        assert record["pending_files"] == state["pending_files"]
        assert hash_file(log) == state["batch_hash"]
