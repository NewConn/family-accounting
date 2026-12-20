"""The 0.2 book service. Writes are serialized and checked against the UI revision."""

import json
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import adjustments, archive, books, exports, inputs, vault
from . import database as db
from .base import BaseLedger, add_members
from .config import check_config
from .engine import calculate
from .model import CATEGORIES, GROUPS, hash_file, stamp
from .readers import read_bill
from .review import accept_missing, suggestions
from .service import _diff
from .store import dump, exclusive, safe


def validated(values):
    desc, when, side, cat, cents, member = values
    if not str(desc).strip() or not member.strip() or member == "全家":
        raise ValueError("请填写账单简述和成员。")
    if side not in CATEGORIES or cat not in CATEGORIES[side]:
        raise ValueError("收支方向和分类不相符。")
    if type(cents) != int or not 0 < cents <= 999999999999999:
        raise ValueError("请填写大于 0 的金额。")
    return [desc.strip(), stamp(when), side, cat, cents, member.strip()]


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _key():
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6]


class Portable:
    modern = False

    def __init__(self, root):
        self.root = Path(root).resolve()

    def exists(self):
        return (self.root / db.DB).is_file()

    def _initialize(self):
        return db.initialize(self.root)

    def create(self):
        with exclusive(self.root):
            s = self._initialize()
            vault.backup(self.root)
            return s

    def state(self):
        with exclusive(self.root):
            if not self.exists():
                if any((self.root / p).exists() for p in ["config.json", "本地记录", "手工账单.xlsx"]):
                    raise ValueError("当前是旧版账本，请在账本管理中迁移。")
                if any(
                    (self.root / p).exists() and any((self.root / p).iterdir()) for p in ["config", "data"]
                ):
                    raise ValueError("数据库缺失，请在账本管理中恢复备份。")
                return db.fresh()
            return db.load(self.root)

    def revision(self):
        return self.state()["revision"]

    def preview(self, paths):
        return [read_bill(Path(p)) for p in paths]

    def _read(self, expected=None):
        s = db.load(self.root)
        if s["version"] == 3 and not self.modern:
            raise ValueError("请使用 0.3 打开新版账本。")
        if expected is not None and expected != s["revision"]:
            raise ValueError("账本已变化，请刷新后重试。")
        return s

    def _finish(self, s, meaningful=True, jobs=(), rollback=None):
        s["stale"] = list(dict.fromkeys([*s["stale"], *jobs]))
        db.save(self.root, s, s["revision"], meaningful)
        if rollback is not None:
            rollback.pop_all()  # The source rows are committed even if legacy Excel generation fails.
        if s["stale"]:
            exports.publish(self.root, s)
            db.save(self.root, s, s["revision"], False)
        return s

    def retry(self):
        with exclusive(self.root):
            s = self._read()
            return self._finish(s, False, ["全量账本", *GROUPS])

    def backup(self, destination):
        with exclusive(self.root):
            return vault.backup(self.root, Path(destination))

    def run(
        self,
        bills=(),
        bindings=None,
        history=None,
        members=(),
        progress=None,
        expected=None,
        missing=(),
        template=None,
        template_digest=None,
        decisions=(),
        config=None,
        auto_open=None,
        operation=None,
    ):
        notify = progress or (lambda x: None)
        with exclusive(self.root), ExitStack() as stack:
            if not self.exists():
                if expected not in (0, None):
                    raise ValueError("数据库缺失，请恢复备份。")
                self._initialize()
            s = self._read(expected)
            modern = s["version"] == 3
            if modern:
                self._begin(s, stack)

            cfg_path = safe(self.root, db.CONFIG)
            if not cfg_path.is_file():
                raise ValueError("缺少 config/config.json，请从备份恢复配置。")
            settings = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if not isinstance(settings, dict) or settings.get("版本") != 2:
                raise ValueError("config/config.json 版本或格式不符。")
            cfg_hash = hash_file(cfg_path)
            notify("正在核对版本并备份账本")
            vault.backup(self.root)
            cfg = s["config"]
            key = _key()
            before = set(s["files"])
            before_held = s["held"]
            if config is not None:
                cfg = s["config"] = check_config(deepcopy(config))
            notify("正在核对来源文件")
            rollback = stack.enter_context(ExitStack())
            initial = inputs.history(self.root, s, history, key, rollback) if history else 0
            add_members(cfg, members)
            added, skipped = inputs.platform_files(self.root, s, bills, bindings or {}, key, rollback)
            if template and template_digest and hash_file(template) != template_digest:
                raise ValueError("模板已被修改，请重新预览。")
            manual_count = inputs.template(self.root, s, template, key, rollback) if template else 0
            if template:
                added += int(bool(manual_count))
                skipped += int(not manual_count)
            prior_decisions = len(cfg["核对决定"])
            if missing:
                accept_missing(cfg, s.get("review", {}), missing)
            if decisions:
                for dec in decisions:
                    if dec.get("动作") == "停用决定":
                        for c in cfg["核对决定"]:
                            if dec["对象编号"] == c["对象编号"]:
                                c["启用"] = False
                    else:
                        cfg["核对决定"].append(dec)
            if modern and (missing or decisions):
                issues = {q["对象编号"]: q for q in s["questions"]}
                for dec in cfg["核对决定"][prior_decisions:]:
                    q = issues.get(dec["对象编号"], {})
                    dec.update(操作时间=_now(), 原因=q.get("原因", "人工决定"), 来源=q.get("平台", "人工"))
            kind = "整理"
            affected = []
            projected = []
            if operation:
                kind, affected, *projected = operation(s)
            elif history:
                kind = "载入历史"
            elif template:
                kind = "模板导入"
            elif bills:
                kind = "平台导入"
            elif missing or decisions:
                kind = "人工核对"
            elif config is not None or members:
                kind = "设置"
            if projected:
                # Category-only operations already produced a bounded snapshot. Replaying
                # source events could apply a recent identity mapping to unrelated transfers.
                (result,) = projected
            else:
                notify("正在核对重复交易、退款和人工修改")
                rows = inputs.catalog(s)
                if not rows and kind == "整理":
                    raise ValueError("没有有效输入，请载入历史账、导入账单或新增流水。")
                result = calculate(rows, cfg, s)
                adjustments.apply(result, s)
                if modern:
                    self._adjust(s, result)
            books._summary(result.entries)
            books._audit(result, s["sources"])
            old = s["entries"]
            new, changes = _diff(s, result.entries)
            if kind == "修改流水及规则" and (
                new or changes.keys() - set(affected) or None in changes.values()
            ):
                raise ValueError("重算会影响未确认的流水，请先整理并核对账本。")
            changed = bool(
                initial
                or added
                or new
                or changes
                or operation
                or missing
                or decisions
                or members
                or config is not None
                or sorted(result.held) != before_held
            )
            s.update(
                entries=result.entries,
                links=result.links,
                held=sorted(result.held),
                details=result.details,
                questions=result.issues,
                review=suggestions(result),
                issues=len(result.issues),
                batch_info={
                    "新增文件": added,
                    "跳过文件": skipped,
                    "本次新增": len(new),
                    "本次变更": len(changes),
                },
            )
            jobs = ["全量账本", *GROUPS]
            if changed:
                previous = s["batch"]
                s["batch"] = key
                refs = {
                    k: f"{previous} 第{i}行" for i, k in enumerate(books._ordered(old), 2) if k in changes
                }
                delta = {k: [old.get(k), v] for k, v in changes.items()}
                s["batches"][key] = {
                    "kind": kind,
                    "time": _now(),
                    "new": new,
                    "changes": delta,
                    "refs": refs,
                }
                s["journal"].append(
                    {
                        "id": key,
                        "time": _now(),
                        "kind": kind,
                        "keys": sorted(set(affected) | new.keys() | changes.keys()),
                        "before": {k: old.get(k) for k in changes},
                        "after": {**new, **changes},
                    }
                )
                jobs.append("批次/" + key)
            if modern:
                self._record(s, key, kind)
            else:
                exports.stage_versions(s)
            if kind in ("整理", "载入历史", "模板导入", "平台导入"):
                s["reports"][key] = exports.report(
                    s, old, new, changes, set(s["files"]) - before, initial, manual_count
                )
                if modern:
                    self._report(s, key)
                s["last_report"] = exports.key_path(key) if not modern else ""
                s["report_id"] = key
                jobs.append("报告/" + key)
            notify("正在保存账本" if modern else "正在保存账本并校验 Excel")
            if not cfg_path.is_file() or hash_file(cfg_path) != cfg_hash:
                raise ValueError("config/config.json 已变化，请重试。")
            result = self._finish(s, changed, jobs, rollback)
            if auto_open is not None:
                try:
                    settings["导出后打开"] = bool(auto_open)
                    with TemporaryDirectory(dir=cfg_path.parent) as td:
                        staged = Path(td) / "config.json"
                        dump(staged, settings)
                        if hash_file(cfg_path) != cfg_hash:
                            raise OSError("配置已变化")
                        staged.replace(cfg_path)
                except OSError as exc:
                    result["preference_error"] = f"账已保存，导出偏好未更新。{exc}"
            return result

    def add(self, values, expected=None):
        def op(s):
            v = validated(values)
            if v[5] == "未标明":
                raise ValueError("请填写实际成员")
            add_members(s["config"], [v[5]])
            k = "M" + uuid4().hex
            if self.modern:
                from .rules import manual

                manual(s, k, v)
            s["manual"][k] = v
            return "新增流水", [k]

        return self.run(operation=op, expected=expected)

    def edit(self, key, values, expected=None, confirm=False):
        return self.edit_many({key: values}, expected, confirm)

    def edit_many(self, values, expected=None, confirm=False, rule_command=None):
        def op(s):
            if not values:
                raise ValueError("请选择流水。")
            categories_only = not confirm
            for k, v in values.items():
                v = validated(v)
                if k not in s["entries"]:
                    raise ValueError("流水已变化")
                old = s["entries"][k]
                categories_only &= v[:3] == old[:3] and v[4:] == old[4:]
                if v[5] != "未标明":
                    add_members(s["config"], [v[5]])
                adjustments.edit(s, k, v)
                if self.modern:
                    from .rules import manual

                    manual(s, k, v)
                if confirm and k in s["conflicts"]:
                    adjustments.resolve(s, k, "custom", v[4])
            if rule_command and self.modern:
                from .rules import apply, project

                if rule_command.get("op") != "rule" or rule_command.get("selected"):
                    raise ValueError("编辑流水时只能同时保存规则。")
                apply(s, rule_command)
                if categories_only:
                    return "修改流水及规则", list(values), project(s, values)
                return "修改流水及规则", list(values)
            return "修改流水", list(values)

        return self.run(operation=op, expected=expected)

    def delete(self, keys, expected=None):
        def op(s):
            if not keys:
                raise ValueError("请选择流水。")
            for k in keys:
                if k not in s["entries"]:
                    raise ValueError("流水已变化")
                adjustments.delete(s, k)
            return "删除流水", list(keys)

        return self.run(operation=op, expected=expected)

    def resolve(self, key, choice, cents=None, expected=None):
        def op(s):
            adjustments.resolve(s, key, choice, cents)
            return "退款核对", [key]

        return self.run(operation=op, expected=expected)

    def export(self, path, keys=None, expected=None, batch=None):
        with exclusive(self.root):
            s = db.fresh() if keys == [] and not self.exists() else self._read(expected)
            path = Path(path).resolve()
            if path.is_relative_to(self.root) and (
                path.parts[len(self.root.parts)] in ("config", "app", "data") or path.exists()
            ):
                raise ValueError("请将导出副本保存到程序、配置与数据目录之外。")
            if batch:
                s["entries"] = s["batches"][batch]["new"]
                keys = list(s["entries"])
            return exports.export_copy(s, path, keys)

    def pending_path(self, group):
        return exports.pending_path(self.root, group)

    def _check_file(self, s, g, token):
        p = self.pending_path(g)
        if (
            g in s["stale"]
            or not p.is_file()
            or s["pending_files"].get(g) != {"token": token, "hash": hash_file(p)}
            or archive.versions(s)[g] != token
        ):
            raise ValueError("清单已变化或文件过期，请刷新导出并重新打开。")
        return p

    def note_opened(self, group, token, previous=None):
        with exclusive(self.root):
            s = self._read()
            p = self._check_file(s, group, token)
            if s["opened"].get(group) not in (previous, token):
                raise ValueError("其他窗口已打开另一版本。")
            if s["opened"].get(group) != token:
                s["opened"][group] = token
                db.save(self.root, s, s["revision"], False)
            return p

    def prior_groups(self):
        s = self.state()
        return sorted(
            (
                (v["token"], f"{v['saved']}   {v['group']}   {len(v['items'])} 笔    {v['token'][:8]}")
                for v in s["versions"].values()
                if BaseLedger._available(s, v)
            ),
            key=lambda x: x[1],
            reverse=True,
        )

    def _archive(self, action, *args):
        with exclusive(self.root):
            s = self._read()
            vault.backup(self.root)
            if action == "确认归档":
                for group, token in args[0].items():
                    self._check_file(s, group, token)
                    if s["opened"].get(group) != token:
                        raise ValueError("请先打开当前清单并核对版本，再确认归档。")
                log = archive.confirm(s, *args)
            elif action == "撤销确认":
                log = archive.undo(s, *args)
            elif action == "锁定清单":
                if args[2]:
                    self._check_file(s, args[0], args[1])
                archive.lock_group(s, *args)
                log = list(args)
            else:
                token = args[0]
                record = s["versions"].get(token)
                if not record or not BaseLedger._available(s, record):
                    raise ValueError("清单已处理或版本过期。")
                g = record["group"]
                s["locked"][g] = record["items"]
                s["opened"].pop(g, None)
                log = token
            s["journal"].append({"time": _now(), "id": _key(), "kind": action, "record": log})
            exports.stage_versions(s)
            return self._finish(s, True, GROUPS)

    def restore_group(self, token):
        return self._archive("找回旧版", token)

    def confirm(self, selected):
        return self._archive("确认归档", selected)

    def undo(self, confirmation_id=None):
        return self._archive("撤销确认", confirmation_id)

    def lock_group(self, group, token, enabled=True):
        return self._archive("锁定清单", group, token, enabled)
