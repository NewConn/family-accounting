from dataclasses import replace
from datetime import datetime
from hashlib import sha256

import pytest
from openpyxl import Workbook

from ledger.identity import aliases, bind, coverage, suggest
from ledger.readers import money, read_bill


def sample_csv(tmp_path, count=2, encoding="gb18030"):
    path = tmp_path / "账单.csv"
    path.write_text(
        "姓名：成员甲\n支付宝账户：00123\n"
        "起始时间：[2026-01-01 00:00:00] 终止时间：[2026-01-31 23:59:59]\n"
        "交易类型：[全部]\n导出时间：[2026-02-01 01:02:03]\n"
        f"共{count}笔记录\n"
        "交易分类,交易时间,交易对方,对方账号,商品说明,收/支,金额,收/付款方式,交易状态,交易订单号,商家订单号,备注,\n"
        '购物,2026-01-01 12:34:56,商家,0034,"日用,\n品",支出,"1,234.56",亲情卡,交易成功, 00123\t,/,/,\n'
        "购物,2026-01-02 12:34:56,商家,0034,物品,支出,0.001,现金,交易成功,456,/,/,\n",
        encoding=encoding,
    )
    return path


def sample_xlsx(tmp_path, duplicate=False, nickname=" 小⃣🍎 ", counts=(2,)):
    path = tmp_path / "账单.xlsx"
    book = Workbook()
    sheet = book.create_sheet("交易")
    for text in (f"微信昵称：[{nickname}]", "导出类型：[收入]", *(f"共{n}笔记录" for n in counts)):
        sheet.append([text])
    sheet.append(
        [
            "交易时间",
            "交易类型",
            "交易对方",
            "商品",
            "收/支",
            "金额（元）",
            "支付方式",
            "当前状态",
            "交易单号",
            "商户单号",
            "备注",
        ]
    )
    for order in ["00123456789012345678", 12345678901234567890]:
        sheet.append(
            [datetime(2026, 1, 2, 3, 4, 5), "转账", "乙", "/", "收入", 1.02, "/", "已到账", order, "/", "/"]
        )
    if duplicate:
        book.copy_worksheet(sheet)
    book.save(path)
    return path


@pytest.mark.parametrize("encoding", ["gb18030", "utf-8-sig"])
def test_alipay(tmp_path, encoding):
    assert money("¥1,234.56") == 123456
    path = sample_csv(tmp_path, encoding=encoding)
    bill = read_bill(path)
    assert bill.digest == sha256(path.read_bytes()).hexdigest()
    assert (bill.label, bill.platform, bill.account) == ("成员甲", "支付宝", "00123")
    assert (bill.start, bill.end) == ("2026-01-01 00:00:00", "2026-01-31 23:59:59")
    assert bill.exported == "2026-02-01 01:02:03"
    assert len(bill.rows) == 2 and bill.complete
    first, second = bill.rows
    assert first.cents == 123456 and first.counter == "0034"
    assert first.order == "00123" and not first.merchant
    assert first.product.splitlines() == ["日用,", "品"]
    assert second.line == 10 and second.error


def test_wechat(tmp_path):
    bill = read_bill(sample_xlsx(tmp_path))
    assert bill.sheet == "交易" and not bill.complete
    assert bill.scope == "收入"
    assert bill.label == "小⃣🍎" and bill.platform == "微信"
    first, second = bill.rows
    assert first.time == "2026-01-02 03:04:05" and first.cents == 102
    assert first.order == "00123456789012345678"
    assert not second.order


def test_mismatch_and_ambiguous(tmp_path):
    with pytest.raises(ValueError, match="3.*2"):
        read_bill(sample_csv(tmp_path, 3))
    with pytest.raises(ValueError, match="多"):
        read_bill(sample_xlsx(tmp_path, True))


def test_count_only_from_statistic(tmp_path):
    with pytest.raises(ValueError, match="3.*2"):
        read_bill(sample_xlsx(tmp_path, nickname="共2笔", counts=(3,)))
    assert read_bill(sample_xlsx(tmp_path, nickname="共3笔")).declared == 2
    with pytest.raises(ValueError, match="声明.*冲突"):
        read_bill(sample_xlsx(tmp_path, counts=(2, 3)))


