"""Asset and loan workspaces. Keep filtering and workbook selection identical."""

from collections import defaultdict
from datetime import date

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QLineEdit,
    QScrollArea,
    QTabBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import database as db
from . import finance as f
from . import finance_excel as excel
from . import finance_forms as forms
from . import management
from .dialogs import label
from .finance_forms import action, bar, combo
from .finance_inventory import Inventory

ROLE = Qt.ItemDataRole.UserRole


class Trend(QWidget):
    def __init__(self, series, select=None):
        super().__init__()
        self.series = [(d, n, k) for d, n, k in series if n is not None]
        self.select = select
        self.setMinimumHeight(136)
        self.setMaximumHeight(185)
        self.points = []
        if select:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("white"))
        painter.setPen(QColor("#355c59"))
        if len(self.series) < 2:
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "再记录两个有效时点即可比较" if not self.series else "再记录一次即可比较变化",
            )
            painter.end()
            return
        days = [date.fromisoformat(d).toordinal() for d, n, k in self.series]
        vals = [r[1] for r in self.series]
        lo, hi = min(vals), max(vals)
        w, h = max(45, self.width() - 92), self.height() - 68
        self.points = []
        for i, (_, n, k) in enumerate(self.series):
            x = (days[i] - days[0]) / (days[-1] - days[0]) if days[-1] > days[0] else i / (len(days) - 1)
            y = (hi - n) / (hi - lo) if hi != lo else 0.5
            self.points.append(QPointF(46 + x * w, 28 + y * h))
        painter.setPen(QPen(QColor("#128478"), 2))
        painter.drawPolyline(self.points)
        painter.setBrush(QColor("#128478"))
        for point in self.points:
            painter.drawEllipse(point, 4, 4)
        painter.setPen(QColor("#355c59"))
        painter.drawText(8, 18, f.money(vals[0]))
        painter.drawText(
            self.width() - max(90, painter.fontMetrics().horizontalAdvance(f.money(vals[-1])) + 8),
            18,
            f.money(vals[-1]),
        )
        painter.drawText(8, self.height() - 8, self.series[0][0])
        painter.drawText(self.width() - 94, self.height() - 8, self.series[-1][0])
        painter.end()

    def mousePressEvent(self, e):
        if self.select and self.points:
            i = min(
                range(len(self.points)), key=lambda n: (self.points[n] - e.position()).manhattanLength()
            )
            self.select(self.series[i][-1])


