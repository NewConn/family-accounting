"""生成暂存的 Excel 快照，重读验证后才交给事务提交。"""

import re
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, NamedStyle, PatternFill
from openpyxl.utils import get_column_letter

from .model import CATEGORIES, HEAD, stamp

DATE = "yyyy-mm-dd hh:mm"
MONEY = "#,##0.00"
MONTH = ["月份", "范围", "所属成员", "收入", "支出", "结余", "收入笔数", "支出笔数"]
CATEGORY = ["月份", "范围", "所属成员", "收支", "分类", "笔数", "金额"]
ISSUE = [
    "对象编号",
    "证据指纹",
    "原因",
    "日期",
    "平台",
    "涉及成员",
    "方向",
    "涉及金额",
    "疑似退款额",
    "候选及来源",
    "建议动作",
] + ["JSON 示例"]
AUDIT = [
    "文件名",
    "表名",
    "行号",
    "文件摘要",
    "平台",
    "账户编号",
    "原始时间",
    "类型",
    "对方",
    "说明",
    "原方向",
    "原金额",
    "状态",
    "订单标识",
    "版本编号",
    "角色",
    "事件编号",
    "证据指纹",
    "处理结果",
    "原因",
    "主记录",
    "累计退款",
    "入账净额",
    "规则编号",
    "汇总行号",
    "所属成员",
    "支付方式",
    "商户单号",
    "备注",
    "对象编号",
    "有效方向",
    "有效时间",
]
SOURCE = [
    "文件名",
    "文件摘要",
    "平台",
    "成员",
    "账户编号",
    "起始时间",
    "终止时间",
    "导出时间",
    "声明笔数",
    "实读笔数",
    "范围",
    "批次",
    "警告",
]
WIDTHS = [48, 25, 14, 19, 18, 19]
AMOUNTS = {
    "收入",
    "支出",
    "结余",
    "金额",
    "涉及金额",
    "疑似退款额",
    "原金额",
    "累计退款",
    "入账净额",
    "更正前金额",
    "更正后金额",
    "新增收入",
    "新增支出",
    "收入变动",
    "支出变动",
}
DATES = {"日期", "更正前日期", "更正后日期"}


def _identifier(key):
    return key.endswith("编号") or key in ("订单标识", "商户单号", "主记录", "证据指纹")


def _date(value, title):
    try:
        return datetime.fromisoformat(stamp(value))
    except ValueError:
        if title != "待核对":
            raise
        return value


def _style(book, name, color, background, bold=False):
    for kind, fmt in (("text", "General"), ("date", DATE), ("amount", MONEY)):
        book.add_named_style(
            NamedStyle(
                name=name + kind,
                font=Font(name="微软雅黑", size=11 if bold else 10, color=color, bold=bold),
                fill=PatternFill("solid", fgColor=background),
                alignment=Alignment(
                    vertical="center",
                    horizontal="center" if name == "head" else None,
                    indent=0 if name == "head" else 1,
                ),
                number_format=fmt,
            )
        )


def _block(ws, start, headers, widths, rows):
    for i, (header, width) in enumerate(zip(headers, widths, strict=True), start):
        ws.column_dimensions[get_column_letter(i)].width = width
        ws.cell(1, i, header).style = "headtext"
    for n, row in enumerate(rows, 2):
        style = "even" if n % 2 == 0 else "odd"
        if headers in (MONTH, CATEGORY) and row[1] == "全家":
            style = "family"
        for i, (key, value) in enumerate(zip(headers, row, strict=True), start):
            kind = "text"
            if value is not None and key in AMOUNTS:
                if type(value) is not int:
                    raise ValueError(f"{ws.title} 第 {n} 行的{key}应使用整数分")
                value = value / 100
                kind = "amount"
            elif key in DATES and value:
                value = _date(value, ws.title)
                if isinstance(value, datetime):
                    kind = "date"
            elif value is not None and _identifier(key):
                value = str(value)
            cell = ws.cell(n, i, value)
            if isinstance(value, str):
                cell.data_type = "s"
            cell.style = style + kind


def _verify(ws, blocks):
    """按原始分值及编号重新核对每个区域，辅助清单与左侧数据行数各自独立。"""
    if (
        ws.max_row != 1 + max(len(rows) for _, _, rows in blocks)
        or ws.max_column != sum(len(h) + 1 for h, _, _ in blocks) - 1
    ):
        raise ValueError(f"{ws.title} 行列数校验失败")
    for n, cells in enumerate(ws.iter_rows(), 1):
        start = 0
        for headers, _, rows in blocks:
            if n <= len(rows) + 1:
                expected = headers if n == 1 else rows[n - 2]
                for i, (key, value) in enumerate(zip(headers, expected, strict=True), start):
                    cell = cells[i]
                    actual = cell.value
                    if n > 1 and value is not None and key in AMOUNTS:
                        if cell.data_type != "n" or cell.number_format != MONEY or actual is None:
                            raise ValueError(f"{ws.title} 第 {n} 行的{key}格式异常")
                        actual = Decimal(str(actual)) * 100
                    elif n > 1 and key in DATES and value:
                        value = _date(value, ws.title)
                        if isinstance(value, datetime) and cell.number_format != DATE:
                            raise ValueError(f"{ws.title} 第 {n} 行的日期格式异常")
                    elif n > 1 and value is not None and _identifier(key):
                        value = str(value)
                    if cell.data_type == "f" or actual != (None if value == "" else value):
                        raise ValueError(f"{ws.title} 第 {n} 行的{key}校验失败")
            start += len(headers) + 1


