"""Durable local state, independent of the source-to-event calculation."""

import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from . import archive
from .config import check_config, load_config
from .manual import MANUAL, create_manual, read_manual
from .model import GROUPS, hash_file, uid
from .store import Transaction, dump, exclusive, safe

STATE = "本地记录/当前.json"
REPORT = "输出/家庭流水账.xlsx"
CONFIG = "config.json"
PENDING = "输出/待归档"


def add_members(config, names):
    existing = {m["姓名"] for m in config["成员"]}
    for name in names:
        name = name.strip()
        if name and name not in existing:
            config["成员"].append({"编号": "M" + uid(name), "姓名": name, "账户": []})
            existing.add(name)
    check_config(config)
    return [m["姓名"] for m in config["成员"]]


def empty_state():
    s = {
        "version": 1,
        "batch": "",
        "history": "",
        "entries": {},
        "links": {},
        "held": [],
        "manual": {},
        "files": {},
        "coverage": [],
        "sources": [],
        "issues": 0,
    }
    archive.refresh(s)
    return s


def read_state(root):
    path = safe(root, STATE)
    if not path.exists():
        folders = ("本地记录", "原始账单", "历史账", "输出/批次")
        if (
            any(p.is_file() for d in folders for p in (root / d).rglob("*"))
            or (root / REPORT).exists()
            or (root / MANUAL).exists()
        ):
            raise ValueError("已有历史文件但当前记录缺失。请恢复本地记录备份，避免重复入账。")
        return empty_state()
    if not (root / CONFIG).is_file():
        raise ValueError("缺少 config.json，请恢复备份。")
    try:
        state = json.loads(path.read_text(encoding="utf8"))
        identity = state.pop("checksum")
        if state.get("version") != 1 or identity != uid(state):
            raise ValueError()
        return state
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("本地记录校验不通过。请从备份恢复，不能覆盖原账。") from exc


