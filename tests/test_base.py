import pytest

from ledger import archive
from ledger.base import STATE, BaseLedger
from ledger.config import load_config
from ledger.manual import MANUAL
from ledger.model import GROUPS
from ledger.store import Transaction


def test_create(tmp_path):
    l = BaseLedger(tmp_path)
    assert not l.state()["entries"]
    l.ensure_manual(["成员甲"])
    assert (tmp_path / MANUAL).is_file()
    assert load_config(tmp_path)["成员"][0]["姓名"] == "成员甲"
    rev = l.revision()
    (tmp_path / MANUAL).write_text("external")
    assert rev != l.revision()
    (tmp_path / STATE).unlink()
    with pytest.raises(ValueError):
        l.state()


def test_progress(tmp_path):
    l = BaseLedger(tmp_path)
    from ledger.store import dump

    dump(tmp_path / "config.json", load_config(tmp_path))
    s = l.state()
    s["entries"] = {"a": ["饭", "2026-01-01 00:00:00", "支出", "餐饮", 1000, "甲"]}
    s["batch"] = "20261220-001"
    with Transaction(tmp_path) as tx:
        l.stage_state(tx, s)
        tx.commit()
    g = GROUPS[0]
    token = archive.versions(s)[g]
    assert l.pending_path(g).is_file()
    l.lock_group(g, token)
    l.confirm({g: token})
    assert not l.pending_path(g).exists()
    assert l.state()["archived"] == s["entries"]
    l.undo()
    assert l.pending_path(g).is_file()
    assert not l.state()["archived"]


def test_recover_old_group(tmp_path):
    l = BaseLedger(tmp_path)
    from ledger.store import dump

    dump(tmp_path / "config.json", load_config(tmp_path))
    s = l.state()
    g = GROUPS[0]
    for amount in [10000, 7000]:
        s["entries"] = {"a": ["饭", "2026-01-01 00:00:00", "支出", "餐饮", amount, "甲"]}
        with Transaction(tmp_path) as tx:
            l.stage_state(tx, s)
            tx.commit()
    options = l.prior_groups()
    assert len(options) == 1
    l.restore_group(options[0][0])
    locked = l.state()
    assert locked["locked"][g]["a"][4] == 10000
    s = l.confirm({g: archive.versions(locked)[g]})
    assert s["pending"]["旧账更正"]["a"][4] == 7000
    with pytest.raises(ValueError):
        l.restore_group(options[0][0])


def test_empty_folders_after_first_interruption(tmp_path):
    (tmp_path / "原始账单" / "20260303-001").mkdir(parents=True)
    assert not BaseLedger(tmp_path).state()["entries"]


def test_confirm_only_opened_version_after_recalc(tmp_path):
    from ledger.store import dump

    ledger = BaseLedger(tmp_path)
    dump(tmp_path / "config.json", load_config(tmp_path))
    s = ledger.state()
    g = GROUPS[0]
    for amount in (10000, 7000):
        s["entries"] = {"a": ["饭", "2026-01-01 00:00:00", "支出", "餐饮", amount, "甲"]}
        with Transaction(tmp_path) as tx:
            ledger.stage_state(tx, s)
            tx.commit()
        if amount == 10000:
            original = archive.versions(s)[g]
            ledger.note_opened(g, original)
            s = ledger.state()
    with pytest.raises(ValueError, match="旧版"):
        ledger.confirm({g: archive.versions(s)[g]})
    ledger.restore_group(original)
    result = ledger.confirm({g: original})
    assert result["pending"]["旧账更正"]["a"][4] == 7000
    assert g not in result["opened"]


def test_stale_undo_cannot_undo_later_confirmation(tmp_path):
    from ledger.store import dump

    ledger = BaseLedger(tmp_path)
    dump(tmp_path / "config.json", load_config(tmp_path))
    s = ledger.state()
    s["entries"] = {
        "a": ["饭", "2026-01-01 00:00:00", "支出", "餐饮", 1000, "甲"],
        "b": ["工资", "2026-01-01 00:00:00", "收入", "工作收入", 1000, "甲"],
    }
    with Transaction(tmp_path) as tx:
        ledger.stage_state(tx, s)
        tx.commit()
    a, b, _ = GROUPS
    first = ledger.confirm({a: archive.versions(s)[a]})
    later = ledger.confirm({b: archive.versions(first)[b]})
    with pytest.raises(ValueError, match="变化"):
        ledger.undo(first["undo"]["confirmation_id"])
    assert ledger.state() == later
    assert ledger.undo(later["undo"]["confirmation_id"])["pending"][b]


def test_old_correction_stays_obsolete_after_repeated_confirmation(tmp_path):
    from ledger.store import dump

    ledger = BaseLedger(tmp_path)
    dump(tmp_path / "config.json", load_config(tmp_path))
    state = ledger.state()
    group = "旧账更正"
    state["archived"]["a"] = ["饭", "2026-01-01 00:00:00", "支出", "餐饮", 100, "甲"]
    state["archive_refs"] = {"a": "初始历史 第2行"}

    def stage(amount):
        state["entries"]["a"] = ["饭", "2026-01-01 00:00:00", "支出", "餐饮", amount, "甲"]
        with Transaction(tmp_path) as tx:
            ledger.stage_state(tx, state)
            tx.commit()
        return archive.versions(state)[group]

    state = ledger.confirm({group: stage(70)})
    first = state["archive_refs"]["a"]
    stale = stage(80)
    state = ledger.confirm({group: stage(100)})
    prior = state["archive_refs"]["a"]
    state = ledger.confirm({group: stage(70)})
    assert stale not in dict(ledger.prior_groups())
    assert state["archive_refs"]["a"] != first
    assert stage(80) != stale
    with pytest.raises(ValueError):
        ledger.restore_group(stale)
    assert ledger.undo()["archive_refs"]["a"] == prior
