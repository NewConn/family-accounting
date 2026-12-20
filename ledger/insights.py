"""Read-only cash flow reports and statement coverage for the active book."""

from collections import defaultdict

from PySide6.QtCore import QDate, QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QHBoxLayout,
    QPlainTextEdit,
    QSizePolicy,
    QSpinBox,
    QStyledItemDelegate,
    QTabBar,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .date_shortcuts import ALL, DateShortcuts, date_span
from .dialogs import label
from .overview import action
from .periods import accounts, assess
from .records import date_edit, yuan
from .surface import frame


def share(amount, total):
    return f"{amount / total:.1%}" if total else "—"


def members(box, names):
    previous = box.currentData()
    with QSignalBlocker(box):
        box.clear()
        box.addItem("全部成员", None)
        for name in sorted(names):
            box.addItem(name, name)
        box.setCurrentIndex(max(0, box.findData(previous)))
    box.setFixedWidth(132)
    box.setToolTip(box.currentText())


def header(page, button, shortcuts):
    layout = QVBoxLayout(page)
    layout.setContentsMargins(23, 16, 23, 16)
    layout.setSpacing(10)
    row = QHBoxLayout()
    row.addWidget(label(page.caption, "title"))
    row.addWidget(shortcuts)
    row.addStretch()
    row.addWidget(button)
    layout.addLayout(row)
    return layout


