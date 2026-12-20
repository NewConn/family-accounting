"""账单输入、计算结果和序列化约定。时间为本地墙钟时间，金额全程以分为单位。"""

import hashlib
import json
import re
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

HEAD = ["账单简述", "日期", "收支", "分类", "金额", "所属成员"]
DEFAULT_CATEGORIES = {
    "支出": [
        "餐饮",
        "家用",
        "交通",
        "娱乐",
        "购物",
        "学习办公",
        "医疗",
        "人情",
        "子女",
        "财税",
        "旅游",
        "其他",
    ],
    "收入": ["工作收入", "其他收入", "理财收入", "其他"],
}
CURRENT_BOOK = ContextVar("category_book", default=None)


def category_names(side, active=False):
    book = CURRENT_BOOK.get()
    if book is None:
        return DEFAULT_CATEGORIES[side]
    return [
        item["name"]
        for item in book["registry"]["categories"].values()
        if item["side"] == side and (not active or item["active"])
    ]


class _Categories(Mapping):
    """Include retired categories for validating existing entries in this transaction."""

    def __iter__(self):
        return iter(DEFAULT_CATEGORIES)

    def __len__(self):
        return len(DEFAULT_CATEGORIES)

    def __getitem__(self, side):
        if side not in DEFAULT_CATEGORIES:
            raise KeyError(side)
        return category_names(side)


CATEGORIES = _Categories()
GROUPS = ("新增支出", "新增收入", "旧账更正")


def money(value) -> int:
    text = str(value).strip().removeprefix("¥").removeprefix("￥").strip()
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", text):
        raise ValueError("金额格式无效")
    try:
        amount = Decimal(text.replace(",", ""))
        if amount > Decimal("9999999999999.99") or amount != amount.quantize(Decimal("0.01")):
            raise ValueError("金额超出精度或超过两位小数")
        return int(amount * 100)
    except InvalidOperation as exc:
        raise ValueError("金额格式无效") from exc


def stamp(value) -> str:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime.combine(value, datetime.min.time())
    else:
        text = str(value).strip().replace("/", "-")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            raise ValueError("日期格式无效，请使用 YYYY-MM-DD HH:mm")
    if dt.year < 1900 or dt.tzinfo:
        raise ValueError("请使用有效的本地日期")
    return dt.isoformat(sep=" ", timespec="seconds")


def hash_file(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def uid(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


@dataclass
class Row:
    platform: str
    source: str
    line: int
    time: str
    kind: str
    party: str
    product: str
    direction: str
    cents: int
    method: str
    status: str
    order: str
    merchant: str
    note: str = ""
    counter: str = ""
    exported: str = ""
    sheet: str = ""
    member: str = ""
    account: str = ""
    error: str = ""
    raw: dict = field(default_factory=dict)
    label: str = ""


@dataclass
class Bill:
    path: Path
    digest: str
    platform: str
    label: str
    account: str
    start: str
    end: str
    exported: str
    rows: list[Row]
    complete: bool = True
    sheet: str = ""
    member: str = ""
    account_id: str = ""
    declared: int | None = None
    scope: str = ""


@dataclass
class Result:
    entries: dict[str, list] = field(default_factory=dict)  # 编号 → 六列，ISO时间，整数分
    details: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)
    links: dict[str, str] = field(default_factory=dict)
    held: set[str] = field(default_factory=set)


def fingerprint(row: Row, event: str) -> str:
    return uid(event, row.cents, row.status, row.direction, row.order, row.member, row.time, row.product)


def detail(row, event, reason, action, net=None, refund=None):
    return {
        "文件摘要": row.source,
        "表名": row.sheet,
        "行号": row.line,
        "平台": row.platform,
        "账户编号": row.account,
        "原始时间": row.time,
        "类型": row.kind,
        "对方": row.party,
        "说明": row.product,
        "原方向": row.direction,
        "原金额": row.cents,
        "状态": row.status,
        "订单标识": row.order,
        "版本编号": uid(
            row.platform,
            row.account,
            row.order,
            row.time,
            row.direction,
            row.cents,
            row.status,
            row.method,
            row.merchant,
        ),
        "角色": row.kind,
        "事件编号": event,
        "证据指纹": fingerprint(row, event),
        "处理结果": action,
        "原因": reason,
        "主记录": event,
        "累计退款": refund,
        "入账净额": net,
        "规则编号": "",
        "所属成员": row.member,
        "支付方式": row.method,
        "商户单号": row.merchant,
        "备注": row.note,
    }


def issue(row, event, reason, action, fp="", target="", candidates=""):
    fp = fp or fingerprint(row, event)
    sample = {"对象编号": event, "证据指纹": fp, "动作": action, "启用": True}
    if target or action in ("关联已有流水", "关联退款", "采信指定版本", "指定重复行的主单"):
        sample["目标编号"] = target
    return {
        "对象编号": event,
        "证据指纹": fp,
        "原因": reason,
        "日期": row.time,
        "平台": row.platform,
        "涉及成员": row.member,
        "方向": row.direction,
        "涉及金额": row.cents,
        "疑似退款额": None,
        "候选及来源": candidates,
        "建议动作": action,
        "JSON 示例": json.dumps(sample, ensure_ascii=False),
    }
