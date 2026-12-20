"""0.3 local book. Shared source calculation, separate finance and manual export transactions."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from . import adjustments, exchange, inputs, rules, vault
from . import database as db
from .config import check_config
from .engine import calculate
from .portable import Portable, _key, _now
from .store import exclusive


def _promote(root, state):
    if state["version"] != 2:
        raise ValueError("请选择 0.2 账本。")
    state.update(
        version=3,
        finance={},
        excluded={},
        omitted={},
        exports=[],
        stale=[],
        undo_log={},
        restoring=[],
        last_report="",
        activity=[],
        legacy_notice=any(state["pending"].values()),
    )
    for item in state["batches"].values():
        item["legacy"] = True
    rules.seed(state)
    return db.promote(root, state)


def upgrade(source, target):
    """Read old book through its backup API, migrate in staging and publish a new directory."""
    source, target = Path(source).resolve(), Path(target).resolve()
    if target.exists() or target.is_relative_to(source) or source.is_relative_to(target):
        raise ValueError("迁移请指定旧账本以外的新目录。")
    target.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=target.parent) as folder:
        stage = Path(folder) / "账本"
        snap = None
        if source.is_file():
            vault.restore(source, stage)
        elif (source / db.DB).exists():
            snap = vault.backup(source, Path(folder) / "旧账.zip")
            vault.restore(snap, stage)
            if db.load(source)["revision"] != db.load(stage)["revision"]:
                raise ValueError("原账本刚刚发生变化，请关闭旧程序重试。")
        else:
            from .migrate import migrate

            migrate(source, stage)
        s = db.load(stage)
        if s["version"] == 2:
            before = deepcopy(s["entries"])
            _promote(stage, s)
            if db.load(stage)["entries"] != before:
                raise ValueError("迁移校验失败，旧账未变。")
        if snap is not None:
            history = stage / vault.BACKUPS
            history.mkdir(exist_ok=True)
            snap.rename(history / f"升级前-{_key()}.zip")
        vault.backup(stage)
        stage.rename(target)
    return target


def _undo_state(s):
    return deepcopy(
        {k: s[k] for k in ("overrides", "deleted", "excluded", "restoring")}
        | {"decisions": s["config"]["核对决定"]}
    )


def _exclude(state, result):
    state["omitted"] = {}
    for k, record in state["excluded"].items():
        if k in result.entries:
            record["row"] = result.entries.pop(k)
        state["omitted"][k] = record["row"]
        for row in result.details:
            if row["事件编号"] == k and row["处理结果"] == "入账主行":
                row.update(处理结果="不计收支", 入账净额=None, 原因=record["reason"])
        if k in state["conflicts"]:
            result.held.discard(k)
            if k not in state["restoring"]:
                result.issues = [q for q in result.issues if q["对象编号"] != k]
            else:
                for q in result.issues:
                    if q["对象编号"] == k:
                        q.update(原因="恢复待确认，未计入。手改后退款发生变化")
    for q in result.issues:
        q["原因"] = q["原因"].replace("暂缓归档", "暂缓增量导出")


class Edition(Portable):
    modern = True

    def _initialize(self):
        return _promote(self.root, db.initialize(self.root))

    def state(self):
        s = super().state()
        if s["version"] != 3:
            if self.exists():
                raise ValueError("请从账本管理选择迁移旧版，生成独立的 0.3 副本。")
            s.update(version=3, finance={}, excluded={}, omitted={}, exports=[], activity=[], restoring=[])
        rules.seed(s)
        return s

    def _read(self, expected=None):
        s = super()._read(expected)
        if s["version"] != 3:
            raise ValueError("请先迁移旧账本。")
        return s

    def _begin(self, s, stack):
        stack.enter_context(rules.scope(s))
        self.undo_before = _undo_state(s)
        self.originals = deepcopy(s["registry"]["origins"])
        self.issues_before = {q["对象编号"] for q in s["questions"]}

    def _adjust(self, s, result):
        rules.freeze(s, result)
        _exclude(s, result)

    def _finish(self, s, meaningful=True, jobs=(), rollback=None):
        db.save(self.root, s, s["revision"], meaningful)
        if rollback is not None:
            rollback.pop_all()
        return s

    def _record(self, s, key, kind):
        if key not in s["batches"]:
            return
        batch = s["batches"][key]
        if kind.startswith("撤销"):
            original = self.undo_batch
            expected = {k: [b, a] for k, (a, b) in original["changes"].items()}
            expected.update({k: [v, None] for k, v in original["new"].items()})
            if batch["new"] or batch["changes"] != expected:
                raise ValueError("重算影响了其他流水，已取消撤销，请前往流水核实。")
        batch["disputes"] = {k: c["current"] for k, c in s["conflicts"].items() if k in s["entries"]}
        if kind in ("删除流水", "修改流水", "人工核对", "退款核对", "不计收支", "恢复计入"):
            after = _undo_state(s)
            if after != self.undo_before:
                current = s["registry"]["origins"]
                origins = {
                    k: self.originals.get(k)
                    for k in current.keys() | self.originals.keys()
                    if self.originals.get(k) != current.get(k)
                }
                s["undo_log"][key] = {"before": self.undo_before, "after": after, "origins": origins}

    def _report(self, s, key):
        r = s["reports"][key]
        r.pop("待归档", None)
        if key not in s["batches"]:
            r["batch"] = ""
        r["疑点"] = [q["对象编号"] for q in s["questions"] if q["对象编号"] not in self.issues_before]

    def rules(self, command, expected=None):
        def op(s):
            kind, keys = rules.apply(s, command)
            return kind, keys, rules.project(s, keys)

        return self.run(operation=op, expected=expected)

    def edit_rule(self, key, values, command, expected=None, confirm=False):
        return self.edit_many({key: values}, expected=expected, confirm=confirm, rule_command=command)

    def identity(self, cfg, expected=None):
        with exclusive(self.root):
            s = self._read(expected) if self.exists() else self._initialize()
            vault.backup(self.root)
            incoming = check_config(deepcopy(cfg))
            if incoming["文件归属"] != s["config"]["文件归属"]:
                raise ValueError("不能改写已导入文件的归属。")
            s["config"]["成员"] = incoming["成员"]
            s["activity"].append({"id": _key(), "time": _now(), "kind": "成员与账户", "ref": "身份映射"})
            return self._finish(s)

    def finance(self, command, expected=None):
        from . import finance

        with exclusive(self.root):
            s = self._read(expected) if self.exists() else self._initialize()
            vault.backup(self.root)
            ref = finance.apply(s, command)
            finance.validate(s)
            s["activity"].append({"id": _key(), "time": _now(), "kind": command["op"], "ref": ref})
            return self._finish(s)

    def exclude(self, key, reason="借贷本金", expected=None):
        def op(s):
            if key not in s["entries"] or key in s["held"] or key in s["conflicts"]:
                raise ValueError("请先处理未决问题或刷新流水。")
            s["excluded"][key] = {"reason": reason, "row": s["entries"][key]}
            return "不计收支", [key]

        return self.run(operation=op, expected=expected)

    def include(self, key, expected=None):
        def op(s):
            if key not in s["excluded"]:
                raise ValueError("流水已变化。")
            if key in s["conflicts"]:
                if key not in s["restoring"]:
                    s["restoring"].append(key)
            else:
                s["excluded"].pop(key)
            return "恢复计入", [key]

        return self.run(operation=op, expected=expected)

    def resolve(self, key, choice, cents=None, expected=None):
        def op(s):
            if key in s["restoring"]:
                # Validate against the omitted row without adding it to the pre-commit ledger.
                adjustments.resolve(dict(s, entries=s["omitted"]), key, choice, cents)
                s["restoring"].remove(key)
                s["excluded"].pop(key)
            else:
                adjustments.resolve(s, key, choice, cents)
            return "退款核对", [key]

        return self.run(operation=op, expected=expected)

    def reverse(self, key, expected=None):
        def op(s):
            record = s["undo_log"].get(key)
            if not record or record.get("reversed"):
                raise ValueError("此操作已经撤销或无法撤销。")
            ids = [j["id"] for j in s["journal"]]
            original = s["batches"][key]
            touched = set(original["changes"]) | set(original["new"]) | set(record["origins"])
            later = s["journal"][ids.index(key) + 1 :]
            safe = {"新增流水", "删除流水", "修改流水", "恢复计入", "不计收支"}
            if any(j["kind"] not in safe or touched.intersection(j.get("keys", [])) for j in later):
                raise ValueError("后续操作可能改变了原始依据，无法直接撤销，请在流水中核对。")
            for k, v in record.get("origins", {}).items():
                if v is None:
                    s["registry"]["origins"].pop(k, None)
                else:
                    s["registry"]["origins"][k] = deepcopy(v)
            before = deepcopy(record["before"])
            after = record["after"]
            if after["decisions"] != s["config"]["核对决定"]:
                raise ValueError("核对决定发生变化，请手动检查。")
            s["config"]["核对决定"] = before["decisions"]
            for name in ("deleted", "restoring"):
                diff = set(before[name]) ^ set(after[name])
                s[name] = sorted(set(s[name]) ^ diff)
            for name in ("overrides", "excluded"):
                for k in before[name].keys() | after[name].keys():
                    if before[name].get(k) != after[name].get(k):
                        if k not in before[name]:
                            s[name].pop(k, None)
                        else:
                            s[name][k] = before[name][k]
            record["reversed"] = True
            self.undo_batch = original
            return "撤销" + original["kind"], sorted(touched)

        return self.run(operation=op, expected=expected)

    def export(self, path, keys=None, expected=None, batch=None, options=None):
        options = options or (
            {"mode": "batch", "batch": batch}
            if batch
            else {"mode": "subset", "keys": keys}
            if keys is not None
            else {"mode": "all"}
        )
        with exclusive(self.root):
            if not self.exists() and keys == []:
                return exchange.publish(self.root, db.fresh(), path, options)
            s = self._read(expected)

            def record(result):
                s["exports"].append(dict(time=_now(), path=str(result), **exchange.summary(s, options)))
                db.save(self.root, s, s["revision"])

            with rules.scope(s):
                return exchange.publish(self.root, s, path, options, record)


def trial(state, config):
    """Recompute unsaved review choices on a detached copy."""
    work = deepcopy(state)
    work["config"] = deepcopy(config)
    with rules.scope(work):
        result = calculate(inputs.catalog(work), work["config"], work)
        adjustments.apply(result, work)
        rules.freeze(work, result)
        _exclude(work, result)
    return result
