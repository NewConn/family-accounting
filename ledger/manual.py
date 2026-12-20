"""手工表是可编辑的数据源。历史表是只读的初始快照。"""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableStyleInfo

from .model import CATEGORIES, HEAD, Row, category_names, hash_file, money, stamp, uid

MANUAL = "手工账单.xlsx"


class ManualError(ValueError):
    """The dialog can resolve all missing rows in one pass."""

    def __init__(self, msg, missing=None, unbound=None, *, conflicts=None):
        super().__init__(msg)
        self.missing = missing or {}
        self.unbound = unbound or {}
        self.conflicts = conflicts or {}


def _lists(book, members):
    ws = book["选项"] if "选项" in book.sheetnames else book.create_sheet("选项")
    ws.sheet_state = "hidden"
    for i, (name, options) in enumerate(
        [
            ("Sides", list(CATEGORIES)),
            ("Expense", category_names("支出", True)),
            ("Income", category_names("收入", True)),
            ("Members", members),
        ],
        1,
    ):
        col = get_column_letter(i)
        for j in range(1, max(ws.max_row, len(options)) + 1):
            cell = ws.cell(j, i)
            cell.value = options[j - 1] if j <= len(options) else None
            if cell.value is not None:
                cell.data_type = "s"
        book.defined_names[name] = DefinedName(
            name, attr_text=f"'选项'!${col}$1:${col}${max(1, len(options))}"
        )


def create_manual(path: Path, members):
    book = Workbook()
    sh = book.active
    sh.title = "手工账单"
    sh.freeze_panes = "A2"
    sh.append([*HEAD, "内部编号"])
    for column, width in zip("ABCDEFG", [50, 24, 14, 19, 17, 20, 37]):
        sh.column_dimensions[column].width = width
    sh.column_dimensions["G"].hidden = True
    sh.column_dimensions["B"].number_format = "yyyy-mm-dd hh:mm"
    sh.column_dimensions["E"].number_format = "#,##0.00"
    sh.row_dimensions[1].height = 26
    for cell in sh[1]:
        cell.font = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="165958")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    sh.add_table(
        Table(
            displayName="ManualRows",
            ref="A1:G2",
            tableStyleInfo=TableStyleInfo(name="TableStyleLight9", showRowStripes=True),
        )
    )
    _lists(book, members)
    for key, formula in [
        ("C", "Sides"),
        ("D", 'INDIRECT(IF($C2="收入","Income","Expense"))'),
        ("F", "Members"),
    ]:
        dv = DataValidation(type="list", formula1=formula, allow_blank=True)
        dv.showErrorMessage = True
        dv.error = "请从下拉列表选择，若没有该成员请先在程序中添加。"
        sh.add_data_validation(dv)
        dv.add(f"{key}2:{key}1048576")
    book.save(path)


def _cells(sh, line, cells, members=None):
    if any(c.data_type == "f" for c in cells):
        raise ValueError(f"{sh.title} 第 {line} 行含公式，请改为粘贴值")
    a, b, c, d, e, f = [x.value for x in cells[:6]]
    try:
        desc = str(a or "").strip()
        side = str(c or "").strip()
        cat = str(d or "").strip()
        member = str(f or "").strip()
        if not desc or not member:
            raise ValueError("请填写简述和所属成员")
        if side not in CATEGORIES or cat not in category_names(side, True):
            raise ValueError("请检查收支方向和分类")
        if members is not None and member not in members:
            raise ValueError(f"请先添加成员「{member}」")
        amount = money(e)
        if amount == 0:
            raise ValueError("金额必须大于零")
        return [desc, stamp(b), side, cat, amount, member]
    except ValueError as exc:
        raise ValueError(f"{sh.title} 第 {line} 行：{exc}") from exc


def _record(platform, digest, sheet, index, key, v):
    return Row(
        platform, digest, index, v[1], v[3], "", v[0], v[2], v[4], "", "", key, "", sheet=sheet, member=v[5]
    )


def read_history(path: Path):
    digest = hash_file(path)
    book = load_workbook(path, read_only=True, keep_links=False)
    try:
        if "汇总" not in book.sheetnames:
            raise ValueError("请选择标准六列历史账本（含汇总工作表）")
        sh = book["汇总"]
        itr = sh.iter_rows(max_col=6)
        if [c.value for c in next(itr, ())] != HEAD:
            raise ValueError("历史账本表头必须为：" + "、".join(HEAD))
        result = []
        for i, cells in enumerate(itr, 2):
            if any(c.value is not None for c in cells):
                result.append(
                    _record("历史", digest, sh.title, i, "H" + uid(digest, i), _cells(sh, i, cells))
                )
        if not result:
            raise ValueError("历史账为空，请选择有流水的历史账或新建空账本")
        return result
    finally:
        book.close()


