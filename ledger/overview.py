"""Monthly overview and batch receipts from the same committed snapshot."""

from collections import Counter
from datetime import datetime

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from .dialogs import button, label
from .surface import frame


def cash(n):
    return f"{n / 100:,.2f}"


def action(title, fn, style=""):
    b = button(title, style)
    b.clicked.connect(lambda: fn())
    return b


def title(text, size=14, color="#193339", weight=500):
    w = label(text)
    w.setStyleSheet(f"font-size:{size}px; font-weight:{weight}; color:{color};")
    return w


COLORS = ["#147a70", "#e5a457", "#608ac1", "#87b8a8", "#977db6", "#d2dede"]


class Ring(QWidget):
    def __init__(self, values, n):
        super().__init__()
        self.values = values
        self.setFixedSize(138, 138)
        v = QVBoxLayout(self)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for w in [title(f"{n:,}", 22, "#133938", 700), label("支出笔数", "hint")]:
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            v.addWidget(w)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(11, 11, 116, 116)
        start = 90 * 16
        total = sum(self.values)
        for col, value in zip(COLORS, self.values or [1]):
            p.setPen(
                QPen(QColor(col if total else "#e6efee"), 17, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap)
            )
            angle = round(5760 * value / (total or 1))
            p.drawArc(box, start, -max(1, angle - (28 if len(self.values) > 1 else 0)))
            start -= angle
        p.end()


def purge(layout):
    while layout.count():
        it = layout.takeAt(0)
        if it.widget():
            it.widget().hide()
            it.widget().deleteLater()
        elif it.layout():
            purge(it.layout())


