import pytest
from test_flow import month

from ledger import inputs, vault
from ledger.books import write_list
from ledger.migrate import migrate
from ledger.model import hash_file
from ledger.portable import Portable
from ledger.service import Ledger


@pytest.mark.parametrize("legacy", [False, True])
def test_special_names_survive_backup_and_restore(tmp_path, legacy):
    app = Portable(tmp_path / "新版")
    history = tmp_path / ".历史.xlsx"
    template = tmp_path / "~$手工.xlsx"
    bill = month(tmp_path / "~$账单.csv")
    write_list(history, {"h": ["工资", "2025-01-01 11:00:00", "收入", "工作收入", 300, "乙"]})
    write_list(template, {"m": ["午餐", "2025-02-02 12:00:00", "支出", "餐饮", 500, "甲"]})
    if legacy:
        old = Ledger(tmp_path / "旧版")
        old.run(old.preview([bill]), history=history)
        migrate(old.root, app.root)
    else:
        app.run(app.preview([bill]), history=history)
    app.run(template=template)
    archive = app.backup(tmp_path / "备份.zip")
    root = vault.restore(archive, tmp_path / "恢复")
    state = Portable(root).state()
    for path in (history, bill, template):
        digest = hash_file(path)
        info = state["files"][digest]
        assert info["原文件名"] == path.name
        assert hash_file(root / info["归档路径"]) == digest
    assert state["history"] == state["files"][hash_file(history)]["归档路径"]
    binding = state["config"]["文件归属"][hash_file(bill)]
    assert binding["归档路径"] == state["files"][hash_file(bill)]["归档路径"]


def test_unsupported_archive_path_rejected_before_copy(tmp_path):
    source = tmp_path / "账单.xlsm"
    source.write_bytes(b"test")
    rel = f"{inputs.ORIGINALS}/{source.name}"
    state = {"files": {}, "raw": {}}
    with pytest.raises(ValueError, match="归档"):
        inputs.register(tmp_path, state, source, [], rel, "1", "历史", hash_file(source))
    assert not (tmp_path / rel).exists()
    assert not state["files"]
