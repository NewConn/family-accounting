"""只读解析支付平台导出，摘要和数据来自同一份字节。"""

import csv
import hashlib
import io
import re
from pathlib import Path

from openpyxl import load_workbook

from .model import Bill, Row, money, stamp

_FIELDS = [
    "time",
    "kind",
    "party",
    "product",
    "direction",
    "cents",
    "method",
    "status",
    "order",
    "merchant",
    "note",
]
_HEADERS = {
    "支付宝": [
        "交易时间",
        "交易分类",
        "交易对方",
        "商品说明",
        "收/支",
        "金额",
        "收/付款方式",
        "交易状态",
        "交易订单号",
        "商家订单号",
        "备注",
    ],
    "微信": [
        "交易时间",
        "交易类型",
        "交易对方",
        "商品",
        "收/支",
        "金额(元)",
        "支付方式",
        "当前状态",
        "交易单号",
        "商户单号",
        "备注",
    ],
}


def _text(value):
    return "" if value is None else str(value).strip()


def _clean(value):
    text = _text(value)
    return "" if text == "/" else text


def _title(value):
    return "".join(_text(value).split()).translate(str.maketrans("（）／", "()/"))


def _csv_lines(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("gb18030")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    while True:
        line = reader.line_num + 1
        values = next(reader, None)
        if values is None:
            return
        yield line, values


def _tables(data, platform):
    if platform == "支付宝":
        yield "", _csv_lines(data)
        return
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in book.worksheets:
            sheet.reset_dimensions()
            yield sheet.title, enumerate(sheet.values, 1)
    finally:
        book.close()


def _metadata(bill, lines):
    header = "\n".join(lines)

    def field(name):
        match = re.search(rf"{name}[ \t]*[：:][ \t]*(.*)", header)
        if not match:
            return ""
        text = match[1].strip()
        if text.startswith("[") and text.endswith("]"):
            text = text[1:-1]
        return _clean(text)

    def instant(name):
        match = re.search(
            rf"{name}\s*[：:]\s*\[?(\d{{4}}[-/]\d{{1,2}}[-/]\d{{1,2}}\s+\d{{1,2}}:\d\d:\d\d)", header
        )
        return stamp(match[1]) if match else ""

    if bill.platform == "支付宝":
        bill.label = field("姓名")
        bill.account = field("支付宝账[户号]")
        if not bill.label or not bill.account:
            raise ValueError("账单头缺少姓名或支付宝账户")
    else:
        bill.label = field("微信昵称")
    bill.start = instant("起始时间")
    bill.end = instant("终止时间")
    bill.exported = instant("导出时间")
    if bill.start and bill.end and bill.start > bill.end:
        raise ValueError("账单起止时间颠倒")
    bill.scope = field("交易类型") or field("导出类型")
    # 只接受独立的统计单元格，昵称等自由文本也可能含有「共…笔」。
    counts = {
        int(match[1].replace(",", ""))
        for line in lines
        if (match := re.fullmatch(r"共\s*(\d+|\d{1,3}(?:,\d{3})+)\s*笔(?:\s*记录)?", line))
    }
    if len(counts) > 1:
        raise ValueError(f"声明笔数冲突 {sorted(counts)}，请重新导出")
    bill.declared = next(iter(counts), None)
    bill.complete = bool(bill.start and bill.end and bill.scope in ("全部", "全部交易") and counts)


def _row(bill, line, values, mapping):
    raw = {name: values[i] if i < len(values) else None for name, i in mapping.items()}
    fields = {name: _clean(value) for name, value in raw.items()}
    errors = []
    for key in ("order", "merchant", "counter"):
        value = raw.get(key)
        if (
            isinstance(value, float)
            or (isinstance(value, int) and len(str(value)) > 15)
            or re.fullmatch(r"\d+(?:\.\d+)?[Ee][+-]?\d+", fields.get(key, ""))
        ):
            fields[key] = ""
    try:
        fields["cents"] = money(raw["cents"])
    except ValueError as error:
        fields["cents"] = 0
        errors.append(str(error))
    try:
        fields["time"] = stamp(raw["time"])
    except ValueError as error:
        fields["time"] = ""
        errors.append(str(error))
    return Row(
        bill.platform,
        bill.digest,
        line,
        **fields,
        sheet=bill.sheet,
        exported=bill.exported,
        label=bill.label,
        raw={k: "" if v is None else str(v) for k, v in raw.items()},
        error="、".join(errors),
    )


def _parse(path, data, platform):
    bill = None
    for sheet, lines in _tables(data, platform):
        preamble = []
        mapping = {}
        for line, values in lines:
            if not any(_text(value) for value in values):
                continue
            titles = [_title(value) for value in values]
            required = _HEADERS[platform]
            if set(required).issubset(titles):
                if bill:
                    raise ValueError("发现多个明细表或表头，请核对导出文件")
                names = dict(zip(_FIELDS, required, strict=True))
                if "对方账号" in titles:
                    names["counter"] = "对方账号"
                if any(titles.count(name) > 1 for name in names.values()):
                    raise ValueError("账单表头有重复列")
                mapping = {key: titles.index(name) for key, name in names.items()}
                bill = Bill(
                    path, hashlib.sha256(data).hexdigest(), platform, "", "", "", "", "", [], sheet=sheet
                )
                _metadata(bill, preamble)
            elif mapping:
                bill.rows.append(_row(bill, line, values, mapping))
            else:
                preamble.extend(_text(v) for v in values if _text(v))
    if not bill:
        raise ValueError(f"未找到完整的{platform}明细表头，请检查文件格式")
    if bill.declared is not None and bill.declared != len(bill.rows):
        raise ValueError(f"声明 {bill.declared} 笔，实读 {len(bill.rows)} 笔，请重新导出")
    return bill


def read_bill(path: Path) -> Bill:
    platform = {".csv": "支付宝", ".xlsx": "微信"}.get(path.suffix.lower())
    if not platform:
        raise ValueError(f"{path.name}：请选择支付宝 CSV 或微信 XLSX")
    data = path.read_bytes()
    try:
        return _parse(path, data, platform)
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path.name}：请提供 UTF-8 或 GB18030 编码的 CSV") from exc
    except ValueError as exc:
        raise ValueError(f"{path.name}：{exc}") from exc
    except Exception as exc:
        raise ValueError(f"{path.name}：文件损坏或格式不正确，请重新导出") from exc
