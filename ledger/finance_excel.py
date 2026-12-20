"""Opt-in reports and strict draft-only inventory exchange."""

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from . import finance as f

SHEETS = {
    "assets": ["资产明细", "负债明细", "资产汇总"],
    "loans": ["往来人汇总", "借据", "还款记录"],
    "snapshots": ["盘点快照", "盘点明细"],
}
TEMPLATE = "盘点模板"
HEAD = ["账本编号", "产品编号", "盘点日", "成员", "机构", "账户", "项目", "分类", "上次余额", "本次余额"]


def account(r):
    return r["account"] + (" · " + r["tail"] if r["tail"] else "")


def _date(d):
    return date.fromisoformat(d) if d else None


def _yuan(n):
    return Decimal(n) / 100 if n is not None else f.UNKNOWN


def _sheet(book, title, headers, rows):
    ws = book.create_sheet(title)
    ws.freeze_panes = "A2"
    ws.sheet_view.showGridLines = False
    ws.sheet_format.defaultRowHeight = 22
    ws.sheet_properties.tabColor = "11776E"
    head = headers.split() if isinstance(headers, str) else headers
    for i, key in enumerate(head, 1):
        ws.column_dimensions[get_column_letter(i)].width = (
            38 if key.endswith(("编号", "备注", "原因")) else 20
        )
        c = ws.cell(1, i, key)
        c.font = Font(name="微软雅黑", color="FFFFFF", bold=True)
        c.fill = PatternFill("solid", fgColor="11776E")
    tint = PatternFill("solid", fgColor="EFF7F6")
    for line, values in enumerate(rows, 2):
        f.check(len(values) == len(head), f"{title} 列数异常")
        for i, value in enumerate(values, 1):
            cell = ws.cell(line, i, value)
            if isinstance(value, str):
                cell.data_type = "s"
            elif isinstance(value, Decimal):
                cell.number_format = "#,##0.00"
            elif isinstance(value, date):
                cell.number_format = "yyyy-mm-dd"
            if line % 2:
                cell.fill = tint
    ws.auto_filter.ref = ws.dimensions
    return ws


def _save(path, book):
    with BytesIO() as stream:
        book.save(stream)
        Path(path).write_bytes(stream.getvalue())


def template(path, state, d):
    rows = f.checklist(state, f.day(d))
    f.check(rows, "该日没有可填写的资产或负债")
    book = Workbook()
    book.remove(book.active)
    sheet = _sheet(
        book,
        TEMPLATE,
        HEAD,
        [
            [
                state["book_id"],
                r["id"],
                _date(d),
                r["member"],
                r["bank"],
                account(r),
                r["name"],
                r["category"],
                _yuan(r["amount"]),
                None,
            ]
            for r in rows
        ],
    )
    for cell in sheet["J"][1:]:
        cell.fill = PatternFill("solid", fgColor="FFF1CB")
        cell.number_format = "#,##0.00"
    _save(path, book)


def read(path, state, d):
    products = {r["id"] for r in f.checklist(state, f.day(d))}
    book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        f.check(book.sheetnames == [TEMPLATE], "请使用本账本的盘点模板")
        sheet = book[TEMPLATE]
        sheet.reset_dimensions()
        lines = sheet.iter_rows()
        f.check([c.value for c in next(lines, ())] == HEAD, "第 1 行表头不符，请重新生成盘点模板")
        result = {}
        errors = []
        for n, cells in enumerate(lines, 2):
            if not any(c.value is not None for c in cells):
                continue
            try:
                f.check(not any(c.data_type in ("f", "e") for c in cells), "不能使用公式或错误值")
                f.check(len(cells) <= len(HEAD), "存在多余列")
                values = [c.value for c in cells] + [None] * (len(HEAD) - len(cells))
                book_id, key, when = values[:3]
                f.check(book_id == state["book_id"], "不属于当前账本")
                f.check(key in products, "产品失效或属于只读借贷行")
                f.check(key not in result, "产品编号重复")
                if isinstance(when, datetime):
                    when = when.date()
                f.check(str(when) == d, "盘点日不匹配")
                result[key] = None if values[-1] is None else f.cents(values[-1])
            except ValueError as e:
                errors.append(f"第 {n} 行 · {e}")
        f.check(not errors, "\n".join(errors))
        f.check(result, "没有可导入的盘点行")
        return result
    finally:
        book.close()


