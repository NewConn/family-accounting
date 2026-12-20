"""Archive progress is local, versioned and independent of ledger calculation."""

from copy import deepcopy
from datetime import datetime
from uuid import uuid4

from .model import GROUPS, uid


def version(state, group, values):
    """Bind each correction to its specific confirmed baseline."""
    previous = {k: state.get("archived", {}).get(k) for k in values}
    refs = {k: state.get("archive_refs", {}).get(k) for k in values}
    return uid(group, values, previous, refs)


def versions(state):
    return {group: version(state, group, values) for group, values in state["pending"].items()}


def refresh(state):
    ledger = state["entries"]
    archived = state.setdefault("archived", {})
    locked = state.setdefault("locked", {})
    pending = {group: {} for group in GROUPS}
    reserved = set(state.get("held", []))
    for group, saved in locked.items():
        reserved.update(saved)
        pending[group] = deepcopy(saved)
    # A partially processed group keeps its exact rows. Other items wait for the next refresh.
    for key in sorted((ledger.keys() | archived.keys()) - reserved):
        value = ledger.get(key)
        if value == archived.get(key):
            continue
        group = "旧账更正" if key in archived else "新增" + value[2]
        if group not in locked:
            pending[group][key] = value
    state["pending"] = pending


def _check(state, group, token):
    if group not in GROUPS or not state["pending"][group] or versions(state)[group] != token:
        raise ValueError("清单为空或版本已更新，请重新打开文件核对")


def lock_group(state, group, token, enabled=True):
    _check(state, group, token)
    if enabled:
        state["locked"][group] = deepcopy(state["pending"][group])
    else:
        state["locked"].pop(group, None)
    refresh(state)


def confirm(state, selected):
    if not selected:
        raise ValueError("请选择已处理完的组")
    for group, token in selected.items():
        _check(state, group, token)
        opened = state.get("opened", {}).get(group)
        if opened and token != opened:
            raise ValueError(f"「{group}」上次打开的是旧版，请找回旧版或打开新版核实后确认。")
    keys = {k for group in selected for k in state["pending"][group]}
    arch = state["archived"]
    refs = state.setdefault("archive_refs", {})
    log = {
        "confirmation_id": uuid4().hex,
        "time": datetime.now().isoformat(timespec="seconds"),
        "versions": selected,
        "previous": {k: arch[k] for k in keys if k in arch},
        "refs": {k: refs[k] for k in keys if k in refs},
        "values": {g: state["pending"][g] for g in selected},
    }
    for group in selected:
        state.get("opened", {}).pop(group, None)
        state["locked"].pop(group, None)
        for i, k in enumerate(
            sorted(state["pending"][group], key=lambda k: ((state["pending"][group][k] or arch[k])[1], k)),
            2,
        ):
            arch[k] = deepcopy(state["pending"][group][k])
            refs[k] = f"{group} {log['confirmation_id']} 第{i}行"
    state["undo"] = deepcopy(log)
    refresh(state)
    return log


def undo(state, confirmation_id=None):
    if not state.get("undo"):
        raise ValueError("没有可撤销的确认")
    log = state["undo"]
    if confirmation_id is not None and confirmation_id != log.get("confirmation_id"):
        raise ValueError("上次确认已变化，请重新打开待归档核对。")
    keys = {k for values in log["values"].values() for k in values}
    if any(keys.intersection(values) for values in state["locked"].values()):
        raise ValueError("相关清单正在处理中，请先核实外部操作并解除锁定")
    for field, prior in [("archived", "previous"), ("archive_refs", "refs")]:
        for k in keys:
            state[field].pop(k, None)
        state[field].update(log[prior])
    state.pop("undo")
    refresh(state)
    return {"撤销": log}
