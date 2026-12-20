from pathlib import Path

import pytest
from test_readers import sample_csv

from ledger.base import empty_state
from ledger.config import load_config
from ledger.model import Bill
from ledger.readers import read_bill
from ledger.sources import archive_name, import_sources
from ledger.store import Transaction


def test_name():
    b = Bill(Path("账单_甲_2026-02-01.csv"), "ab" * 32, "支付宝", "甲", "", "", "", "", [], member="甲")
    name = archive_name(b, "20260302-001", set())
    assert name.endswith("账单_甲_2026-03-02.csv")
    assert archive_name(b, "20260302-001", {name}) != name


def test_raw_archive(tmp_path):
    p = sample_csv(tmp_path)
    b = read_bill(p)
    cfg = load_config(tmp_path)
    state = empty_state()
    with Transaction(tmp_path) as tx:
        bills, new, skipped = import_sources(tmp_path, [b, b], {}, cfg, state, "20260302-001", tx)
        assert (len(bills), new, skipped) == (1, 1, 1)
        tx.commit()
    saved = tmp_path / state["files"][b.digest]["归档路径"]
    assert saved.read_bytes() == p.read_bytes()
    with Transaction(tmp_path) as tx:
        assert import_sources(tmp_path, [b], {}, cfg, state, "20260302-002", tx)[1:] == (0, 1)
    saved.write_bytes(b"bad")
    with pytest.raises(ValueError), Transaction(tmp_path) as tx:
        import_sources(tmp_path, [], {}, cfg, state, "20260302-003", tx)