def _write(path, sheets):
    book = Workbook()
    book.remove(book.active)
    _style(book, "head", "FFFFFF", "165958", True)
    _style(book, "even", "203D44", "FFFFFF")
    _style(book, "odd", "203D44", "F3F8F8")
    _style(book, "family", "104E4E", "D8EFEB", True)
    for name, blocks in sheets.items():
        ws = book.create_sheet(name)
        ws.freeze_panes = "A2"
        ws.sheet_view.showGridLines = False
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.sheet_properties.tabColor = "D19A4F" if name == "待核对" else "28827F"
        ws.sheet_format.defaultRowHeight = 23
        ws.row_dimensions[1].height = 30
        ws.print_title_rows = "1:1"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToHeight = 0
        ws.page_setup.fitToWidth = 1
        first, _, rows = blocks[0]
        ws.auto_filter.ref = f"A1:{get_column_letter(len(first))}{len(rows) + 1}"
        start = 1
        for headers, widths, data in blocks:
            _block(ws, start, headers, widths, data)
            start += len(headers) + 1
    book.save(path)
    saved = load_workbook(path, read_only=True, keep_links=False)
    try:
        if saved.sheetnames != list(sheets):
            raise ValueError("工作表清单异常")
        for name, blocks in sheets.items():
            _verify(saved[name], blocks)
    finally:
        saved.close()


def _ordered(entries, old=None):
    def sort_key(k):
        event = entries[k] or (old or {}).get(k)
        if not event or len(event) != 6 or not event[1]:
            raise ValueError(f"事件 {k} 缺少有效流水或日期")
        return event[1], k

    return sorted(entries, key=sort_key)


def _summary(entries):
    rows = []
    for k in _ordered(entries):
        desc, _time, side, cat, amount, member = entries[k]
        if (
            side not in CATEGORIES
            or cat not in CATEGORIES[side]
            or type(amount) is not int
            or amount <= 0
            or not desc.strip()
            or not member.strip()
        ):
            raise ValueError(f"汇总事件 {k} 的收支、金额、分类、简述或成员异常")
        rows.append(entries[k])
    return HEAD, WIDTHS, rows


def write_list(path, entries):
    _write(path, {"汇总": [_summary(entries)]})


def write_changes(path, changes, old, refs):
    headers = ["操作", "原因", "原归档版本", "行号", "事件编号"] + [
        prefix + h for prefix in ("更正前", "更正后") for h in HEAD
    ]
    rows = []
    for k in _ordered(changes, old):
        before, after = old.get(k), changes[k]
        if after is None:
            op, reason = "移除", "本次重算已不再入账，请移除原记录"
        elif not before:
            op, reason = "核对后恢复", "原记录已移除，请先核对是否需要恢复"
        else:
            op = "修改"
            reason = "、".join(h for h, a, b in zip(HEAD, before, after) if a != b) + "有变更"
            if before[2] != after[2]:
                reason += f"，请切换到「谁的{after[2]}」并清空「谁的{before[2]}」"
        ref = refs.get(k, "")
        match = re.search(r"\s*第(\d+)行$", ref)
        version, line = (ref[: match.start()], int(match[1])) if match else (ref, None)
        rows.append([op, reason, version, line, k, *(before or [None] * 6), *(after or [None] * 6)])
    _write(path, {"旧账更正": [(headers, [19, 65, 30, 12, 38, *WIDTHS, *WIDTHS], rows)]})


def _stats(rows):
    monthly = defaultdict(Counter)
    members_in_book = {r[5] for r in rows}
    for month in {r[1][:7] for r in rows}:
        for member in members_in_book:
            monthly[month, "个人", member] = Counter()
    categories = defaultdict(Counter)
    for _, time, side, cat, amount, member in rows:
        for group, who in (("全家", None), ("个人", member)):
            key = time[:7], group, who
            monthly[key][side] += amount
            monthly[key][side + "笔数"] += 1
            categories[*key, side, cat]["金额"] += amount
            categories[*key, side, cat]["笔数"] += 1
    months = []
    breakdown = []
    totals = defaultdict(Counter)
    members = defaultdict(Counter)
    for key, counts in sorted(categories.items(), key=lambda x: (x[0][0], x[0][1] != "全家", *x[0][2:])):
        month, group, who, side, cat = key
        totals[month, group, who][side] += counts["金额"]
        totals[month, group, who][side + "笔数"] += counts["笔数"]
        if group == "个人":
            members[month][side] += counts["金额"]
            members[month][side + "笔数"] += counts["笔数"]
        breakdown.append([*key, counts["笔数"], counts["金额"]])
    for key, c in sorted(monthly.items(), key=lambda x: (x[0][0], x[0][1] != "全家", x[0][2])):
        if c != totals[key] or key[1] == "全家" and c != members[key[0]]:
            raise ValueError(f"{key[0]} 收支与分类统计不一致")
        months.append([*key, c["收入"], c["支出"], c["收入"] - c["支出"], c["收入笔数"], c["支出笔数"]])
    return months, breakdown