def asset_rows(state, options):
    rows = f.inventory(state, f.today())
    if options.get("closed"):
        for p in state.get("finance", {}).get("products", {}).values():
            if p["closed"]:
                rows.append(dict(p, date=p["closed"], amount=0, source="结清"))
    grouped = defaultdict(int)
    for r in f.loans(state):
        if r["balance"]:
            grouped[r["side"], r["member"], r["confirmed"]] += r["balance"]
    for (side, member, d), n in grouped.items():
        rows.append(
            {
                "id": "",
                "bank": "借贷管理",
                "member": member,
                "account": "个人往来",
                "tail": "",
                "name": side + "款",
                "category": side + "款",
                "side": "资产" if side == "应收" else "负债",
                "date": d,
                "amount": n,
                "source": "借贷汇总",
            }
        )
    query = options.get("query", "").casefold()
    member = options.get("member", "")
    side = options.get("side", "")
    return [
        r
        for r in rows
        if (not member or r["member"] == member)
        and (not side or r["side"] == side)
        and query in " ".join([r["bank"], account(r), r["name"], r["category"]]).casefold()
    ]


def loan_rows(state, options):
    return f.loans(state, **{k: options.get(k, "") for k in ("member", "query", "status")})


def selected(state, options):
    ids = options.get("ids")
    if ids is None:
        return f.snapshots(state)
    source = {s["id"]: s for s in state.get("finance", {}).get("snapshots", [])}
    f.check(set(ids) <= source.keys(), "盘点记录已变化，请刷新")
    return sorted((source[k] for k in ids), key=lambda s: (s["date"], s["version"]))


def options(state, kind, **filters):
    rows = {"assets": asset_rows, "loans": loan_rows, "snapshots": selected}[kind](state, filters)
    title = {"assets": "资产与负债", "loans": "借贷管理", "snapshots": "盘点历史"}[kind]
    sheets = SHEETS[kind].copy()
    if kind == "snapshots":
        if len(rows) == 2:
            sheets.append("盘点对比")
        scope = "、".join(s["date"] + f" 第{s['version']}版" for s in rows) or "暂无盘点"
    else:
        scope = " · ".join(
            x
            for x in (
                f.today(),
                filters.get("status") or filters.get("side") or title,
                filters.get("member") or "全家",
                filters.get("query"),
                "含已结清账户" if filters.get("closed") else "",
            )
            if x
        )
    return dict(kind=kind, sheets=sheets, title=title, count=len(rows), scope=scope, **filters)


def _assets(book, state, opts):
    rows = asset_rows(state, opts)
    sums = []
    for side in ("资产", "负债"):
        items = [r for r in rows if r["side"] == side]
        _sheet(
            book,
            side + "明细",
            "成员 机构 账户 产品 类别 确认日 余额 来源 产品编号",
            [
                [
                    r["member"],
                    r["bank"],
                    account(r),
                    r["name"],
                    r["category"],
                    _date(r["date"]),
                    _yuan(r["amount"]),
                    r["source"],
                    r["id"],
                ]
                for r in items
            ],
        )
        sums.append(sum(r["amount"] or 0 for r in items))
    missing = sum(r["amount"] is None for r in rows)
    _sheet(
        book,
        "资产汇总",
        "截至日 已知金融资产 已知负债 已知净额 待确认项",
        [[_date(f.today()), _yuan(sums[0]), _yuan(sums[1]), _yuan(sums[0] - sums[1]), missing]],
    )


