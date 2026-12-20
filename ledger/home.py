"""Date-scoped income and expense, with clearly separate balance dates."""

from collections import Counter

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QDateEdit, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from .date_shortcuts import DateShortcuts, date_span
from .dialogs import label
from .finance import money, snapshots, totals
from .overview import COLORS, Dashboard, action, purge, title
from .records import date_edit
from .rules import color as category_color
from .surface import frame


def link(text, slot, color="#125750", size=14, weight=500):
    w = action(text, slot, "link")
    w.setStyleSheet(
        f"QPushButton{{color:{color};font-size:{size}px;font-weight:{weight};text-align:left;padding:2px 0px;}}"
    )
    w.setToolTip(text)
    return w


def window(month):
    return {
        "start": month.toString("yyyy-MM-01"),
        "end": month.addMonths(1).addDays(-1).toString("yyyy-MM-dd"),
    }


def coverage_label(state, month):
    from .periods import accounts, assess

    groups = accounts(state)
    if not groups:
        return "尚无完整平台账期"
    missing = sum(not assess(group, month.year(), month.month())["complete"] for group in groups.values())
    return f"{missing} 个账户未完整覆盖" if missing else ""


class MonthBars(QWidget):
    def __init__(self, period, values, peak, change):
        super().__init__()
        self.period = period
        self.sums = [values[period, k] for k in ("收入", "支出")]
        self.peak = peak
        self.change = change
        self.setMinimumHeight(94)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{period}  收入 {money(self.sums[0])} 元\n支出 {money(self.sums[1])} 元")

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.change(self.period)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        base = self.height() - 27
        for i in range(4):
            p.setPen(QColor("#e6eeee"))
            y = base - i * (base - 7) // 3
            p.drawLine(0, y, w, y)
        p.setPen(Qt.NoPen)
        for j, color in enumerate(("#1d9280", "#e8a757")):
            h = max(2, round(self.sums[j] * (base - 8) / self.peak))
            p.setBrush(QColor(color if self.sums[j] else "#dfebe9"))
            p.drawRoundedRect(w // 2 - 17 + 19 * j, base - h, 15, h, 3, 3)
        p.setPen(QColor("#285456"))
        p.drawText(0, base + 3, w, 21, Qt.AlignCenter, self.period[5:] + " 月")
        p.end()


class Home(Dashboard):
    caption = "家庭概览"

    def reload(self):
        h = self.host
        if not h.ledger.exists() or h.broken:
            super().reload()
            return
        s = h.state
        items = s["entries"]
        m = self.month or max(
            (r[1][:7] for r in items.values()), default=QDate.currentDate().toString("yyyy-MM")
        )
        if items:
            self.month = m
        date = QDate.fromString(m + "-01", "yyyy-MM-dd")
        group = window(date)
        purge(self.v)
        v = self.v
        v.setContentsMargins(23, 16, 23, 12)
        v.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(label("家庭概览", "title"))
        head.addSpacing(12)
        picker = date_edit(QDateEdit(date), "yyyy 年 MM 月")
        picker.setFixedWidth(156)
        picker.dateChanged.connect(lambda d: self.change(d.toString("yyyy-MM")))
        head.addWidget(picker)
        months = DateShortcuts(("本月", "上月"))
        months.mark(next((k for k in months.buttons if date_span(k)[0] == date), None))
        months.chosen.connect(lambda name: self.change(date_span(name)[0].toString("yyyy-MM")))
        head.addWidget(months)
        head.addStretch()
        head.addWidget(action("导出 Excel", h.export_dialog))
        head.addWidget(action("导入账单", h.show_import, "primary"))
        v.addLayout(head)
        values = Counter()
        n = Counter()
        cats = Counter()
        recent = []
        for k, x in items.items():
            values[x[1][:7], x[2]] += x[4]
            if x[1][:7] == m:
                n[x[2]] += 1
                if x[2] == self.mode:
                    cats[x[3]] += x[4]
                recent.append((k, x))
        previous = date.addMonths(-1)
        prev = previous.toString("yyyy-MM")
        incomplete = coverage_label(s, date)
        compare = not incomplete and not coverage_label(s, previous)

        def total(period, side):
            return (
                values[period, side] if side != "结余" else values[period, "收入"] - values[period, "支出"]
            )

        cards = QHBoxLayout()
        for side in ("结余", "收入", "支出"):
            p, b = frame("panel", True, 14, 2)
            accent = side == "结余"
            if accent:
                p.setStyleSheet("QWidget#panel{background:#106d63;border:1px solid #116c63;}")
            b.addWidget(title(side + "   ›", 14, "#ceebe2" if accent else "#557174"))
            val = total(m, side)
            f = group if accent else dict(group, side=side)
            number = link(
                "¥ " + money(val), lambda f=f: h.drill(f, self), "white" if accent else "#193b37", 23, 700
            )
            if accent:
                number.setStyleSheet(number.styleSheet() + "QPushButton:hover{background:#19796c;}")
            b.addWidget(number)
            base = total(prev, side)
            tip = f"{len(recent) if accent else n[side]} 笔" + (
                f"    较上月 {(val - base) / abs(base):+.1%}" if compare and base else ""
            )
            b.addWidget(title(tip, 12, "#c6e6df" if accent else "#61777a"))
            cards.addWidget(p, 1)
        v.addLayout(cards)
        bar = QHBoxLayout()
        if s["issues"]:
            bar.addWidget(action(f"全账待核对  {s['issues']} 项", h.review, "link"))
        if incomplete:
            bar.addWidget(action(incomplete + "  ›", h.show_coverage, "link"))
        bar.addStretch()
        if s.get("report_id"):
            bar.addWidget(action("最近导入报告  ›", h.last_receipt, "link"))
        bar.addWidget(action("统计分析  ›", h.statistics, "link"))
        v.addLayout(bar)
        body = QHBoxLayout()
        chart, c = frame("panel", True, 14, 5)
        line = QHBoxLayout()
        line.addWidget(label("近六个月", "section"))
        line.addStretch()
        line.addWidget(title("●  收入", 12, "#107969"))
        line.addWidget(title("●  支出", 12, "#ad691d"))
        c.addLayout(line)
        hist = QHBoxLayout()
        periods = [date.addMonths(i).toString("yyyy-MM") for i in range(-5, 1)]
        peak = max([1] + [values[p, d] for p in periods for d in ("收入", "支出")])
        hist.setSpacing(0)
        for period in periods:
            hist.addWidget(MonthBars(period, values, peak, self.change), 1)
        c.addLayout(hist, 1)
        body.addWidget(chart, 10)
        block, b = frame("panel", True, 14, 1)
        row = QHBoxLayout()
        row.addWidget(label(self.mode + "分类", "section"))
        row.addStretch()
        row.addWidget(action("切换收支", self.flip, "link"))
        b.addLayout(row)
        for i, (cat, value) in enumerate(cats.most_common(5)):
            row = QHBoxLayout()
            row.addWidget(title("●", 14, category_color(s, self.mode, cat) or COLORS[i]))
            row.addWidget(
                link(cat, lambda cat=cat: h.drill(dict(group, side=self.mode, category=cat), self)), 1
            )
            row.addWidget(title(money(value), 13, "#204342", 600))
            row.addSpacing(8)
            row.addWidget(title(f"{value / values[m, self.mode]:.1%}", 12, "#637a80"))
            b.addLayout(row, 1)
        if not cats:
            b.addWidget(label("所选月份暂无" + self.mode, "hint"))
        if len(cats) < 4:
            b.addStretch()
        body.addWidget(block, 9)
        v.addLayout(body, 5)
        strip, t = frame("panel", False, 12, 10)
        if s.get("finance"):
            data = totals(s)
            snaps = snapshots(s)
            t.addWidget(label("最新记录", "tag"))
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(
                link(
                    f"金融资产 {money(data['assets'])}     负债 {money(data['debts'])}     净额 {money(data['net'])}  ›",
                    h.show_assets,
                    "#145a55",
                    15,
                    600,
                )
            )
            dates = (
                f"{data['unknown']} 项未知，仅计已知余额   " if data["unknown"] else ""
            ) + f"余额日期  {data['first'] or '—'} 至 {data['last'] or '—'}"
            col.addWidget(
                label(
                    dates + "    ·    最近整体盘点  " + (snaps[-1]["date"] if snaps else "尚未盘点"), "hint"
                )
            )
            t.addLayout(col, 1)
            if data["receivable"]:
                t.addWidget(action("含应收 " + money(data["receivable"]), h.show_loans, "link"))
            else:
                t.addWidget(action("查看资产", h.show_assets, "link"))
        else:
            t.addWidget(label("家庭资产", "section"))
            t.addWidget(label("单独记录余额，随时盘点。", "hint"))
            t.addStretch()
            t.addWidget(action("添加首项资产  ›", h.show_assets, "link"))
        v.addWidget(strip)
        box, r = frame("panel", True, 13, 3)
        line = QHBoxLayout()
        line.addWidget(label("最近流水", "section"))
        line.addStretch()
        line.addWidget(action("查看当月  ›", lambda: h.drill(group, self), "link"))
        r.addLayout(line)
        for k, x in sorted(recent, key=lambda a: a[1][1], reverse=True)[:3]:
            row = QHBoxLayout()
            row.addWidget(label(x[1][5:10], "hint"))
            row.addSpacing(12)
            name = link(x[0][:30], lambda k=k: self.detail(k))
            name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            row.addWidget(name, 1)
            for txt in (x[3], x[5]):
                tag = label(txt, "hint")
                tag.setFixedWidth(82)
                row.addWidget(tag)
            amt = title(
                ("+" if x[2] == "收入" else "−") + money(x[4]),
                14,
                "#087568" if x[2] == "收入" else "#1c3b3c",
                600,
            )
            amt.setFixedWidth(115)
            amt.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.addWidget(amt)
            r.addLayout(row)
        if not recent:
            r.addWidget(label("所选月份暂无流水。", "hint"))
        r.addStretch()
        v.addWidget(box, 3)
        foot = QHBoxLayout()
        path = label(f"账本   {h.root}", "hint")
        path.setToolTip(str(h.root))
        path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        foot.addWidget(path, 1)
        foot.addWidget(label("最近备份   " + h.backup_time, "hint"))
        v.addLayout(foot)

    def flip(self):
        self.mode = "收入" if self.mode == "支出" else "支出"
        self.reload()

    def detail(self, k):
        self.host.drill({"keys": [k]}, self)
        r = self.host.records
        r.table.setCurrentCell(r.keys.index(k), 1)
