"""Public workflows with deterministic small files. No external apps or real personal data."""

import csv
import sys

import pytest
from openpyxl import load_workbook

from ledger.archive import versions
from ledger.base import REPORT
from ledger.model import hash_file
from ledger.service import Ledger


def month(path, refund=False, full=False):
    rows = [
        ["姓名：甲"],
        ["支付宝账户：001"],
        ["起始时间：[2026-03-01 00:00:00] 终止时间：[2026-04-30 23:59:59]"],
        ["导出交易类型：全部"],
        ["导出时间：[2026-05-01 00:00:00]"],
        [f"共{1 + int(refund) + int(full)}笔记录"],
        [
            "交易时间",
            "交易分类",
            "交易对方",
            "对方账号",
            "商品说明",
            "收/支",
            "金额",
            "收/付款方式",
            "交易状态",
            "交易订单号",
            "商家订单号",
            "备注",
        ],
        [
            "2026-03-15 07:20:35",
            "餐饮美食",
            "小店",
            "商户",
            "早餐",
            "支出",
            100,
            "信用卡",
            "交易成功",
            "0001",
            "0002",
            "",
        ],
    ]
    if refund:
        rows.append(
            [
                "2026-04-12 08:00:00",
                "退款",
                "小店",
                "商户",
                "早餐",
                "不计收支",
                30,
                "信用卡",
                "退款成功",
                "0001_part",
                "0002",
                "",
            ]
        )
        if full:
            second = rows[-1].copy()
            second[0], second[6], second[9] = "2026-04-17 09:05:00", 70, "0001_remaining"
            rows.append(second)
    with path.open("w", encoding="gb18030", newline="") as f:
        csv.writer(f).writerows(rows)
    return path


def test_paid_and_refunded(tmp_path):
    l = Ledger(tmp_path / "家庭账")
    start = l.run(l.preview([month(tmp_path / "一.csv")]))
    assert len(start["pending"]["新增支出"]) == 1
    l.confirm({"新增支出": versions(start)["新增支出"]})
    changed = l.run(l.preview([month(tmp_path / "二.csv", True)]))
    assert not changed["pending"]["新增支出"]
    assert next(iter(changed["entries"].values()))[4] == 7000
    assert len(changed["pending"]["旧账更正"]) == 1
    l.confirm({"旧账更正": versions(changed)["旧账更正"]})
    final = l.run(l.preview([month(tmp_path / "三.csv", True, True)]))
    assert not final["entries"]
    assert list(final["pending"]["旧账更正"].values()) == [None]


def test_user_tamper_and_deletion(tmp_path):
    l = Ledger(tmp_path / "家庭账")
    p = l.ensure_manual(["甲"])
    wb = load_workbook(p)
    wb.active.append(["补贴", "2026-05-01", "收入", "工作收入", 1234.56, "甲"])
    wb.save(p)
    s = l.run()
    assert len(s["pending"]["新增收入"]) == 1
    current = l.pending_path("新增收入")
    current.write_bytes(b"manually overwritten")
    with pytest.raises(ValueError):
        l.confirm({"新增收入": versions(s)["新增收入"]})
    s = l.run()
    assert load_workbook(current).active["E2"].value == 1234.56
    before = hash_file(l.root / REPORT)
    p.unlink()
    with pytest.raises(ValueError):
        l.run()
    assert before == hash_file(l.root / REPORT)


def test_revision_against_external_edits(tmp_path):
    l = Ledger(tmp_path / "家庭账")
    l.ensure_manual(["甲"])
    rev = l.revision()
    with (l.root / "config.json").open("a") as f:
        f.write(" ")
    with pytest.raises((ValueError, RuntimeError)):
        l.run(expected=rev)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 原生文件占用")
@pytest.mark.parametrize("locked", [REPORT, "输出/待归档/新增支出.xlsx"])
def test_windows_busy_file_then_retry(tmp_path, locked):
    app = Ledger(tmp_path / "中文路径 带空格")
    previous = app.run(app.preview([month(tmp_path / "之前.csv")]))
    changed = app.preview([month(tmp_path / "部分退款.csv", True)])
    files = {p: hash_file(p) for p in app.root.rglob("*") if p.is_file()}
    with (app.root / locked).open("rb"), pytest.raises(PermissionError):
        app.run(changed)
    assert app.state() == previous
    assert {p: hash_file(p) for p in app.root.rglob("*") if p.is_file()} == files
    final = app.run(changed)
    assert next(iter(final["pending"]["新增支出"].values()))[4] == 7000
    assert load_workbook(app.root / REPORT).active["E2"].value == 70
