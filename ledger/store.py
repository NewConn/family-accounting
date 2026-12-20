"""Local, single-writer transaction with recoverable file replacement."""

import json
import os
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path

from .model import hash_file

STAGE = ".ledger-txn"


def safe(root: Path, name) -> Path:
    base = root.resolve()
    path = (base / name).resolve()
    if (
        not path.is_relative_to(base)
        or path == base
        or any(":" in part for part in path.relative_to(base).parts)
    ):
        raise ValueError(f"无效账本路径：{name}")
    return path


def dump(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fp:
        json.dump(obj, fp, ensure_ascii=False, indent=2, allow_nan=False)
        fp.write("\n")
        fp.flush()
        os.fsync(fp.fileno())


@contextmanager
def exclusive(root: Path):
    """OS releases the lock on process exit, even if the GUI terminates."""
    root.mkdir(parents=True, exist_ok=True)
    with safe(root, ".ledger.lock").open("a+b") as fp:
        try:
            if os.name == "nt":
                import msvcrt

                fp.seek(0)
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("账本正在由另一个操作更新，请稍后重试。") from exc
        recover(root)
        yield


def _clean(stage):
    # Rename first, so partially cleaned journals are never replayed.
    trash = stage.with_name(".ledger-done-" + uuid.uuid4().hex)
    stage.replace(trash)
    shutil.rmtree(trash, ignore_errors=True)


def recover(root: Path):
    """Roll back only files actually changed by an unfinished install."""
    stage = safe(root, STAGE)
    if not stage.exists():
        return
    if not (stage / "owned").is_file():
        raise RuntimeError(f"未识别的暂存目录，请核对并移开：{stage}")
    marker = stage / "prepared.json"
    if marker.exists() and not (stage / "committed").exists():
        plan = json.loads(marker.read_text(encoding="utf-8"))
        for rel, old, new in reversed(plan):
            # The atomic move itself records installation, even across a crash.
            if new and safe(stage / "new", rel).exists():
                continue
            if not new and (stage / "removed").exists() and not safe(stage / "removed", rel).exists():
                continue
            target = safe(root, rel)
            actual = hash_file(target) if target.is_file() else None
            if actual == old:
                continue
            if actual != new:
                raise RuntimeError(f"恢复时检测到文件在外部变化，请保留现场并检查：{target}")
            if old is None:
                target.unlink()
            else:
                backup = safe(stage / "backup", rel)
                if hash_file(backup) != old:
                    raise RuntimeError(f"无法校验恢复文件：{backup}")
                temp = stage / "restore.tmp"
                shutil.copy2(backup, temp)
                temp.replace(target)
    _clean(stage)


class Transaction:
    """Create inside exclusive(root). Destinations are relative to data root."""

    def __init__(self, root: Path, expected=None):
        self.root = root.resolve()
        self.expected = expected or {}
        self.stage = safe(self.root, STAGE)
        self.stage.mkdir()
        (self.stage / "owned").touch()
        self.files = {}
        self.plan = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.stage.exists():
            recover(self.root)

    def _rel(self, name):
        rel = safe(self.root, name).relative_to(self.root)
        if rel.parts[0].lower().startswith(".ledger"):
            raise ValueError("保留路径")
        return rel.as_posix()

    def path(self, name):
        rel = self._rel(name)
        path = safe(self.stage / "new", rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.files[rel] = path
        return path

    def remove(self, name):
        self.files[self._rel(name)] = None

    def prepare(self):
        # Older journals used unlink and have no removed directory.
        (self.stage / "removed").mkdir()
        for rel, src in self.files.items():
            target = safe(self.root, rel)
            new = hash_file(src) if src else None
            old = hash_file(target) if target.exists() else None
            if rel in self.expected and old != self.expected[rel]:
                raise RuntimeError(f"文件已在其他窗口修改，请重新预览：{target.name}")
            if old == new:
                continue
            if old:
                backup = safe(self.stage / "backup", rel)
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, backup)
                if hash_file(backup) != old:
                    raise RuntimeError(f"文件正在变化：{target.name}")
            self.plan.append([rel, old, new])
        tmp = self.stage / "plan.tmp"
        dump(tmp, self.plan)
        tmp.replace(self.stage / "prepared.json")

    def install(self):
        # Includes read-only inputs and files skipped because the bytes matched.
        for rel, digest in self.expected.items():
            target = safe(self.root, rel)
            if (hash_file(target) if target.exists() else None) != digest:
                raise RuntimeError(f"文件已在其他窗口修改，请重新预览：{target.name}")
        for rel, old, new in self.plan:
            target = safe(self.root, rel)
            if (hash_file(target) if target.exists() else None) != old:
                raise RuntimeError(f"文件已在其他窗口修改，请重新预览：{target.name}")
            if new:
                target.parent.mkdir(parents=True, exist_ok=True)
                self.files[rel].replace(target)
            else:
                removed = safe(self.stage / "removed", rel)
                removed.parent.mkdir(parents=True, exist_ok=True)
                target.replace(removed)

    def commit(self):
        self.prepare()
        self.install()
        (self.stage / "committed").touch()
        _clean(self.stage)
