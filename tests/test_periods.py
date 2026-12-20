from datetime import date, datetime
from pathlib import Path

from ledger.model import Bill
from ledger.periods import accounts, assess, gap_count


def entry(a, b, complete=True):
    return Bill(
        Path("账单"),
        a,
        "微信",
        "",
        "",
        "2026-03-" + a + " 00:00:00",
        "2026-03-" + b + " 23:59:59",
        "",
        [],
        member="甲",
        account_id="A",
        complete=complete,
    )


def test_seven_days_and_overlap():
    now = datetime(2026, 5, 21, 15)
    bills = [entry("01", "11"), entry("19", "31")]
    r = assess(bills, 2026, 3, now=now)
    assert r["missing"] == 7 and "03-12" in r["detail"]
    assert assess(bills + [entry("01", "31")], 2026, 3, now=now)["label"] == "重叠已覆盖"
    assert assess([entry("01", "31", False)], 2026, 3, now=now)["label"] == "未验证"
    assert assess(bills, 2026, 2, now=now)["missing"] == 0
    assert assess(bills, 2026, 2, date(2026, 2, 1), now)["missing"] == 28
    assert assess(bills, 2026, 5, now=now)["label"] == "进行中"
    assert assess(bills, 2026, 6, now=now)["missing"] == 0


def test_accounts_and_missing():
    state = {"sources": [], "config": {"成员": [{"姓名": "甲", "账户": [{"平台": "微信", "编号": "A"}]}]}}
    assert accounts(state) == {("甲", "微信", "A"): []}
    assert gap_count(state) == 0
    state["sources"] = [
        {
            "平台": "微信",
            "文件名": "账单.xlsx",
            "文件摘要": "A1",
            "成员": "甲",
            "账户编号": "A",
            "完整": True,
            "范围": "全部",
            "声明笔数": 0,
            "起始时间": "2025-01-01 00:00:00",
            "终止时间": "2025-01-31 23:59:59",
        }
    ]
    assert gap_count(state, datetime(2025, 3, 9)) == 1
    assert gap_count(state, datetime(2025, 2, 9)) == 0


def test_current_month_disconnected_spans():
    now = datetime(2026, 3, 12, 18)
    bills = [entry("01", "03"), entry("10", "11"), entry("12", "15"), entry("04", "09", False)]
    result = assess(bills, 2026, 3, now=now)
    assert result["label"] == "进行中" and not result["missing"] and not result["complete"]
    assert "2026-03-01 00:00:00 至 2026-03-03 23:59:59" in result["detail"]
    assert "2026-03-10 00:00:00 至 2026-03-12 18:00:00" in result["detail"]
