"""在独占锁内用全部来源试算，校验后一次提交。"""

import shutil
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from .base import CONFIG, MANUAL, REPORT, BaseLedger, add_members, read_state
from .books import write_changes, write_list, write_report
from .config import load_config
from .engine import calculate
from .identity import coverage
from .manual import create_manual, read_history, read_manual
from .model import hash_file
from .readers import read_bill
from .review import accept_missing, suggestions
from .sources import import_sources, source_rows
from .store import Transaction, dump, exclusive, safe


def _next_batch(root):
    day = datetime.now().strftime("%Y%m%d")
    numbers = [p.stem.split("-")[-1] for p in safe(root, "本地记录").glob(day + "-*.json")]
    number = max((int(n) for n in numbers if n.isdecimal()), default=0) + 1
    while True:
        name = f"{day}-{number:03}"
        if not any(safe(root, f"{d}/{name}").exists() for d in ("输出/批次", "原始账单")):
            return name
        number += 1


def _copy(source, target):
    digest = hash_file(source)
    shutil.copyfile(source, target)
    if hash_file(target) != digest:
        raise ValueError(f"{source.name} 正在修改，请关闭文件并重新整理。")
    return digest


def _history(tx, state, selected, batch, temporary):
    if state["history"]:
        path = safe(tx.root, state["history"])
        digest = state["history_hash"]
        if selected and hash_file(Path(selected)) != digest:
            raise ValueError("已经初始化历史账，请核实原快照，不能导入第二份历史。")
        if not path.is_file() or hash_file(path) != digest:
            raise ValueError("初始历史账丢失或已修改，请先恢复原快照。")
        return read_history(path)
    if not selected:
        return []
    source = Path(selected)
    name = "历史账/" + source.name
    path = safe(tx.root, name)
    if not temporary and not path.exists():
        path = tx.path(name)
        digest = _copy(source, path)
    else:
        if temporary:
            path = source
        digest = hash_file(source)
        if hash_file(path) != digest:
            raise ValueError("历史账目录有同名文件，请核对快照。")
    rows = read_history(path)
    state.update(history=name, history_hash=digest, history_batch=batch)
    for r in rows:
        value = [r.product, r.time, r.direction, r.kind, r.cents, r.member]
        state["entries"][r.order] = value
        state["archived"][r.order] = value
        state.setdefault("archive_refs", {})[r.order] = f"初始历史 第{r.line}行"
    return rows


def _manual(tx, state, names, choices, temporary):
    path = safe(tx.root, MANUAL)
    if not path.exists():
        if state.get("manual_exists"):
            raise ValueError("手工账单丢失，请恢复备份后再整理。")
        if not temporary:
            create_manual(tx.path(MANUAL), names)
        return []
    doc = read_manual(path, state["manual"], names, choices)
    if doc.changed and not temporary:
        _copy(path, tx.path(f"本地记录/手工备份/{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:8]}.xlsx"))
        doc.save(tx.path(MANUAL))
    state["manual"] = doc.snapshot
    return doc.rows


def _source(name, rows, batch):
    return {
        "文件名": Path(name).name,
        "文件摘要": rows[0].source,
        "平台": rows[0].platform,
        "起始时间": min(r.time for r in rows),
        "终止时间": max(r.time for r in rows),
        "实读笔数": len(rows),
        "批次": batch,
    }


def _diff(state, current):
    old = state["entries"]
    seen = set(state.get("seen", [])) | old.keys()
    new = {k: current[k] for k in current.keys() - seen}
    changes = {k: current.get(k) for k in seen if current.get(k) != old.get(k)}
    check = {**old, **new, **changes}
    if {k: v for k, v in check.items() if v is not None} != current or new.keys() & changes.keys():
        raise ValueError("批次变更与总账不符，无法提交。")
    state["seen"] = sorted(seen | current.keys())
    return new, changes


def _batch(tx, state, previous_batch, old, new, changes):
    batch = state["batch"]
    folder = f"输出/批次/{batch}"
    outputs = []
    if new:
        outputs.append(f"{folder}/本批新增_{batch}.xlsx")
        write_list(tx.path(outputs[-1]), new)
    if changes:
        outputs.append(f"{folder}/历史变更_{batch}.xlsx")
        refs = {
            k: f"{previous_batch} 第{n}行"
            for n, k in enumerate(sorted(old, key=lambda k: (old[k][1], k)), 2)
        }
        write_changes(tx.path(outputs[-1]), changes, old, refs)
    log = {
        **state,
        "batch": batch,
        "time": datetime.now().isoformat(timespec="seconds"),
        "outputs": outputs,
        "new": new,
        "changes": {k: [old.get(k), v] for k, v in changes.items()},
    }
    path = tx.path(f"本地记录/{batch}.json")
    dump(path, log)
    state.update(batch=batch, batch_hash=hash_file(path))


