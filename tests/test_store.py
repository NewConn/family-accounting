from pathlib import Path

import pytest

from ledger.store import Transaction, exclusive, recover, safe


def test_recover(tmp_path):
    original = tmp_path / "原件.json"
    original.write_text("v1")
    deleted = tmp_path / "移除.json"
    deleted.write_text("keep")
    tx = Transaction(tmp_path)
    tx.remove(deleted.name)
    tx.path("原件.json").write_text("v2")
    tx.path("子目录/新增文件").write_text("new")
    tx.prepare()
    tx.install()
    assert original.read_text() == "v2"
    assert not deleted.exists()
    recover(tmp_path)
    assert deleted.read_text() == "keep"
    assert original.read_text() == "v1"
    assert not (tmp_path / "子目录/新增文件").exists()


def test_delete_and_commit(tmp_path):
    f = tmp_path / "old"
    f.write_text("old")
    with Transaction(tmp_path) as tx:
        tx.path("new").write_text("new")
        tx.remove("old")
        tx.commit()
    recover(tmp_path)
    assert not f.exists()
    assert (tmp_path / "new").read_text() == "new"


def test_forbid_escape(tmp_path):
    with pytest.raises(ValueError):
        safe(tmp_path, "../secret")
    with exclusive(tmp_path), pytest.raises(RuntimeError), exclusive(tmp_path):
        pass


def test_failed_install(tmp_path, monkeypatch):
    (tmp_path / "A").write_text("old")
    real = Path.replace

    def fail(src, dst):
        if dst == tmp_path / "B":
            raise PermissionError()
        return real(src, dst)

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(PermissionError), Transaction(tmp_path) as tx:
        tx.path("A").write_text("edit")
        tx.path("B").write_text("edit")
        tx.commit()
    assert (tmp_path / "A").read_text() == "old"


@pytest.mark.parametrize("delete", [False, True])
def test_recover_skips_uninstalled_target(tmp_path, monkeypatch, delete):
    a, b = tmp_path / "A", tmp_path / "B"
    a.write_text("old")
    b.write_text("old")
    real = Path.replace

    def edit_next(src, dst):
        result = real(src, dst)
        if dst == a and a.read_text() == "edit":
            b.write_text("external")
        return result

    monkeypatch.setattr(Path, "replace", edit_next)
    tx = Transaction(tmp_path)
    tx.path("A").write_text("edit")
    if delete:
        tx.remove("B")
    else:
        tx.path("B").write_text("edit")
    with pytest.raises(RuntimeError, match="修改"):
        tx.commit()
    with exclusive(tmp_path):
        assert a.read_text() == "old"
        assert b.read_text() == "external"
    recover(tmp_path)