class BaseLedger:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        with exclusive(self.root):
            pass

    def state(self):
        with exclusive(self.root):
            return read_state(self.root)

    def _snapshot(self):
        return {
            key: hash_file(path) if (path := safe(self.root, key)).is_file() else None
            for key in (CONFIG, STATE, MANUAL)
        }

    def revision(self, snapshot=None):
        return uid(*(digest or "" for digest in (snapshot or self._snapshot()).values()))

    def pending_path(self, group):
        if group not in GROUPS:
            raise ValueError("未知归档组")
        return safe(self.root, Path(PENDING) / (group + ".xlsx"))

    def ensure_manual(self, members=()):
        """Explicit manual-sheet command. Does not import changed rows."""
        with exclusive(self.root):
            before = self._snapshot()
            state = read_state(self.root)
            config = load_config(self.root)
            names = add_members(config, members)
            path = safe(self.root, MANUAL)
            if not path.exists() and state.get("manual_exists"):
                raise ValueError("手工账单丢失，请先从本地记录的手工备份恢复")
            if path.exists() and not members:
                return path
            with Transaction(self.root, before) as tx:
                if not path.exists():
                    create_manual(tx.path(MANUAL), names)
                else:
                    doc = read_manual(path, state.get("manual", {}), names)
                    # Do not assign IDs until the first successful calculation.
                    known = set(state.get("manual", {}))
                    sheet = doc.book["手工账单"]
                    for row in doc.rows:
                        if row.order not in known:
                            sheet.cell(row.line, 7).value = None
                    if doc.changed:
                        doc.save(tx.path(MANUAL))
                state["manual_exists"] = True
                dump(tx.path(CONFIG), config)
                self._save(tx, state)
                tx.commit()
            return path

    def _save(self, tx, state):
        dump(tx.path(STATE), {**state, "checksum": uid(state)})

    def stage_state(self, tx, state):
        """Persist current view and generate only changed pending groups."""
        self._stage_pending(tx, state)
        self._save(tx, state)

    def _stage_pending(self, tx, state):
        from .books import write_changes, write_list

        archive.refresh(state)
        tokens = archive.versions(state)
        saved = state.setdefault("pending_files", {})
        for group, items in state["pending"].items():
            path = self.pending_path(group)
            rel = path.relative_to(self.root)
            if not items:
                if group in saved:
                    tx.remove(rel)
                saved.pop(group, None)
                continue
            old = saved.get(group, {})
            if old.get("token") == tokens[group] and path.is_file() and hash_file(path) == old.get("hash"):
                continue
            target = tx.path(rel)
            if group == "旧账更正":
                write_changes(target, items, state["archived"], state.get("archive_refs", {}))
            else:
                write_list(target, items)
            saved[group] = {"token": tokens[group], "hash": hash_file(target)}
            payload = {
                "group": group,
                "items": items,
                "saved": datetime.now().isoformat(timespec="seconds"),
                "refs": {k: state.get("archive_refs", {}).get(k) for k in items},
                "batch": state["batch"],
                "token": tokens[group],
            }
            dump(tx.path(f"本地记录/清单版本/{tokens[group]}.json"), payload)

    @staticmethod
    def _available(state, record):
        group = record["group"]
        if (
            group not in GROUPS
            or group in state["locked"]
            or archive.versions(state)[group] == record["token"]
        ):
            return False
        occupied = set(state["held"]).union(*(set(d) for d in state["locked"].values()))
        items = record["items"]
        return (
            bool(items)
            and not occupied.intersection(items)
            and all(state.get("archive_refs", {}).get(k) == record["refs"][k] for k in items)
            and archive.version(state, group, items) == record["token"]
        )

    def prior_groups(self):
        with exclusive(self.root):
            state = read_state(self.root)
            options = []
            for p in safe(self.root, "本地记录/清单版本").glob("*.json"):
                record = json.loads(p.read_text(encoding="utf8"))
                if p.stem == record["token"] and self._available(state, record):
                    options.append(
                        (
                            p.stem,
                            f"{record['saved'].replace('T', ' ')}  {record['group']}  {len(record['items'])} 笔  {p.stem[:8]}",
                        )
                    )
            return sorted(options, key=lambda x: x[1], reverse=True)

    def restore_group(self, token):
        with exclusive(self.root):
            before = self._snapshot()
            state = read_state(self.root)
            if not token.isalnum():
                raise ValueError("清单编号无效")
            record = json.loads(
                safe(self.root, f"本地记录/清单版本/{token}.json").read_text(encoding="utf8")
            )
            if record["token"] != token or not self._available(state, record):
                raise ValueError("此版本已处理或与其他组有冲突，请核实后重试。")
            state["locked"][record["group"]] = record["items"]
            state.setdefault("opened", {})[record["group"]] = token
            with Transaction(self.root, before) as tx:
                self.stage_state(tx, state)
                tx.commit()
            return state

    def _change(self, op, *args):
        with exclusive(self.root):
            before = self._snapshot()
            state = read_state(self.root)
            if op is archive.confirm or op is archive.lock_group and args[-1]:
                for group in args[0] if op is archive.confirm else [args[0]]:
                    p = self.pending_path(group)
                    if not p.is_file() or hash_file(p) != state.get("pending_files", {}).get(group, {}).get(
                        "hash"
                    ):
                        raise ValueError("清单被外部编辑或移除，请重新整理并核对内容后再确认。")
                    before[p.relative_to(self.root).as_posix()] = state["pending_files"][group]["hash"]
            log = op(state, *args)
            name = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:10]
            with Transaction(self.root, before) as tx:
                dump(
                    tx.path(f"本地记录/归档确认/{name}.json"),
                    log or {"处理组": args, "快照": state["locked"]},
                )
                self.stage_state(tx, state)
                tx.commit()
            return state

    def lock_group(self, group, token, enabled=True):
        return self._change(archive.lock_group, group, token, enabled)

    def confirm(self, selected):
        return self._change(archive.confirm, selected)

    def undo(self, confirmation_id=None):
        return self._change(archive.undo, confirmation_id)

    def note_opened(self, group, token, previous=None):
        """Bind the dialog to the checked file before handing it to the OS."""
        with exclusive(self.root):
            before = self._snapshot()
            state = read_state(self.root)
            saved = state.get("pending_files", {}).get(group, {})
            path = self.pending_path(group)
            opened = state.setdefault("opened", {})
            if (
                token != saved.get("token")
                or token != archive.versions(state)[group]
                or opened.get(group) not in (previous, token)
                or not path.is_file()
                or hash_file(path) != saved["hash"]
            ):
                raise ValueError("清单已变动，请关闭窗口后重新核对或重算。")
            if opened.get(group) != token:
                opened[group] = token
                before[path.relative_to(self.root).as_posix()] = saved["hash"]
                with Transaction(self.root, before) as tx:
                    self._save(tx, state)
                    tx.commit()
            return path
