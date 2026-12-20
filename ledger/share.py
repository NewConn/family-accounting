"""Preview the actual export range before asking the background worker to write it."""

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import database, exchange
from .date_shortcuts import RANGES, DateShortcuts
from .dialogs import body, label
from .overview import action
from .records import date_edit, yuan


class ExportDialog(QDialog):
    def __init__(self, h, selection=None, finance=None, report=None):
        super().__init__(h)
        self.h = h
        self.s = h.state
        self.selection = selection
        self.finance = finance
        self.report = report
        self.resize(630, 525)
        v = body(self, "导出 Excel", "导出的是当前账本的副本。手动修改 Excel 不会回写账本。")
        self.mode = QComboBox()
        if finance:
            self.mode.addItem(finance["title"], "finance")
        if report:
            self.mode.addItem("导入报告", "report")
        if selection is not None:
            self.mode.addItem("当前筛选结果", "subset")
        for name, mode in [
            ("全部流水", "all"),
            ("日期范围", "dates"),
            ("指定批次新增", "batch"),
            ("增量导出", "delta"),
        ]:
            self.mode.addItem(name, mode)
        v.addWidget(self.mode)
        self.dates = QWidget()
        date_layout = QVBoxLayout(self.dates)
        date_layout.setContentsMargins(0, 0, 0, 0)
        self.shortcuts = DateShortcuts(RANGES)
        self.shortcuts.chosen.connect(self.select_dates)
        date_layout.addWidget(self.shortcuts)
        bar = QHBoxLayout()
        date_layout.addLayout(bar)
        now = QDate.currentDate()
        self.a, self.b = [
            date_edit(QDateEdit(x), "yyyy-MM-dd") for x in [QDate(now.year(), now.month(), 1), now]
        ]
        bar.addWidget(label("交易日期"))
        for w in (self.a, self.b):
            if w is self.b:
                bar.addWidget(label("至", "hint"))
            bar.addWidget(w, 1)
            w.dateChanged.connect(self.preview)
        v.addWidget(self.dates)
        self.range = QWidget()
        l = QVBoxLayout(self.range)
        self.begin = QComboBox()
        self.end = QComboBox()
        self.batch = QComboBox()
        l.addWidget(label("按操作先后选择，包含起止批次之间的全部变动。", "hint"))
        self.ids = exchange.timeline(self.s)
        if any(item.get("legacy") for item in self.s["batches"].values()):
            l.addWidget(label("增量从升级后的操作开始。旧版批次仅可按留存的快照导出。", "hint"))
        for key in reversed(self.ids):
            r = self.s["batches"][key]
            name = self.caption(key)
            self.begin.addItem("从  " + name, key)
            self.end.addItem("到  " + name, key)
            if r["new"]:
                self.batch.addItem(name, key)
        for key, r in self.s["batches"].items():
            if r.get("legacy") and r["new"]:
                self.batch.addItem("旧版快照  " + self.caption(key), key)
        for w in (self.begin, self.end, self.batch):
            l.addWidget(w)
            w.currentIndexChanged.connect(self.preview)
        v.addWidget(self.range)
        self.sheets = []
        line = QHBoxLayout()
        for name in ["月度收支", "分类统计", "待核对", "处理明细"]:
            c = QCheckBox(name)
            line.addWidget(c)
            self.sheets.append(c)
            c.clicked.connect(self.preview)
        v.addLayout(line)
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        v.addWidget(self.summary, 1)
        self.place = label("", "hint")
        self.place.setWordWrap(True)
        v.addWidget(self.place)
        bar = QHBoxLayout()
        self.more = action("向前扩展", self.extend)
        self.check = action("去核对", self.review, "link")
        bar.addWidget(self.more)
        bar.addWidget(self.check)
        bar.addStretch()
        bar.addWidget(action("取消", self.reject))
        bar.addWidget(action("另存为…", self.choose))
        self.save = action("确认导出", self.save_file, "primary")
        bar.addWidget(self.save)
        v.addLayout(bar)
        self.mode.currentIndexChanged.connect(self.change)
        self.change()

    def caption(self, key):
        b = self.s["batches"][key]
        return f"{b['time'].replace('T', ' ')}  {b['kind']}   新增 {len(b['new'])}  变更 {len(b['changes'])}   · {key[-6:]}"

    def change(self):
        m = self.mode.currentData()
        self.dates.setVisible(m == "dates")
        self.range.setVisible(m in ("batch", "delta"))
        self.batch.setVisible(m == "batch")
        self.begin.setVisible(m == "delta")
        self.end.setVisible(m == "delta")
        for i, c in enumerate(self.sheets):
            c.setVisible(m == "all" or (m in ("dates", "subset") and i < 2))
            c.setChecked(
                m == "all"
                and c.text() in self.s["config"].get("export_default", [w.text() for w in self.sheets])
            )
        self.dest = (
            self.h.root / database.OUTPUT / f"{self.mode.currentText()}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
        )
        self.place.setText(str(self.dest))
        self.preview()

    def extend(self):
        self.begin.setCurrentIndex(self.begin.findData(self.earlier))

    def review(self):
        self.reject()
        self.h.review()

    def select_dates(self, name):
        self.shortcuts.apply(name, self.a, self.b)
        self.preview()

    def preview(self):
        mode = self.mode.currentData()
        o = {"mode": mode, "sheets": [c.text() for c in self.sheets if c.isChecked() and not c.isHidden()]}
        self.save.setEnabled(False)
        self.more.hide()
        self.check.hide()
        if mode == "dates":
            self.shortcuts.sync(self.a, self.b)
            o.update(start=self.a.date().toString("yyyy-MM-dd"), end=self.b.date().toString("yyyy-MM-dd"))
        elif mode == "subset":
            o.update(keys=self.selection)
        elif mode == "batch":
            if not self.batch.currentData():
                self.summary.setPlainText("暂无有新增记录的批次。")
                return
            o.update(batch=self.batch.currentData())
        elif mode == "finance":
            o.update(self.finance)
        elif mode == "report":
            o.update(key=self.report)
        elif mode == "delta":
            o.update(start=self.begin.currentData(), end=self.end.currentData())
        try:
            report = exchange.summary(self.s, o)
        except ValueError as exc:
            self.summary.setPlainText(str(exc))
            return
        info = [f"{report['count']:,} 条  ·  " + "、".join(report["sheets"]), report.get("scope", "")]
        if mode == "batch" and any(o["batch"] in e.get("batches", []) for e in self.s.get("exports", [])):
            info.append("该批次已导出过，请核对是否重复。")
        if mode == "delta":
            info[1] = "    ".join(
                f"{name} {n} 笔" for name, n in zip(report["sheets"], report["parts"], strict=True)
            )
            info.append("导出记录不代表飞书已更新。旧账变更需要单独核对。")
            if report["overlap"]:
                info.append("⚠ 与已导出范围重叠，重复追加可能导致重复记账。")
            if held := report["held"]:
                info.append(f"暂缓 {len(held)} 笔退款争议，涉及 {yuan(sum(held.values()))} 元。")
                if report.get("since"):
                    info.append("最早相关操作  " + self.caption(report["since"]))
                self.check.show()
            self.earlier = report["earlier"]
            if self.earlier:
                self.more.show()
                info.append("此前暂缓的变动可能尚未追加，可向前扩展到 " + self.caption(self.earlier))
            info.extend(self.caption(k) for k in report["batches"])
        self.o = o
        self.summary.setPlainText("\n".join(info))
        self.save.setEnabled(True)

    def choose(self):
        dest = QFileDialog.getSaveFileName(self, "另存为", str(self.dest), "Excel (*.xlsx)")[0]
        if dest:
            self.dest = Path(dest)
            self.place.setText(dest)

    def save_file(self):
        if (
            self.dest.exists()
            and QMessageBox.question(
                self,
                "文件已存在",
                "确认覆盖所选 Excel 文件？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        if hasattr(self.h, "submit_form"):
            self.h.submit_form(self, "export", self.dest, options=self.o)
        else:
            self.h.commit("export", self.dest, options=self.o)
            self.accept()
