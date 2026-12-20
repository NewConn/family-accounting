from copy import deepcopy

import pytest

from ledger.archive import confirm, lock_group, refresh, undo, versions


def value(cents=100, direction="支出"):
    return ["饭", "2026-01-01 00:00:00", direction, "其他", cents, "甲"]


def test_archive():
    s = {"entries": {"p": value(10000), "q": value(5000, "收入")}}
    refresh(s)
    stale = versions(s)
    s["entries"]["p"] = value(7000)
    refresh(s)
    assert s["pending"]["新增支出"]["p"] == value(7000)
    with pytest.raises(ValueError):
        confirm(s, {"新增支出": stale["新增支出"]})
    confirm(s, {"新增支出": versions(s)["新增支出"]})
    assert s["pending"]["新增收入"] and not s["pending"]["新增支出"]
    s["entries"]["p"] = value(6000)
    refresh(s)
    assert s["pending"]["旧账更正"]["p"] == value(6000)
    undo(s)
    assert s["pending"]["新增支出"]["p"] == value(6000)


def test_partial():
    s = {"entries": {"p": value(), "q": value(200)}}
    refresh(s)
    orig = versions(s)
    lock_group(s, "新增支出", orig["新增支出"])
    del s["entries"]["p"]
    refresh(s)
    assert "p" in s["pending"]["新增支出"]
    confirm(s, {"新增支出": orig["新增支出"]})
    assert s["pending"]["旧账更正"] == {"p": None}
    confirm(s, {"旧账更正": versions(s)["旧账更正"]})
    s["entries"]["p"] = value()
    refresh(s)
    assert s["pending"]["旧账更正"] == {"p": value()}


def test_hold():
    s = {"entries": {}, "archived": {"p": value()}, "held": ["p"]}
    refresh(s)
    assert not any(s["pending"].values())


def test_confirm_atomic():
    s = {"entries": {"p": value(), "q": value(200, "收入")}}
    refresh(s)
    old = deepcopy(s)
    with pytest.raises(ValueError):
        confirm(s, {"新增支出": versions(s)["新增支出"], "新增收入": "xxx"})
    assert s == old