class Row(QTreeWidgetItem):
    def __init__(self, parent, values, key="", group=False):
        super().__init__(parent)
        self.key = key
        self.values = values
        for j, value in enumerate(values):
            text = f.money(value) if type(value) is int else str(value)
            self.setText(j, text)
            self.setToolTip(j, text)
            if type(value) is int:
                self.setTextAlignment(j, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if group:
                self.setBackground(j, QColor("#e8f4f1"))
                font = self.font(j)
                font.setBold(True)
                self.setFont(j, font)

    def __lt__(self, other):
        col = self.treeWidget().sortColumn()
        a, b = self.values[col], other.values[col]
        return a < b if type(a) is type(b) else str(a) < str(b)


def tree():
    w = QTreeWidget()
    w.setMinimumWidth(100)
    w.setUniformRowHeights(True)
    w.setAlternatingRowColors(True)
    w.setIndentation(17)
    w.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    w.header().setStretchLastSection(False)
    w.setStyleSheet("""
    QTreeWidget {border:1px solid #dce5e7;background:white;alternate-background-color:#f8fbfb;
    border-radius:7px;selection-background-color:#cfe8e4;selection-color:#123938;}
    QTreeWidget::item {padding:7px 3px;} """)
    return w


def headings(t, headers, widths):
    t.setColumnCount(len(widths))
    t.setHeaderLabels(headers.split())
    for i, w in enumerate(widths):
        t.setColumnWidth(i, w)


def text_block(layout, text, style=""):
    w = label(text, style)
    w.setWordWrap(True)
    w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(w)
    return w


def money_sum(rows, key="amount"):
    return sum(r[key] for r in rows if r[key] is not None)


def person_line(r):
    return f"{r['name']} · {r['member']}"


class Page(QWidget):
    def __init__(self, host, title, tabs, actions):
        super().__init__()
        self.host = host
        self.title = title
        self.book = None
        self.view = ""
        self.prefs = {}
        self.widths = {}
        self.selected_key = ""
        self.collapsed = set()
        self.ready = False
        self.layout_box = v = QVBoxLayout(self)
        v.setContentsMargins(18, 14, 18, 12)
        v.setSpacing(10)
        bar(v, label(title, "title"), None, *actions, action("导出 Excel", host.export_dialog))
        self.summary = text_block(v, "", "section")
        self.note = text_block(v, "", "hint")
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setStyleSheet("""
        QTabBar::tab {padding:9px 16px;border-bottom:2px solid #dde7e7;color:#456565;}
        QTabBar::tab:selected {border-color:#087367;color:#087367;font-weight:600;}""")
        for name in tabs:
            self.tabs.addTab(name)
        self.tools = bar(v, self.tabs, None)
        self.member = combo([])
        self.member.setMinimumWidth(108)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.filters = bar(v, self.member, self.search)
        self.graph = QWidget()
        self.graph_layout = QVBoxLayout(self.graph)
        self.graph_layout.setContentsMargins(0, 0, 0, 0)
        self.graph.hide()
        v.addWidget(self.graph)
        content = QHBoxLayout()
        v.addLayout(content, 1)
        self.tree = t = tree()
        content.addWidget(t, 1)
        self.detail = QScrollArea()
        self.detail.setWidgetResizable(True)
        self.detail.setFixedWidth(310)
        self.detail.hide()
        content.addWidget(self.detail)
        self.foot = text_block(v, "", "hint")
        self.tabs.currentChanged.connect(self.refresh)
        self.member.currentIndexChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        t.currentItemChanged.connect(self.details)
        t.itemClicked.connect(lambda item, j: self.details(item))
        t.itemCollapsed.connect(lambda item: self.fold(item, True))
        t.itemExpanded.connect(lambda item: self.fold(item, False))
        t.header().sectionResized.connect(self.resized)
        t.setSortingEnabled(True)
        t.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        QShortcut(
            "Esc", self, activated=self.dismiss, context=Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.remember)

    def dismiss(self):
        self.detail.hide()
        self.selected_key = ""

    def resized(self, col, old, new):
        if self.ready:
            self.widths[self.view] = [self.tree.columnWidth(i) for i in range(self.tree.columnCount())]
            self.timer.start(300)

    def fold(self, item, collapsed):
        if self.ready:
            (self.collapsed.add if collapsed else self.collapsed.discard)(item.key)
            self.timer.start(300)

    def remember(self):
        if (
            not getattr(self.host, "root", None)
            or self.book != self.host.state.get("book_id")
            or getattr(self.host, "broken", False)
        ):
            return
        try:
            settings = management._read(self.host.root / db.PREFS)
            settings[self.title] = {
                "book": self.book,
                "widths": self.widths,
                "tab": self.tabs.currentIndex(),
                "group": self.group.currentIndex() if hasattr(self, "group") else 0,
                "collapsed": sorted(self.collapsed),
            }
            management._write(self.host.root, db.PREFS, settings)
        except ValueError, OSError, TypeError:
            pass

    def reload(self):
        self.ready = False
        state = self.host.state
        member = self.member.currentText()
        if self.book != state.get("book_id") or not self.member.count():
            self.timer.stop()
            self.book = state.get("book_id")
            self.view = ""
            self.search.clear()
            self.dismiss()
            member = ""
            settings = {}
            if getattr(self.host, "root", None):
                try:
                    settings = management._read(self.host.root / db.PREFS).get(self.title, {})
                except ValueError, OSError, TypeError:
                    pass
            if not isinstance(settings, dict) or settings.get("book") != self.book:
                settings = {}
            self.widths = settings.get("widths", {})
            self.collapsed = set(settings.get("collapsed", []))
            self.tabs.setCurrentIndex(settings.get("tab", 0))
            if hasattr(self, "group"):
                self.group.setCurrentIndex(settings.get("group", 0))
                self.closed.setChecked(False)
                self.versions.setChecked(False)
                self.checked = set()
        self.member.clear()
        self.member.addItems(["全部成员", *forms.members(state)])
        self.member.setCurrentText(member)
        self.ready = True
        self.refresh()

    def filters_data(self):
        return {
            "query": self.search.text().strip(),
            "member": self.member.currentText() if self.member.currentIndex() > 0 else "",
        }

    def refresh(self):
        if not self.ready:
            return
        self.ready = False
        t = self.tree
        view = self.tabs.tabText(self.tabs.currentIndex())
        if self.view != view:
            self.dismiss()
            self.view = view
            self.timer.start(300)
        saved = self.selected_key
        scroll = t.verticalScrollBar().value()
        t.blockSignals(True)
        t.setSortingEnabled(False)
        t.clear()
        self.detail.hide()
        self.items = {}
        self.render()
        for col, w in enumerate(self.widths.get(view, [])):
            if col < t.columnCount():
                t.setColumnWidth(col, w)
        t.setSortingEnabled(True)
        t.blockSignals(False)
        self.ready = True
        if saved and saved in self.items:
            t.setCurrentItem(self.items[saved][0])
        else:
            self.selected_key = ""
        t.verticalScrollBar().setValue(scroll)

    def group_row(self, parent, key, values):
        row = Row(parent, values, key, True)
        row.setExpanded(key not in self.collapsed)
        return row

    def line(self, parent, key, values, obj):
        row = Row(parent, values, key)
        self.items[key] = (row, obj)
        return row

    def details(self, item):
        if not item or item.key not in self.items:
            self.dismiss()
            return
        self.selected_key = item.key
        panel = QWidget()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        bar(layout, label("记录详情", "section"), None, action("关闭", self.dismiss, "link"))
        self.describe(layout, self.items[item.key][1])
        layout.addStretch()
        self.detail.setWidget(panel)
        self.detail.show()


class Assets(Page):
    def __init__(self, host):
        super().__init__(
            host,
            "资产管理",
            ["资产明细", "负债明细", "盘点历史", "资产趋势"],
            [
                action("新增账户或产品", lambda: forms.product(self).exec()),
                action("开始盘点", lambda: Inventory(self).exec(), "primary"),
            ],
        )
        self.group = combo(["按机构", "按成员", "按分类"])
        self.group.currentIndexChanged.connect(self.refresh)
        self.group.currentIndexChanged.connect(lambda: self.timer.start(300) if self.ready else None)
        self.closed = QCheckBox("含已结清")
        self.closed.toggled.connect(self.refresh)
        self.filters.insertWidget(0, self.group)
        self.filters.addWidget(self.closed)
        self.search.setPlaceholderText("搜索机构、账户、产品或分类")
        self.versions = QCheckBox("含旧版本")
        self.versions.toggled.connect(self.refresh)
        self.tools.addWidget(self.versions)
        self.compare_button = action("比较勾选的两次", self.comparison, "link")
        self.tools.addWidget(self.compare_button)
        self.tree.itemChanged.connect(self.mark)
        self.checked = set()
        self.tree.itemDoubleClicked.connect(self.edit)

    def show_history(self):
        self.tabs.setCurrentIndex(2)

    def show_trend(self):
        self.tabs.setCurrentIndex(3)

    def edit(self, item, col):
        if self.tabs.currentIndex() < 2 and item.key in self.items:
            p = self.items[item.key][1]
            if p.get("id") and not p.get("closed"):
                forms.balance(self, p).exec()

    def render(self):
        state = self.host.state
        t = f.totals(state)
        snaps = f.snapshots(state)
        history = self.tabs.currentIndex() >= 2
        trend = self.tabs.currentIndex() == 3
        self.summary.setText(
            f"最新金融资产  {f.money(t['assets'])}      总负债  {f.money(t['debts'])}      净金融资产  {f.money(t['net'])}"
        )
        span = (t["first"] + " 至 " + t["last"]) if t["first"] else "暂无"
        latest = snaps[-1]["date"] + " · 净额 " + f.money(snaps[-1]["net"]) if snaps else "暂无"
        self.note.setText(
            f"余额确认日 {span}    可用资金 {f.money(t['available'])}    最近盘点 {latest}"
            + (f"    {t['unknown']} 项未知，合计仅含已知余额" if t["unknown"] else "")
        )
        for widget in [self.member, self.search, self.closed, self.group]:
            widget.setVisible(not history)
        self.versions.setVisible(history and not trend)
        self.compare_button.setVisible(history)
        self.graph.setVisible(trend)
        if history:
            self.history(snaps, trend)
            return
        rows = excel.asset_rows(state, self.asset_filters())
        headings(self.tree, "名称 成员 分类 最新余额 确认日 来源", [205, 102, 110, 119, 112, 92])
        group = ["bank", "member", "category"][self.group.currentIndex()]
        groups = defaultdict(list)
        for r in rows:
            groups[r[group] or "无机构"].append(r)
        products = state.get("finance", {}).get("products", {})
        for name, items in groups.items():
            base = group + ":" + name
            parent = self.group_row(self.tree, base, [name, "", "", money_sum(items), "", ""])
            accounts = defaultdict(list)
            for r in items:
                accounts[r.get("account_id", "")].append(r)
            for key, parts in accounts.items():
                branch = parent
                if key:
                    branch = self.group_row(
                        parent,
                        base + key,
                        [excel.account(parts[0]), parts[0]["member"], "", money_sum(parts), "", ""],
                    )
                for r in parts:
                    text = f.UNKNOWN if r["amount"] is None else r["amount"]
                    self.line(
                        branch,
                        r["id"] or "借贷" + r["date"] + r["member"],
                        [r["name"], r["member"], r["category"], text, r["date"], r["source"]],
                        products.get(r["id"], r),
                    )
        self.foot.setText(
            f"当前 {len(rows)} 项 · 已知小计 {f.money(money_sum(rows))} 元    单击查看历史，双击更新余额。"
            if rows
            else "暂无匹配项目。可清空筛选，或新增账户并填写首次余额。"
        )

    def history(self, snaps, trend):
        if self.graph_layout.count():
            self.graph_layout.takeAt(0).widget().deleteLater()
        if trend:
            series = [(s["date"], s["net"], s["id"]) for s in snaps]
            self.graph_layout.addWidget(
                Trend(series, lambda key: self.tree.setCurrentItem(self.items[key][0]))
            )
        elif self.versions.isChecked():
            snaps = self.host.state.get("finance", {}).get("snapshots", [])
        self.checked.intersection_update(s["id"] for s in snaps)
        headings(self.tree, "盘点日 版本 金融资产 负债 净额 状态", [155, 62, 118, 105, 120, 205])
        self.tree.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        for s in snaps:
            status = "部分盘点" if s["net"] is None else "完整"
            if s["carry"]:
                status += f" · 含沿用 {s['carry']} 项"
            if f.stale(self.host.state, s):
                status += " · 有差异请复核"
            row = self.line(
                self.tree,
                s["id"],
                [
                    s["date"],
                    str(s["version"]),
                    *(s[k] if s[k] is not None else f.UNKNOWN for k in ("assets", "debts", "net")),
                    status,
                ],
                s,
            )
            row.setCheckState(
                0, Qt.CheckState.Checked if s["id"] in self.checked else Qt.CheckState.Unchecked
            )
        self.foot.setText(
            "勾选两次盘点可对比或导出。资料不足的净额不参与趋势。"
            if snaps
            else "尚无盘点。点击「开始盘点」保存首次快照。"
        )
        self.compare_button.setEnabled(len(self.checked) == 2)

    def mark(self, item, col):
        if self.tabs.currentIndex() >= 2:
            (self.checked.add if item.checkState(0) == Qt.CheckState.Checked else self.checked.discard)(
                item.key
            )
            self.compare_button.setEnabled(len(self.checked) == 2)

    def comparison(self):
        a, b = excel.selected(self.host.state, {"ids": list(self.checked)})
        panel = QWidget()
        panel.setObjectName("panel")
        v = QVBoxLayout(panel)
        bar(v, label("盘点对比", "section"), None, action("关闭", self.dismiss, "link"))
        text_block(v, f"{a['date']} 第 {a['version']} 版\n→ {b['date']} 第 {b['version']} 版")
        delta = None if None in (a["net"], b["net"]) else b["net"] - a["net"]
        text_block(v, "净额变动  " + f.money(delta), "section")
        for r in f.compare(a, b):
            text_block(
                v,
                f"{r['side']} · {person_line(r)} · {r['status']}\n{f.money(r['before'])} → {f.money(r['after'])}    差 {f.money(r['delta'])}",
            )
        v.addStretch()
        self.detail.setWidget(panel)
        self.detail.show()

    def describe(self, v, p):
        if self.tabs.currentIndex() >= 2:
            text_block(
                v, f"{p['date']} · 第 {p['version']} 版\n{p['recorded'].replace('T', ' ')}  {p['reason']}"
            )
            v.addWidget(action("修订该日最新版本", lambda: Inventory(self, p["date"]).exec()))
            if p["net"] is None:
                text_block(
                    v,
                    f"部分盘点 · 净额资料不足\n已知资产 {f.money(p['known_assets'])}\n已知负债 {f.money(p['known_debts'])}",
                    "warning",
                )
            text_block(v, f"应收 {f.money(p['receivable'])}    应付 {f.money(p['payable'])}")
            for r in p["rows"] + p["loans"]:
                text_block(
                    v,
                    f"{r['side']} · {person_line(r)}\n{r['date']}   {f.money(r['amount'])}   {r.get('status', r['source'])}",
                    "hint",
                )
            return
        if not p["id"]:
            text_block(v, "借贷本金按家庭成员与余额日期汇总，只计一次。")
            v.addWidget(action("去借贷管理", self.host.show_loans, "primary"))
            return
        text_block(v, person_line(p), "section")
        text_block(v, " · ".join(x for x in (p["bank"], excel.account(p), p["category"], p["note"]) if x))
        if not p["closed"]:
            bar(
                v,
                action("更新余额", lambda: forms.balance(self, p).exec(), "primary"),
                action("改资料", lambda: forms.product(self, p).exec()),
            )
            v.addWidget(action("结清停用", lambda: forms.balance(self, p, True).exec(), "link"))
        else:
            text_block(v, "已结清 · " + p["closed"], "tag")
        records = sorted(p["records"], key=lambda r: (r["date"], r["seq"]))
        if p["cost"] is not None and records:
            text_block(
                v, f"持有成本 {f.money(p['cost'])}    市值差额 {f.money(records[-1]['amount'] - p['cost'])}"
            )
        for k, title in [
            ("start", "起息"),
            ("due", "到期"),
            ("rate", "利率 %"),
            ("code", "代码"),
            ("quantity", "数量"),
            ("weight", "重量"),
            ("price", "参考单价"),
        ]:
            if p[k]:
                text_block(v, f"{title}  {p[k]}", "hint")
        text_block(v, "余额历史", "section")
        v.addWidget(Trend([(r["date"], r["amount"], r["seq"]) for r in records]))
        for i in reversed(range(len(records))):
            r = records[i]
            change = "变化 " + f.money(r["amount"] - records[i - 1]["amount"]) if i else "首次记录"
            text_block(
                v, f"{r['date']} · {r['source']} · {r['note']}\n{f.money(r['amount'])}    {change}", "hint"
            )

    def asset_filters(self):
        side = ("资产", "负债")[self.tabs.currentIndex()]
        return dict(self.filters_data(), closed=self.closed.isChecked(), side=side)

    def export_options(self):
        if self.tabs.currentIndex() >= 2:
            return excel.options(self.host.state, "snapshots", ids=sorted(self.checked) or list(self.items))
        return excel.options(self.host.state, "assets", **self.asset_filters())


class Loans(Page):
    def __init__(self, host):
        super().__init__(
            host,
            "借贷管理",
            ["应收款", "应付款", "已结清", "全部借据"],
            [
                action("登记借出", lambda: forms.loan(self, "应收").exec(), "primary"),
                action("登记借入", lambda: forms.loan(self, "应付").exec()),
            ],
        )
        self.search.setPlaceholderText("搜索姓名、称呼、利息约定或备注")
        self.tree.itemDoubleClicked.connect(self.edit)

    def edit(self, item, col):
        if item.key in self.items:
            forms.repayment(self, self.items[item.key][1]).exec()

    def options(self):
        return dict(self.filters_data(), status=["应收", "应付", "已结清", ""][self.tabs.currentIndex()])

    def render(self):
        state = self.host.state
        t = f.totals(state)
        self.summary.setText(
            f"待收本金  {f.money(t['receivable'])} · {t['people']} 人      待还本金  {f.money(t['payable'])}      逾期应收  {f.money(t['overdue'])}（已含）"
        )
        self.note.setText(
            "如平台流水含本金，请到全部流水手动设为不计收支。账户余额请单独更新。利息不抵本金，不自动计入流水。"
        )
        rows = excel.loan_rows(state, self.options())
        headings(
            self.tree,
            "往来人／借款日 家庭成员 本金 已还本金 剩余本金 状态 余额日期",
            [182, 103, 108, 98, 112, 90, 115],
        )
        groups = defaultdict(list)
        for r in rows:
            groups[r["person"], r["side"]].append(r)
        for (person, side), items in groups.items():
            parent = self.group_row(
                self.tree,
                person + side,
                [
                    items[0]["name"] + " · " + side,
                    "",
                    *(money_sum(items, k) for k in ("amount", "paid", "balance")),
                    "",
                    "",
                ],
            )
            for r in items:
                self.line(
                    parent,
                    r["id"],
                    [
                        r["date"] + (" 期初" if r["opening"] else ""),
                        r["member"],
                        r["amount"],
                        r["paid"],
                        r["balance"],
                        r["status"],
                        r["confirmed"],
                    ],
                    r,
                )
        self.foot.setText(
            f"当前 {len(rows)} 张借据    单击查看借还时间线，双击登记还款。"
            if rows
            else "暂无匹配借据。可切换到全部借据，或登记借出、借入。"
        )

    def describe(self, v, r):
        text_block(v, f"{r['name']} · {r['side']}", "section")
        text_block(
            v,
            f"{r['member']} · {r['date']} · {'期初余额' if r['opening'] else '借款'}\n本金 {f.money(r['amount'])}    剩余 {f.money(r['balance'])}\n到期 {r['due'] or '未约定'}    {r['status']}\n利息约定 {r['terms'] or '无'}    {r['note']}",
        )
        v.addWidget(
            action(
                "登记收回" if r["side"] == "应收" else "登记归还",
                lambda: forms.repayment(self, r).exec(),
                "primary",
            )
        )
        bar(
            v,
            action("更正借据", lambda: forms.loan(self, r["side"], r).exec(), "link"),
            action("作废借据", lambda: forms.void(self, r).exec(), "link"),
        )
        text_block(v, "借还时间线", "section")
        text_block(v, f"{r['date']}    初始本金 {f.money(r['amount'])}", "hint")
        balance = r["amount"]
        for p in r["payments"]:
            balance -= p["amount"]
            text_block(
                v,
                f"{p['date']} · {p['note']}\n本金 {f.money(p['amount'])}    利息 {f.money(p['interest'])}\n余 {f.money(balance)}",
            )
            bar(
                v,
                action("更正", lambda p=p: forms.repayment(self, r, p).exec(), "link"),
                action("作废", lambda p=p: forms.void(self, r, p).exec(), "link"),
            )
        for entry in self.host.state["finance"]["log"]:
            old = entry["before"]
            if old and (old.get("loan") == r["id"] or old.get("id") == r["id"]):
                text_block(
                    v,
                    f"{entry['at']} · {entry['command'].get('reason', '')}\n原金额 {f.money(old['amount'])} · {old['date']}",
                    "hint",
                )

    def export_options(self):
        return excel.options(self.host.state, "loans", **self.options())