def test_ownership(tmp_path):
    ali = read_bill(sample_csv(tmp_path))
    wx = read_bill(sample_xlsx(tmp_path))
    config = {"成员": [], "文件归属": {}}
    assert suggest(ali, config)[0] == "成员甲"
    assert not suggest(wx, config)[0]
    aid = bind(wx, config, "成员甲", remember=True)
    assert suggest(wx, config)[:2] == ("成员甲", aid)
    assert wx.rows[0].account == aid and wx.rows[0].member == "成员甲"
    assert ("微信", wx.label) not in aliases(config)
    bind(ali, config, "成员甲")
    assert aliases(config)["支付宝", "00123"] == {"成员甲"}
    with pytest.raises(ValueError):
        bind(ali, config, "成员乙")


def test_identity_conflict(tmp_path):
    config = {"成员": [], "文件归属": {}}
    ali = read_bill(sample_csv(tmp_path))
    wx = read_bill(sample_xlsx(tmp_path))
    bind(ali, config, "成员甲")
    with pytest.raises(ValueError, match="实名"):
        suggest(replace(ali, label="成员乙"), config)
    assert not suggest(replace(ali, account="00124"), config)[0]
    bind(wx, config, "成员甲", remember=True)
    other = replace(wx, digest="other", rows=[])
    bind(other, config, "成员乙", remember=True)
    assert not suggest(other, config)[0]
    bind(other, config, "成员乙", remember="replace")
    assert suggest(other, config)[0] == "成员乙"
    assert wx.rows[0].member == "成员甲"
    assert not aliases(config).get(("微信", wx.label))


def test_coverage(tmp_path):
    config = {"成员": [], "文件归属": {}}
    jan = read_bill(sample_csv(tmp_path))
    bind(jan, config, "成员甲")
    feb = replace(jan, start="2026-02-04 00:00:00", end="2026-02-28 23:59:59")
    gap = replace(jan, start="2026-02-01 00:00:00", end="2026-02-03 23:59:59", rows=[], declared=0)
    reports = coverage([feb, jan, jan, replace(gap, complete=False)], config, "2026-02-28")
    assert any("有重叠" in r for r in reports)
    assert any("建议补导 2026-02-01 至 2026-02-03" in r for r in reports)
    assert not any("缺口" in r for r in coverage([jan, feb, gap], config, "2026-02-28"))


def test_masked_accounts(tmp_path):
    config = {"成员": [], "文件归属": {}}
    masked = replace(read_bill(sample_csv(tmp_path)), account="1***3")
    first = bind(masked, config, "成员甲")
    other = replace(masked, digest="另一份", label="成员乙", rows=[])
    assert not suggest(other, config)[0]
    assert bind(other, config, "成员乙", "+") != first
    assert not aliases(config)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("selection", ["+", "="])
def test_same_batch_masked_accounts(tmp_path, reverse, selection):
    config = {"成员": [], "文件归属": {}}
    masked = replace(read_bill(sample_csv(tmp_path)), account="1***3")
    bills = [masked, replace(masked, digest="另一份", rows=[])]
    if reverse:
        bills.reverse()
    assert suggest(masked, config, [masked, replace(masked)])[0] == "成员甲"
    for bill in bills:
        name, account, reason = suggest(bill, config, bills)
        assert not name and not account and "脱敏" in reason
    first, second = (bind(b, config, "成员甲", selection) for b in bills)
    assert (first == second) == (selection == "=")
    assert bind(bills[0], config, "成员甲", first) == first


def test_existing_wechat_binding(tmp_path):
    config = {"成员": [], "文件归属": {}}
    bill = read_bill(sample_xlsx(tmp_path))
    first = bind(bill, config, "成员甲")
    other = replace(bill, digest="另一份", rows=[])
    second_config = {"成员": [], "文件归属": {}}
    assert bind(other, second_config, "成员甲") == first
    assert bind(other, config, "成员甲", "+") != first
    with pytest.raises(ValueError, match="多个微信"):
        bind(bill, config, "成员甲")
    config["文件归属"][bill.digest] = {"所属成员": "成员甲", "账户编号": first}
    assert bind(bill, config, "成员甲") == first