@dataclass
class Manual:
    book: Workbook
    rows: list
    snapshot: dict
    changed: bool

    def save(self, path):
        self.book.save(path)
        actual = hash_file(path)
        for r in self.rows:
            r.source = actual


def read_manual(path: Path, previous: dict, members: list, choices: dict | None = None):
    """旧编号可恢复、删除或认领无编号行。重复组仅保留一行，其余须明确新增或清除空编号。"""
    choices = choices or {}
    digest = hash_file(path)
    book = load_workbook(path, keep_links=False)
    if "手工账单" not in book.sheetnames:
        raise ManualError("手工账单缺少模板中的「手工账单」工作表")
    sh = book["手工账单"]
    if [c.value for c in sh[1][:7]] != [*HEAD, "内部编号"]:
        raise ManualError("手工账单表头已变化，请恢复模板和隐藏的编号列")
    listings = {}
    by_id = {}
    unbound = {}
    groups = {}
    conflicts = {}
    blank_lines = []
    dirty = False
    for n, cells in enumerate(sh.iter_rows(min_row=2, max_col=7), 2):
        if cells[6].data_type == "f":
            raise ManualError(f"手工账单第 {n} 行的内部编号含公式，请恢复编号或清空该行 G 列")
        key = "" if cells[6].value is None else str(cells[6].value).strip()
        if key:
            groups.setdefault(key, []).append(n)
        if not any(c.value is not None for c in cells[:6]):
            if key:
                blank_lines.append(n)
            continue
        value = _cells(sh, n, cells, members)
        listings[n] = value
        if not key:
            unbound[n] = value
    for key, lines in groups.items():
        valid = [n for n in lines if n in listings]
        if not valid and key in previous:
            # 整组已清空，交由下面的缺失旧账流程明确恢复、认领或删除。
            continue
        keep = [n for n in valid if choices.get(f"行{n}") != "新增"]
        if len(keep) != int(key in previous) or any(
            n not in listings and choices.get(f"行{n}") != "清除" for n in lines
        ):
            conflicts[key] = (previous.get(key), {n: listings.get(n) for n in lines})
            continue
        if keep:
            by_id[key] = keep[0]
        for n in valid:
            if n not in keep:
                unbound[n] = listings[n]
    if conflicts:
        raise ManualError(
            "编号重复、未知或出现在空行。每组旧账仅保留一个原编号，逐行确认其余副本和空行。",
            conflicts=conflicts,
        )
    missing = {k: v for k, v in previous.items() if k not in by_id}
    if any(k not in choices for k in missing):
        info = "，含带编号的空行" if blank_lines else ""
        raise ManualError(f"有 {len(missing)} 笔旧账缺少编号或被删除{info}，请核对", missing, unbound)
    for n in blank_lines:
        sh.cell(n, 7).value = None
        dirty = True
    for k, v in missing.items():
        op = choices[k]
        if op == "删除":
            continue
        if op == "恢复":
            n = sh.max_row + 1
            listings[n] = v
            sh.append([v[0], datetime.fromisoformat(v[1]), v[2], v[3], v[4] / 100, v[5], k])
            for i in (1, 3, 4, 6, 7):
                sh.cell(n, i).data_type = "s"
        elif isinstance(op, int) and op in unbound:
            n = op
            unbound.pop(n)
            sh.cell(n, 7).value = k
        else:
            raise ManualError("请选择恢复、删除或认领一条未编号的行", missing, unbound)
        by_id[k] = n
        dirty = True
    for n in unbound:
        key = "M" + uuid4().hex
        sh.cell(n, 7).value = key
        by_id[key] = n
        dirty = True
    snapshot = {k: listings[n] for k, n in by_id.items()}
    if (
        previous != snapshot
        and Counter(map(tuple, previous.values())) == Counter(map(tuple, snapshot.values()))
        and not missing
    ):
        raise ManualError("编号对应内容整体错位，请撤销部分列排序，使用表头对整行排序")
    if "选项" not in book.sheetnames or [c.value for c in book["选项"]["D"] if c.value] != members:
        _lists(book, members)
        dirty = True
    if "ManualRows" in sh.tables:
        t = sh.tables["ManualRows"]
        ref = f"A1:G{max(2, max(listings, default=2))}"
        if t.ref != ref:
            t.ref = ref
            if t.autoFilter:
                t.autoFilter.ref = ref
            dirty = True
    rows = [_record("手工", digest, sh.title, n, k, listings[n]) for k, n in by_id.items()]
    return Manual(book, rows, snapshot, dirty)