def _audit(result, sources):
    names = {s["文件摘要"]: s.get("文件名") for s in sources}
    indices = {k: i for i, k in enumerate(_ordered(result.entries), 2)}
    seen = set()
    primary = set()
    counts = Counter()
    rows = []
    for d in result.details:
        digest = d.get("文件摘要")
        source = digest, d.get("表名"), d.get("行号")
        if source in seen or not d.get("处理结果"):
            raise ValueError(f"来源行重复或缺少处理结果（第 {source[2]} 行）")
        seen.add(source)
        counts[digest] += 1
        k = d["事件编号"]
        net = d.get("入账净额")
        main = d["处理结果"] == "入账主行"
        if main != (net is not None):
            raise ValueError(f"事件 {k} 的主行与入账净额不一致")
        if main:
            direction = d.get("有效方向") or d.get("原方向")
            if (
                k in primary
                or k not in indices
                or result.entries[k][4] != net
                or k not in result.held
                and direction
                and direction != result.entries[k][2]
            ):
                raise ValueError(f"事件 {k} 的主行重复或与汇总不符")
            primary.add(k)
        data = {**d, "文件名": names.get(digest, d.get("文件名")), "汇总行号": indices.get(k)}
        rows.append([data.get(h) for h in AUDIT])
    if primary != indices.keys():
        raise ValueError("汇总存在缺少主行的事件")
    if sources and (
        len(names) != len(sources)
        or counts.keys() - names.keys()
        or any(s.get("实读笔数") is not None and counts[s["文件摘要"]] != s["实读笔数"] for s in sources)
    ):
        raise ValueError("来源清单与处理明细的笔数不一致")
    return rows


def _issues(issues):
    def kind(d):
        if (
            d.get("建议动作") in ("单笔改分类", "停用决定")
            or "不另扣款" in d.get("原因", "")
            or "现值已计入" in d.get("原因", "")
        ):
            return "佐证或设置"
        if d.get("涉及金额") is None:
            return "退款待核" if d.get("疑似退款额") is not None else "不可定量"
        return d.get("方向") if d.get("方向") in CATEGORIES else "方向不明"

    groups = ["支出", "收入", "退款待核", "方向不明", "不可定量", "佐证或设置"]
    ordered = sorted(issues, key=lambda d: groups.index(kind(d)))
    overview = []
    for group in groups:
        items = {d.get("对象编号"): d for d in ordered if kind(d) == group}
        if items:
            field = "疑似退款额" if group == "退款待核" else "涉及金额"
            total = None if group in ("不可定量", "佐证或设置") else sum(d[field] for d in items.values())
            overview.append([group, len(items), total])
    return [[d.get(h) for h in ISSUE] for d in ordered], overview


def write_report(path, result, coverage, sources=None, sheet_names=None):
    sources = sources or []
    summary = _summary(result.entries)
    months, breakdown = _stats(summary[2])
    issues, overview = _issues(result.issues)
    audit = _audit(result, sources)
    sheets = {
        "汇总": [summary],
        "月度收支": [(MONTH, [17, 14, 20, 19, 19, 19, 16, 16], months)],
        "分类统计": [(CATEGORY, [17, 14, 20, 14, 19, 12, 19], breakdown)],
        "待核对": [
            (ISSUE, [36, 33, 52, 24, 14, 20, 14, 17, 18, 70, 26, 85], issues),
            (["核对分组", "组数", "涉及金额"], [20, 12, 19], overview),
        ],
        "处理明细": [
            (
                AUDIT,
                [
                    36,
                    17,
                    12,
                    70,
                    14,
                    32,
                    24,
                    24,
                    30,
                    50,
                    15,
                    18,
                    25,
                    40,
                    33,
                    18,
                    37,
                    33,
                    24,
                    52,
                    37,
                    18,
                    18,
                    30,
                    15,
                    19,
                    25,
                    38,
                    43,
                    37,
                    15,
                    24,
                ],
                audit,
            ),
            (
                ["来源清单 · " + h for h in SOURCE],
                [36, 70, 22, 22, 36, 26, 26, 26, 24, 24, 30, 25, 55],
                [[s.get(h) for h in SOURCE] for s in sources],
            ),
            (["账户覆盖与警告"], [110], [[msg] for msg in coverage]),
        ],
    }
    if sheet_names is not None:
        sheets = {k: v for k, v in sheets.items() if k in sheet_names}
        if "待核对" in sheets:
            headers, widths, rows = sheets["待核对"][0]
            sheets["待核对"][0] = (headers[:-1], widths[:-1], [r[:-1] for r in rows])
    _write(path, sheets)