def _loans(book, state, opts):
    rows = loan_rows(state, opts)
    grouped = defaultdict(list)
    notes = []
    payments = []
    for r in rows:
        prefix = [r["name"], r["side"], r["member"], r["person"]]
        grouped[tuple(prefix)].append(r)
        notes.append(
            [
                *prefix,
                r["id"],
                "期初" if r["opening"] else "借款",
                _date(r["date"]),
                *(_yuan(r[k]) for k in ("amount", "paid", "interest", "balance")),
                r["status"],
                _date(r["due"]),
                r["terms"],
                r["note"],
            ]
        )
        balance = r["amount"]
        for p in r["payments"]:
            balance -= p["amount"]
            payments.append(
                [
                    *prefix,
                    r["id"],
                    p["id"],
                    _date(p["date"]),
                    _yuan(p["amount"]),
                    _yuan(p["interest"]),
                    _yuan(balance),
                    p["note"],
                ]
            )
    columns = "往来人 方向 家庭成员 往来人编号 "
    _sheet(
        book,
        "往来人汇总",
        columns + "借据数 本金 已还本金 实付利息 剩余本金",
        [
            [
                *key,
                len(items),
                *(_yuan(sum(r[k] for r in items)) for k in ("amount", "paid", "interest", "balance")),
            ]
            for key, items in grouped.items()
        ],
    )
    _sheet(
        book,
        "借据",
        columns + "借据编号 来源 日期 本金 已还本金 实付利息 剩余本金 状态 到期日 约定 备注",
        notes,
    )
    _sheet(book, "还款记录", columns + "借据编号 还款编号 日期 本金 利息 还后本金 备注", payments)


def _snapshots(book, state, opts):
    snaps = selected(state, opts)
    _sheet(
        book,
        "盘点快照",
        "盘点日 版本 金融资产 总负债 净额 应收 应付 已知资产 已知负债 沿用项 修订原因",
        [
            [
                _date(s["date"]),
                s["version"],
                *(
                    _yuan(s[k])
                    for k in (
                        "assets",
                        "debts",
                        "net",
                        "receivable",
                        "payable",
                        "known_assets",
                        "known_debts",
                    )
                ),
                s["carry"],
                s["reason"],
            ]
            for s in snaps
        ],
    )
    details = []
    for s in snaps:
        for r in s["rows"] + s["loans"]:
            details.append(
                [
                    _date(s["date"]),
                    s["version"],
                    r["side"],
                    r["member"],
                    r.get("bank", ""),
                    account(r) if "account" in r else "",
                    r["side"] + "款" if "person" in r else r["name"],
                    r.get("category", r["side"]),
                    _date(r["date"]),
                    _yuan(r["amount"]),
                    r.get("status", r["source"]),
                    r["id"],
                ]
            )
    _sheet(book, "盘点明细", "盘点日 版本 方向 成员 机构 账户 项目 分类 确认日 余额 状态 项目编号", details)
    if len(snaps) == 2:
        a, b = snaps
        delta = None if None in (a["net"], b["net"]) else b["net"] - a["net"]
        changes = [["家庭净额", "", "", _yuan(a["net"]), _yuan(b["net"]), _yuan(delta), "", ""]]
        for r in f.compare(a, b):
            changes.append(
                [
                    r["side"] + "款" if "person" in r else r["name"],
                    r["side"],
                    r["member"],
                    _yuan(r["before"]),
                    _yuan(r["after"]),
                    _yuan(r["delta"]),
                    r["status"],
                    r["id"],
                ]
            )
        _sheet(book, "盘点对比", "项目 类型 成员 前次 后次 差额 状态 项目编号", changes)


def write(path, state, options):
    book = Workbook()
    book.remove(book.active)
    {"assets": _assets, "loans": _loans, "snapshots": _snapshots}[options["kind"]](book, state, options)
    _save(path, book)