class Dashboard(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.month = ""
        self.mode = "支出"
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(26, 21, 26, 17)
        self.v.setSpacing(14)

    def change(self, month):
        self.month = month
        self.reload()

    def reload(self):
        h = self.host
        s = h.state
        v = self.v
        purge(v)
        rows = s["entries"]
        top = QHBoxLayout()
        top.addWidget(label("家庭概览", "title"))
        top.addStretch()
        sel = QComboBox()
        months = sorted({v[1][:7] for v in rows.values()}, reverse=True)
        if self.month not in months:
            self.month = months[0] if months else ""
        sel.addItems(months or [datetime.now().strftime("%Y-%m")])
        if self.month:
            sel.setCurrentText(self.month)
        sel.setToolTip("选择统计月份，默认展示最近有流水的月份")
        sel.currentTextChanged.connect(self.change)
        top.addWidget(sel)
        top.addWidget(action("导入账单", h.show_import))
        top.addWidget(action("＋ 记一笔", h.records.new_entry, "primary"))
        v.addLayout(top)
        strip = QHBoxLayout()
        path = label("当前账本    " + str(h.root), "hint")
        path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        path.setToolTip(str(h.root))
        strip.addWidget(path, 1)
        strip.addWidget(label("最近备份   " + h.backup_time, "hint"))
        v.addLayout(strip)
        if not h.ledger.exists() or h.broken:
            box, b = frame("panel", True, 30, 14)
            b.addStretch()
            b.addWidget(label("请选择账本" if not h.broken else "账本无法读取", "title"))
            desc = label(
                h.broken or "新建本地账本，或从旧版复制已有记录。升级时请保留 config 和 data 目录。",
                "warning" if h.broken else "hint",
            )
            desc.setWordWrap(True)
            b.addWidget(desc)
            bar = QHBoxLayout()
            if not h.broken:
                bar.addWidget(action("新建空账本", lambda: h.commit("create"), "primary"))
            bar.addWidget(action("打开已有账本", h.pick_book))
            bar.addWidget(action("迁移旧版", h.migrate_book))
            bar.addWidget(action("从备份恢复", h.restore_book))
            bar.addStretch()
            b.addLayout(bar)
            if not h.broken:
                b.addWidget(action("已有标准六列历史流水？载入历史账", h.history, "link"))
            b.addStretch()
            v.addWidget(box, 1)
            return
        items = sorted(
            ((k, x) for k, x in rows.items() if x[1][:7] == self.month), key=lambda z: z[1][1], reverse=True
        )
        sides = Counter()
        counts = Counter()
        categories = Counter()
        for k, x in items:
            sides[x[2]] += x[4]
            counts[x[2]] += 1
            if x[2] == self.mode:
                categories[x[3]] += x[4]
        sides["结余"] = sides["收入"] - sides["支出"]
        cards = QHBoxLayout()
        cards.setSpacing(14)
        for side in ("结余", "收入", "支出"):
            box, b = frame("panel", True, 17, 5)
            accent = side == "结余"
            if accent:
                box.setStyleSheet("QWidget#panel{background:#106d63;border:1px solid #116c63;}")
            b.addWidget(title("本月" + side, 14, "#ceebe2" if accent else "#556d74"))
            b.addWidget(title("¥ " + cash(sides[side]), 24, "#ffffff" if accent else "#193b37", 700))
            b.addWidget(
                title(
                    f"{len(items) if accent else counts[side]:,} 笔" + ("收支" if accent else side),
                    13,
                    "#ceebe2" if accent else "#64757b",
                )
            )
            cards.addWidget(box, 1)
        v.addLayout(cards)
        todo, t = frame("panel", False, 13, 7)
        t.addWidget(title("全账待办", 14, "#254744", 600))
        t.addWidget(action(f"待核对   {s['issues']} 项", h.review, "link"))
        t.addWidget(action(f"待归档   {sum(map(len, s['pending'].values()))} 项", h.pending, "link"))
        t.addStretch()
        t.addWidget(action("检查覆盖范围", h.show_coverage, "link"))
        v.addWidget(todo)
        bottom = QHBoxLayout()
        bottom.setSpacing(14)
        chart, c = frame("panel", True, 17, 10)
        cap = QHBoxLayout()
        cap.addWidget(label("分类统计", "section"))
        cap.addStretch()

        def flip():
            self.mode = "收入" if self.mode == "支出" else "支出"
            self.reload()

        cap.addWidget(action(f"{self.mode}  ⇄", flip, "link"))
        c.addLayout(cap)
        main = categories.most_common(5)
        if len(categories) > 5:
            main.append(("其余分类", sides[self.mode] - sum(n for _, n in main)))
        group = QHBoxLayout()
        ring = Ring([n for _, n in main], counts[self.mode])
        if self.mode == "收入":
            ring.layout().itemAt(1).widget().setText("收入笔数")
        group.addWidget(ring)
        group.addSpacing(10)
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        for i, (key, n) in enumerate(main):
            grid.addWidget(title("●", 15, COLORS[i]), i, 0)
            grid.addWidget(title(key, 13), i, 1)
            grid.addWidget(title(cash(n), 13, "#193339", 600), i, 2, Qt.AlignmentFlag.AlignRight)
            grid.addWidget(
                title(f"{n / sides[self.mode]:.0%}", 12, "#5b7479"), i, 3, Qt.AlignmentFlag.AlignRight
            )
        group.addLayout(grid, 1)
        c.addStretch()
        c.addLayout(group)
        c.addStretch()
        c.addWidget(action("月度及成员统计", h.statistics, "link"))
        bottom.addWidget(chart, 10)
        recent, r = frame("panel", True, 16, 3)
        head = QHBoxLayout()
        head.addWidget(label("最近流水", "section"))
        head.addStretch()
        head.addWidget(action("全部流水  ›", h.show_records, "link"))
        r.addLayout(head)
        for k, x in items[:5]:
            r.addStretch()
            row = QHBoxLayout()
            row.addWidget(label(x[1][5:10], "hint"))
            link = action(
                x[0][:13] + ("…" if len(x[0]) > 13 else ""), lambda k=k: h.records.edit_entry(k), "link"
            )
            link.setToolTip(x[0])
            link.setStyleSheet("text-align:left; color:#203d44;")
            link.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            row.addWidget(link, 1)
            row.addWidget(label(x[3], "hint"))
            row.addSpacing(6)
            income = x[2] == "收入"
            row.addWidget(
                title(("+" if income else "−") + cash(x[4]), 14, "#007469" if income else "#283e47", 600)
            )
            r.addLayout(row)
        if not items:
            r.addWidget(label("本月还没有流水。", "hint"))
            if not s["history"]:
                r.addWidget(action("载入历史账", h.history, "link"))
        r.addStretch()
        bottom.addWidget(recent, 11)
        v.addLayout(bottom, 1)
        foot = QHBoxLayout()
        foot.addWidget(label(f"总账 {len(rows):,} 笔", "hint"))
        foot.addStretch()
        if s["last_report"]:
            foot.addWidget(action("最近导入报告", h.last_receipt, "link"))
        foot.addWidget(action("导出 Excel", h.export_dialog))
        v.addLayout(foot)