def grouped(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return groups


def sums(rows):
    income = sum(r[4] for r in rows if r[2] == "收入")
    expense = sum(r[4] for r in rows if r[2] == "支出")
    return income, expense, income - expense


def amounts(values):
    inc, exp, net = values
    return [("+" if inc else "") + yuan(inc), ("−" if exp else "") + yuan(exp), yuan(net)]


BAR_ROLE = Qt.UserRole + 1


class Bars(QStyledItemDelegate):
    def paint(self, painter, option, index):
        if bar := index.data(BAR_ROLE):
            fraction, color = bar
            rect = option.rect.adjusted(5, 7, -5, -7)
            rect.setWidth(round(rect.width() * fraction))
            shade = QColor(color)
            shade.setAlpha(52)
            painter.fillRect(rect, shade)
        super().paint(painter, option, index)


class Stats(QWidget):
    caption = "统计分析"

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.dates = DateShortcuts()
        v = header(self, action("导出 Excel", host.export_dialog), self.dates)
        row = QHBoxLayout()
        self.tabs = QTabBar()
        for caption in ("收支概览", "分类分析", "成员分析", "月度报表", "年度报表"):
            self.tabs.addTab(caption)
        row.addWidget(self.tabs)
        row.addStretch()
        row.addWidget(action("资产趋势  ›", host.show_trend, "link"))
        v.addLayout(row)

        row = QHBoxLayout()
        latest = max(
            (r[1][:10] for r in host.state["entries"].values()),
            default=QDate.currentDate().toString(Qt.ISODate),
        )
        last = QDate.fromString(latest, Qt.ISODate)
        month = QDate(last.year(), last.month(), 1)
        self.start, self.end = [
            date_edit(QDateEdit(d), "yyyy-MM-dd")
            for d in (month.addMonths(-11), month.addMonths(1).addDays(-1))
        ]
        for edit in self.start, self.end:
            edit.setFixedWidth(148)
        self.member = QComboBox()
        for w in [label("交易日期", "hint"), self.start, label("至", "hint"), self.end, self.member]:
            row.addWidget(w)
        row.addStretch()
        row.addWidget(action("清空筛选", self.reset, "link"))
        v.addLayout(row)

        cards = QHBoxLayout()
        self.cards = []
        for side, color in zip(("收入", "支出", "结余"), ("#096d60", "#9a5814", "#183c43")):
            card, col = frame("panel", True, 12, 2)
            caption = label(side + "   ›", "hint")
            value = action("", lambda side=side: self.open_side(side), "link")
            value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            value.setStyleSheet(
                f"QPushButton#link{{font-size:21px;font-weight:600;color:{color};text-align:right;padding:2px;}}"
            )
            self.cards.append((caption, value))
            col.addWidget(caption)
            col.addWidget(value)
            cards.addWidget(card, 1)
        v.addLayout(cards)
        row = QHBoxLayout()
        self.summary = label("", "hint")
        row.addWidget(self.summary, 1)
        self.grain = QComboBox()
        self.grain.addItems(["按月", "按日"])
        row.addWidget(self.grain)
        v.addLayout(row)
        self.tree = t = QTreeWidget()
        t.setStyleSheet("""
          QTreeWidget {background:white;border:1px solid #dce6e7;border-radius:7px;selection-background-color:#dbf0ef;selection-color:#103938;}
          QTreeWidget::item {height:38px;padding-right:9px;border-bottom:1px solid #edf2f1;}
          QTreeWidget::item:hover {background:#edf8f6;}
        """)
        t.setColumnCount(6)
        t.setUniformRowHeights(True)
        t.setIndentation(17)
        t.header().setStretchLastSection(False)
        t.header().setSectionResizeMode(0, t.header().ResizeMode.Stretch)
        for i, width in enumerate([138, 138, 138, 90, 75], 1):
            t.setColumnWidth(i, width)
        t.setCursor(Qt.PointingHandCursor)
        t.setItemDelegate(Bars(t))
        t.itemClicked.connect(self.open_item)
        v.addWidget(t, 1)
        self.dates.chosen.connect(self.preset)
        for w in self.start, self.end:
            w.dateChanged.connect(self.custom)
        self.member.currentIndexChanged.connect(self.render)
        self.grain.currentIndexChanged.connect(self.render)
        self.tabs.currentChanged.connect(self.render)

    def custom(self):
        self.dates.sync(self.start, self.end)
        self.render()

    def reset(self):
        with QSignalBlocker(self.member):
            self.member.setCurrentIndex(0)
        self.preset(ALL)

    def preset(self, name):
        bounds = None
        if name == ALL:
            dates = [r[1][:10] for r in self.host.state["entries"].values()]
            today = QDate.currentDate()
            bounds = (
                (QDate.fromString(min(dates), Qt.ISODate), QDate.fromString(max(dates), Qt.ISODate))
                if dates
                else (today, today)
            )
        self.dates.apply(name, self.start, self.end, bounds)
        self.render()

    def reload(self):
        rows = self.host.state["entries"].values()
        names = {r[5] for r in rows} | {m["姓名"] for m in self.host.state["config"]["成员"]}
        if name := self.member.currentData():
            names.add(name)
        members(self.member, names)
        if self.dates.current == ALL:
            self.preset(ALL)
        else:
            self.custom()

    def visible_keys(self):
        return list(self.entries)

    def open_side(self, side):
        self.host.drill(dict(self.filters, side=side) if side != "结余" else self.filters, self)

    def open_item(self, item, column):
        filters = item.data(0, Qt.UserRole).copy()
        if not item.text(column):
            return
        if column in (1, 2):
            filters["side"] = ("收入", "支出")[column - 1]
        self.host.drill(filters, self)

    def render(self):
        lo, hi = [w.date().toString(Qt.ISODate) for w in (self.start, self.end)]
        self.filters = {"start": lo, "end": hi}
        member = self.member.currentData()
        self.member.setToolTip(self.member.currentText())
        if member:
            self.filters["member"] = member
        self.entries = {
            k: r
            for k, r in self.host.state["entries"].items()
            if lo <= r[1][:10] <= hi and (not member or member == r[5])
        }
        rows = list(self.entries.values())
        totals = sums(rows)
        for (caption, button), amount, side in zip(self.cards, amounts(totals), ("收入", "支出", "结余")):
            count = len(rows) if side == "结余" else sum(r[2] == side for r in rows)
            caption.setText(f"{side}   ·   {count:,} 笔   ›")
            button.setText(amount)
            button.setToolTip(side + "   " + amount + " 元")
        mode = self.tabs.currentIndex()
        self.grain.setVisible(mode == 0)
        hint = [
            "点击日期或金额查看流水",
            "占比按当前范围内同方向总额计算",
            "点击成员或金额查看流水",
            "展开月份查看分类与成员，点击金额查看流水",
            "展开年份查看月份、分类与成员",
        ][mode]
        if not rows:
            hint = "结束日期不能早于起始日期。" if hi < lo else "暂无流水，可清空筛选或调整日期。"
        self.summary.setText(f"已入账 {len(rows):,} 笔    ·    {hint}")
        t = self.tree
        scroll = t.verticalScrollBar().value()
        current = t.currentItem()
        selected = self.selection_id(current) if current else None
        opened = {key for key, item in getattr(self, "periods", {}).items() if item.isExpanded()}
        self.periods = {}
        self.selected = selected
        t.clear()
        t.setRootIsDecorated(mode >= 3)
        t.setHeaderLabels(
            [
                ["交易日期", "分类", "成员", "月份", "年份"][mode],
                "收入（元）",
                "支出（元）",
                "结余（元）",
                "分类占比",
                "笔数",
            ]
        )
        t.setColumnHidden(4, mode in (0, 2))
        for i in range(1, 6):
            t.headerItem().setTextAlignment(i, Qt.AlignRight | Qt.AlignVCenter)
        self.colors = {
            (c["side"], c["name"]): c["color"]
            for c in self.host.state.get("registry", {}).get("categories", {}).values()
        }
        if mode in (1, 2):
            self.distribution(t, rows, self.filters, mode)
        else:
            length = 4 if mode == 4 else 10 if mode == 0 and self.grain.currentIndex() else 7
            self.time_rows(t, rows, length, mode >= 3)
        for key in opened & self.periods.keys():
            self.periods[key].setExpanded(True)
        t.doItemsLayout()
        t.verticalScrollBar().setValue(scroll)

    @staticmethod
    def selection_id(item):
        return (item.parent().text(0) if item.parent() else None, item.text(0), item.data(0, Qt.UserRole))

    def line(self, parent, name, rows, filters, base):
        values = sums(rows)
        nums = amounts(values)
        ratio = ""
        cat = filters.get("category")
        if cat:
            i = 0 if filters["side"] == "收入" else 1
            nums[1 - i] = nums[2] = ""
            ratio = share(values[i], base[i])
        item = QTreeWidgetItem(parent, [name, *nums, ratio, str(len(rows))])
        item.setData(0, Qt.UserRole, filters)
        for col in range(1, 6):
            item.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
        for i, shade in enumerate(("#11917d", "#e4a343")):
            if values[i] and base[i]:
                shade = self.colors.get((filters.get("side"), cat), shade)
                item.setData(i + 1, BAR_ROLE, (values[i] / base[i], shade))
        item.setToolTip(0, f"{name}   ·   {filters['start']} 至 {filters['end']}")
        if self.selected and self.selected == self.selection_id(item):
            self.tree.setCurrentItem(item)
        return item

    def distribution(self, parent, rows, filters, mode):
        base = sums(rows)
        if mode != 2:
            cats = grouped(rows, lambda r: (r[2], r[3]))
            for (side, cat), subset in sorted(
                cats.items(), key=lambda p: (p[0][0], -sum(r[4] for r in p[1]))
            ):
                self.line(
                    parent, side + "  ·  " + cat, subset, dict(filters, side=side, category=cat), base
                )
        if mode != 1:
            for name, subset in sorted(grouped(rows, lambda r: r[5]).items()):
                self.line(
                    parent,
                    ("成员  ·  " if mode != 2 else "") + name,
                    subset,
                    dict(filters, member=name),
                    base,
                )

    def time_rows(self, parent, rows, length, report):
        groups = grouped(rows, lambda r: r[1][:length])
        peak = max((max(sums(group)[:2]) for group in groups.values()), default=1)
        for key, subset in sorted(groups.items(), reverse=True):
            start = key + {4: "-01-01", 7: "-01", 10: ""}[length]
            date = QDate.fromString(start, Qt.ISODate)
            end = (
                QDate(date.year(), 12, 31)
                if length == 4
                else date.addDays(date.daysInMonth() - 1)
                if length == 7
                else date
            )
            f = dict(
                self.filters,
                start=max(start, self.filters["start"]),
                end=min(end.toString(Qt.ISODate), self.filters["end"]),
            )
            item = self.line(parent, key, subset, f, (peak, peak))
            self.periods[key] = item
            if length == 4:
                self.time_rows(item, subset, 7, True)
            if report:
                self.distribution(item, subset, f, 3)


class Coverage(QWidget):
    caption = "账单完整性"

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.import_button = action("导入账单", self.open_import, "primary")
        self.years = DateShortcuts(("本年", "上年"))
        v = header(self, self.import_button, self.years)
        row = QHBoxLayout()
        now = QDate.currentDate()
        self.year = QSpinBox()
        self.year.setRange(1900, now.year())
        self.year.setValue(now.year())
        self.years.chosen.connect(self.select_year)
        self.year.setSuffix(" 年")
        self.year.setStyleSheet(
            "QSpinBox {background:white; border:1px solid #c8d8da; padding:7px; border-radius:5px;}"
        )
        self.member = QComboBox()
        self.only_gaps = QCheckBox("仅看缺口")
        self.custom = QCheckBox("检查起点")
        self.start = date_edit(QDateEdit(QDate(now.year(), 1, 1)), "yyyy-MM-dd")
        self.start.setMaximumDate(now)
        self.start.setEnabled(False)
        for w in self.year, self.member, self.only_gaps, self.custom, self.start:
            row.addWidget(w)
        row.addStretch()
        v.addLayout(row)
        self.hint = label("", "hint")
        self.hint.setWordWrap(True)
        v.addWidget(self.hint)
        self.table = t = QTableWidget(0, 12)
        t.setHorizontalHeaderLabels([f"{i} 月" for i in range(1, 13)])
        t.horizontalHeader().setDefaultSectionSize(97)
        t.verticalHeader().setDefaultSectionSize(46)
        t.verticalHeader().setMaximumWidth(215)
        t.setEditTriggers(t.EditTrigger.NoEditTriggers)
        t.setSelectionMode(t.SelectionMode.SingleSelection)
        t.setCursor(Qt.PointingHandCursor)
        t.currentCellChanged.connect(self.describe)
        v.addWidget(t, 1)
        self.title = label("", "section")
        v.addWidget(self.title)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFixedHeight(104)
        v.addWidget(self.detail)
        v.addWidget(label("仅核验已导入的完整账单。筛选账单、历史流水和导入预览无法证明整段覆盖。", "hint"))
        self.custom.toggled.connect(self.start.setEnabled)
        for signal in (
            self.year.valueChanged,
            self.member.currentIndexChanged,
            self.only_gaps.toggled,
            self.custom.toggled,
            self.start.dateChanged,
        ):
            signal.connect(self.reload)

    def select_year(self, name):
        self.year.setValue(date_span(name)[0].year())
        self.years.mark(name)

    def reload(self):
        self.years.mark(
            next((k for k in self.years.buttons if date_span(k)[0].year() == self.year.value()), None)
        )
        groups = accounts(self.host.state)
        members(self.member, {k[0] for k in groups})
        start = self.start.date().toPython() if self.custom.isChecked() else None
        year = self.year.value()
        t = self.table
        old = t.currentItem()
        previous = (old.data(Qt.UserRole), old.column()) if old else None
        self.data = {}
        for key, bills in sorted(groups.items()):
            if self.member.currentData() and key[0] != self.member.currentData():
                continue
            cells = [assess(bills, year, m, start) for m in range(1, 13)]
            if not self.only_gaps.isChecked() or any(c["missing"] for c in cells):
                self.data[key] = cells
        gaps = 0
        first = selected = None
        with QSignalBlocker(t):
            t.setRowCount(0)
            t.setRowCount(len(self.data))
            for i, (key, cells) in enumerate(self.data.items()):
                member, platform, account = key
                heading = QTableWidgetItem(f"{member} · {platform}  {account[-6:]}")
                heading.setToolTip(f"{member} · {platform} · {account}")
                t.setVerticalHeaderItem(i, heading)
                for j, c in enumerate(cells):
                    item = QTableWidgetItem(c["label"])
                    item.setTextAlignment(Qt.AlignCenter)
                    item.setData(Qt.UserRole, key)
                    item.setToolTip(c["detail"])
                    if c["missing"]:
                        gaps += 1
                        first = first or (i, j)
                        bg, fg = "#fff0d8", "#884908"
                    elif c["complete"]:
                        bg, fg = "#dcf3ec", "#09665b"
                    else:
                        bg, fg = "#f4f7f8", "#587276"
                    item.setBackground(QColor(bg))
                    item.setForeground(QColor(fg))
                    t.setItem(i, j, item)
                    if previous == (key, j):
                        selected = i, j
        self.hint.setText(
            f"{len(self.data)} 个账户   ·   {gaps} 处月度缺口    默认从首份完整账单起检查至上月末。未验证的账户可手选检查起点。"
        )
        if self.data:
            t.setCurrentCell(*(selected or first or (0, 0)))
        else:
            self.title.setText("当前条件下没有缺口" if groups else "尚无平台账户")
            self.detail.setPlainText(
                "取消「仅看缺口」可查看未验证和进行中的月份。"
                if groups
                else "请导入微信或支付宝完整账单，或在记账设置中添加账户。"
            )

    def open_import(self):
        if route := getattr(self.host, "import_from_coverage", None):
            row = self.table.currentRow()
            hint = self.title.text()
            if row >= 0:
                hint = self.table.verticalHeaderItem(row).text() + "   ·   " + hint
            route(self, hint)
        else:
            self.host.show_import()

    def describe(self, i, j):
        if i < 0 or j < 0:
            return
        key = self.table.item(i, j).data(Qt.UserRole)
        cell = self.data[key][j]
        self.title.setText(f"{self.year.value()} 年 {j + 1} 月   ·   {cell['label']}")
        self.detail.setPlainText(
            self.table.verticalHeaderItem(i).text()
            + "    "
            + cell["detail"]
            + (" 重复订单会核对去重。" if cell["missing"] else "")
        )
