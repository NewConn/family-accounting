from datetime import datetime

import pytest
from openpyxl import Workbook, load_workbook

from ledger.books import write_changes, write_list, write_report
from ledger.model import HEAD, Result

TIME = "2026-02-01 15:20:58"
EXPENSE = ["=1+2", TIME, "支出", "家用", 1101, "未标明"]
INCOME = ["工资", TIME, "收入", "工作收入", 101, "甲"]


def sample():
    entries = {"Y": INCOME, "X": EXPENSE, "Z": ["公交", "2026-03-01 08:09:01", "支出", "交通", 10, "甲"]}
    details = [
        {
            "文件摘要": "test",
            "行号": n,
            "事件编号": k,
            "入账净额": v[4],
            "处理结果": "入账主行",
            "原方向": v[2],
        }
        for n, (k, v) in enumerate(entries.items(), 2)
    ]
    details.append(
        {
            "文件摘要": "test",
            "行号": 5,
            "事件编号": "X",
            "处理结果": "退款证据",
            "订单标识": "00001234567890123456789",
            "说明": "=SUM(1)",
        }
    )
    return Result(entries, details)


def test_empty(tmp_path):
    path = tmp_path / "report.xlsx"
    write_report(path, Result(), [])
    wb = load_workbook(path)
    assert wb.sheetnames == ["汇总", "月度收支", "分类统计", "待核对", "处理明细"]
    for ws in wb:
        assert ws.freeze_panes == "A2" and ws.auto_filter.ref and ws.max_row == 1


def test_report(tmp_path):
    path = tmp_path / "report.xlsx"
    data = sample()
    data.issues = [
        {"对象编号": "A", "建议动作": "单笔改分类"},
        {"对象编号": "B", "方向": "收入", "涉及金额": 1234, "原因": "待复核"},
    ]
    write_report(path, data, ["缺少三月"], [{"文件名": "匿名.xlsx", "文件摘要": "test", "实读笔数": 4}])
    wb = load_workbook(path)
    ws = wb.active
    assert ws.max_column == 6 and ws.max_row == 4 and ws.auto_filter.ref == "A1:F4"
    assert [c.value for c in ws[1]] == HEAD
    assert ws["B2"].value == datetime.fromisoformat(TIME)
    assert ws["B2"].number_format == "yyyy-mm-dd hh:mm"
    assert ws["A2"].value == "=1+2" and ws["A2"].data_type == "s"
    assert ws["E2"].number_format == "#,##0.00"
    assert ws["E2"].data_type == "n" and ws["E2"].value == 11.01
    months = list(wb["月度收支"].values)
    assert months[1] == ("2026-02", "全家", None, 1.01, 11.01, -10, 1, 1)
    assert ("2026-02", "个人", "未标明", 0, 11.01, -11.01, 0, 1) in months
    assert ("2026-03", "全家", None, "支出", "交通", 1, 0.1) in list(wb["分类统计"].values)
    assert wb["待核对"]["A2"].value == "B" and wb["待核对"]["H2"].value == 12.34
    detail = wb["处理明细"]
    cols = {c.value: c.column for c in detail[1] if c.value}
    assert detail.cell(5, cols["订单标识"]).value == "00001234567890123456789"
    assert detail.cell(5, cols["说明"]).data_type == "s"
    assert detail.cell(5, cols["汇总行号"]).value == 2
    assert detail.cell(5, cols["入账净额"]).value is None
    assert "缺少三月" in list(detail.values)[1] and detail["A2"].value == "匿名.xlsx"


def test_lists(tmp_path):
    path = tmp_path / "list.xlsx"
    write_list(path, sample().entries)
    wb = load_workbook(path)
    assert wb.sheetnames == ["汇总"] and wb.active["A2"].data_type == "s"
    write_changes(
        path, {"A": INCOME, "B": None, "C": EXPENSE}, {"A": EXPENSE, "B": INCOME}, {"A": "初始历史 第23行"}
    )
    ws = load_workbook(path).active
    assert [c.value for c in ws["A"][1:]] == ["修改", "移除", "核对后恢复"]
    assert "谁的收入" in ws["B2"].value and ws["D2"].value == 23
    assert ws["J2"].value == 11.01 and ws["P2"].value == 1.01 and ws["F2"].data_type == "s"


@pytest.mark.parametrize("error", ["missing", "duplicate", "amount", "source", "direction"])
def test_reject_invalid(tmp_path, error):
    r = sample()
    if error == "missing":
        r.details.pop(0)
    if error == "duplicate":
        r.details.append(dict(r.details[-1]))
    if error == "amount":
        r.details[0]["入账净额"] += 1
    if error == "direction":
        r.details[0]["原方向"] = "支出"
    with pytest.raises(ValueError):
        write_report(
            tmp_path / "report.xlsx",
            r,
            [],
            [{"文件摘要": "test", "实读笔数": 5 if error == "source" else 4}],
        )


@pytest.mark.parametrize(
    "sheet,cell,bad_value", [("月度收支", "D2", 100), ("汇总", "B2", TIME), ("处理明细", "Y2", 42)]
)
def test_reopen_check(monkeypatch, tmp_path, sheet, cell, bad_value):
    original = Workbook.save

    def damage(wb, path):
        wb[sheet][cell] = bad_value
        original(wb, path)

    monkeypatch.setattr(Workbook, "save", damage)
    with pytest.raises(ValueError):
        write_report(tmp_path / "report.xlsx", sample(), [])


def test_empty_date(tmp_path):
    with pytest.raises(ValueError):
        write_list(tmp_path / "bad.xlsx", {"A": ["午餐", "", "支出", "餐饮", 1200, "甲"]})


def test_issue_groups_are_separate(tmp_path):
    r = Result(
        issues=[
            {"对象编号": "a", "涉及金额": 500, "方向": "支出", "疑似退款额": 100},
            {"对象编号": "a", "涉及金额": 500, "方向": "支出"},
            {"对象编号": "b", "疑似退款额": 50},
            {"对象编号": "c", "涉及金额": 100, "方向": "收入", "建议动作": "单笔改分类"},
            {"对象编号": "d", "涉及金额": None},
        ]
    )
    path = tmp_path / "核对.xlsx"
    write_report(path, r, [])
    ws = load_workbook(path)["待核对"]
    assert [row[-3:] for row in list(ws.values)[1:5]] == [
        ("支出", 1, 5),
        ("退款待核", 1, 0.50),
        ("不可定量", 1, None),
        ("佐证或设置", 1, None),
    ]


def test_zero_month(tmp_path):
    path = tmp_path / "全年.xlsx"
    write_report(path, sample(), [])
    rows = list(load_workbook(path)["月度收支"].values)
    assert ("2026-03", "个人", "未标明", 0, 0, 0, 0, 0) in rows