class Ledger(BaseLedger):
    def preview(self, paths):
        return [read_bill(Path(path)) for path in paths]

    def run(
        self,
        bills=(),
        bindings=None,
        history=None,
        choices=None,
        members=(),
        temporary=False,
        progress=None,
        expected=None,
        missing=(),
    ):
        notify = progress or (lambda message: None)
        with exclusive(self.root):
            before = self._snapshot()
            revision = self.revision(before)
            if expected is not None and revision != expected:
                raise ValueError("预览后配置、手工账单或本地记录已修改，请重新预览。")
            state = read_state(self.root)
            if state["batch"]:
                prior = safe(self.root, f"本地记录/{state['batch']}.json")
                if not prior.is_file() or hash_file(prior) != state["batch_hash"]:
                    raise ValueError("上批记录缺失或被修改，请恢复本地记录备份。")
            config = load_config(self.root)
            batch = _next_batch(self.root)
            notify("正在核验历史账和平台原件")
            with Transaction(self.root, before) as tx:
                initial = not state["history"] and bool(history)
                prior_manual = state["manual"]
                historical = _history(tx, state, history, batch, temporary)
                if initial:
                    add_members(config, (r.member for r in historical if r.member != "未标明"))
                add_members(config, members)
                all_bills, added, skipped = import_sources(
                    self.root, bills, bindings, config, state, batch, tx, temporary
                )
                names = add_members(config, ())
                manual = _manual(tx, state, names, choices, temporary)
                if not (all_bills or historical or manual or prior_manual and choices):
                    raise ValueError(
                        "没有有效输入。已有旧账请点「载入历史账」，也可以选择平台账单或填写手工账单。"
                    )
                if missing:
                    accept_missing(config, state.get("review", {}), missing)
                notify("正在核对交易、退款和跨来源重复记录")
                result = calculate(
                    [*historical, *manual, *(r for b in all_bills for r in b.rows)], config, state
                )
                old = state["entries"]
                new, changes = _diff(state, result.entries)
                publish = initial or added or new or changes or prior_manual != state["manual"] or missing
                state.update(
                    entries=result.entries,
                    links=result.links,
                    held=sorted(result.held),
                    review=suggestions(result),
                    issues=len(result.issues),
                    coverage=coverage(all_bills, config),
                    sources=source_rows(all_bills, state),
                    batch_info={
                        "本次新增": len(new),
                        "本次变更": len(changes),
                        "新增文件": added,
                        "跳过文件": skipped,
                    },
                )
                for item, b in zip(state["sources"], all_bills):
                    item["导出时间"] = b.exported
                if historical:
                    state["sources"].append(_source(state["history"], historical, state["history_batch"]))
                if manual:
                    state["sources"].append(_source(MANUAL, manual, batch if publish else state["batch"]))
                notify("正在生成并校验 Excel")
                target = REPORT
                if temporary:
                    absent = state["files"].keys() - {b.digest for b in all_bills}
                    warning = "历史不完整，临时结果，缺少原件：" + "、".join(
                        state["files"][k]["原文件名"] for k in sorted(absent)
                    )
                    state["coverage"].insert(0, warning)
                    target = f"输出/临时/家庭流水账_历史不完整_{batch}_{uuid4().hex[:8]}.xlsx"
                    state["temporary"] = str(safe(self.root, target))
                write_report(tx.path(target), result, state["coverage"], state["sources"])
                if not temporary:
                    state["manual_exists"] = True
                    cfg = tx.path(CONFIG)
                    dump(cfg, config)
                    if load_config(cfg.parent) != config:
                        raise ValueError("设置校验失败，请检查 config.json")
                    if publish:
                        previous_batch = state["batch"]
                        state["batch"] = batch
                        state.pop("batch_hash", None)
                    self._stage_pending(tx, state)
                    if publish:
                        _batch(tx, state, previous_batch, old, new, changes)
                    self._save(tx, state)
                notify("正在保存结果")
                tx.commit()
                return state
