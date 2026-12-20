"""Search, drill-down and inspect original evidence without leaving the list."""

from PySide6.QtCore import QDate, QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QInputDialog, QLineEdit, QPlainTextEdit

from . import database, management
from .date_shortcuts import DateShortcuts
from .dialogs import label
from .model import money
from .overview import action
from .records import EntryDialog, Records, RefundDialog, provenance, totals, yuan
from .surface import frame


class Browse(Records):
    def __init__(self, host):
        super().__init__(host)
        self.origin = None
        self.limited = None
        self.sort_col = 2
        self.descending = True
        self.raw = None
        self.focus_key = None
        self.search.setPlaceholderText("简述、商户、备注、单号")
        self.search.setMinimumWidth(200)
        self.search.setMaximumWidth(270)
        self.start.setFixedWidth(123)
        self.end.setFixedWidth(123)
        self.dates = DateShortcuts()
        self.dates.chosen.connect(self.select_dates)
        self.title_row.insertWidget(1, self.dates)
        bar = QHBoxLayout()
        self.low, self.high = QLineEdit(), QLineEdit()
        for w, hint in [(self.low, "最低金额"), (self.high, "最高金额")]:
            w.setMaximumWidth(105)
            w.setPlaceholderText(hint)
            w.setClearButtonEnabled(True)
            w.textChanged.connect(self.filter_rows)
            bar.addWidget(w)
        self.extra = QComboBox()
        self.extra.addItems(["全部已入账", "有退款", "待核对", "不计收支", "分类冲突"])
        self.extra.currentIndexChanged.connect(self.mode_changed)
        bar.addWidget(self.extra)
        self.tags = label("", "tag")
        bar.addWidget(self.tags)
        bar.addStretch()
        self.back = action("返回", self.go_back, "link")
        bar.addWidget(self.back)
        self.layout().insertLayout(2, bar)
        self.panel, v = frame("panel", True, 14, 9)
        box = QHBoxLayout()
        self.layout().removeWidget(self.table)
        box.addWidget(self.table, 1)
        self.panel.setMinimumWidth(290)
        box.addWidget(self.panel)
        self.layout().insertLayout(self.layout().count() - 1, box, 1)
        head = QHBoxLayout()
        head.addWidget(label("流水详情", "section"))
        head.addStretch()
        head.addWidget(action("关闭 ×", self.dismiss, "link"))
        v.addLayout(head)
        self.head = label("", "section")
        self.head.setWordWrap(True)
        v.addWidget(self.head)
        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        v.addWidget(self.info, 1)
        line = QHBoxLayout()
        self.edit = action("编辑", self.do_edit)
        self.omit = action("不计收支", self.toggle, "primary")
        line.addWidget(self.edit)
        line.addWidget(self.omit)
        v.addLayout(line)
        self.dismiss()
        self.table.currentCellChanged.connect(self.focus)
        self.table.cellClicked.connect(self.focus)
        hdr = self.table.horizontalHeader()
        hdr.setSectionsClickable(True)
        hdr.sectionClicked.connect(self.sort)
        hdr.setMinimumSectionSize(32)
        self.table.setColumnWidth(0, 38)
        self.table.setColumnWidth(6, 82)
        self.table.setColumnWidth(7, 79)

    def remember(self):
        if (
            self.raw is None
            or self.raw["book_id"] != self.host.state["book_id"]
            or not self.host.ledger.exists()
        ):
            return
        try:
            self.dismiss()
            cfg = management._read(self.host.root / database.PREFS)
            cfg["流水视图"] = {
                "widths": [self.table.columnWidth(i) for i in range(8)],
                "sort": self.sort_col,
                "desc": self.descending,
            }
            management._write(self.host.root, database.PREFS, cfg)
        except ValueError, OSError, TypeError:
            self.host.message("未能保存视图偏好，账本内容不受影响。")

    def sort(self, j):
        if not j or not self.raw:
            return
        self.descending = not self.descending if j == self.sort_col else False
        self.sort_col = j
        hdr = self.table.horizontalHeader()
        hdr.setSortIndicatorShown(True)
        hdr.setSortIndicator(j, Qt.DescendingOrder if self.descending else Qt.AscendingOrder)
        self.reload(self.raw)

    def order(self, entries):
        def value(k):
            return k in self.state["conflicts"] if self.sort_col == 7 else entries[k][self.sort_col - 1]

        return sorted(entries, key=lambda k: (value(k), k), reverse=self.descending)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "panel"):
            self.panel.setFixedWidth(min(380, max(292, int(self.width() * 0.355))))
            self.columns()

    def columns(self):
        for j, threshold in ((3, 940), (4, 1130), (6, 1270), (7, 1400)):
            self.table.setColumnHidden(j, not self.panel.isHidden() and self.width() < threshold)

    def dismiss(self):
        self.panel.hide()
        self.columns()

    def go_back(self):
        origin = self.origin
        if origin:
            self.host.return_to(origin)

    def drill(self, filters, origin):
        self.origin = origin
        self.reset_filters()
        self.limited = filters.get("keys")
        if self.limited is not None:
            self.limited = set(self.limited)
        for name in ("start", "end"):
            if filters.get(name):
                w = getattr(self, name)
                with QSignalBlocker(w):
                    w.setDate(QDate.fromString(filters[name], "yyyy-MM-dd"))
        for name in ("side", "member", "category", "source"):
            if value := filters.get(name):
                w = getattr(self, name)
                with QSignalBlocker(w):
                    if w.findData(value) < 0:
                        w.addItem(value, value)
                    w.setCurrentIndex(w.findData(value))
        self.filter_rows()

    def reload(self, state):
        if self.raw is not None and state["book_id"] != self.raw["book_id"]:
            self.origin = None
            self.focus_key = None
            self.limited = None
            with QSignalBlocker(self.extra):
                self.extra.setCurrentIndex(0)
        if self.raw is None:
            with QSignalBlocker(self.extra):
                self.extra.setCurrentIndex(0)
            self.sort_col, self.descending = 2, True
            try:
                prefs = management._read(self.host.root / database.PREFS).get("流水视图", {})
                if prefs and int(prefs["sort"]) in range(1, 8):
                    self.sort_col, self.descending = int(prefs["sort"]), bool(prefs["desc"])
                    for j, width in enumerate(prefs["widths"][:8]):
                        if j != 1:
                            self.table.setColumnWidth(j, max(32, min(int(width), 480)))
            except KeyError, ValueError, OSError, TypeError:
                pass
        self.raw = state
        self.dismiss()
        super().reload(
            dict(state, entries=state.get("omitted", {})) if self.extra.currentIndex() == 3 else state
        )

    def sync_snapshot(self):
        if self.raw is not self.host.state:
            self.reload(self.host.state)

    def mode_changed(self):
        if self.raw:
            self.reload(self.raw)

    def reset_filters(self):
        self.limited = None
        for w in (self.low, self.high):
            with QSignalBlocker(w):
                w.clear()
        if self.extra.currentIndex() == 3:
            self.extra.setCurrentIndex(0)
        else:
            with QSignalBlocker(self.extra):
                self.extra.setCurrentIndex(0)
        super().reset_filters()

    def accepts(self, key, v):
        if self.limited is not None and key not in self.limited:
            return False
        if not self.minimum <= v[4] <= self.maximum:
            return False
        if self.extra.currentIndex() == 4:
            return self.raw["registry"]["origins"].get(key, {}).get("conflict", False)
        if self.extra.currentIndex() == 1:
            return any(d.get("累计退款") or d.get("角色") == "退款" for d in self.details[key])
        if self.extra.currentIndex() == 2:
            return key in self.raw["held"] or key in self.raw["conflicts"]
        return True

    def select_dates(self, name):
        self.dates.apply(name, self.start, self.end)
        self.filter_rows()

    def filter_rows(self):
        if not self.raw:
            return
        self.dates.sync(self.start, self.end)
        self.dismiss()
        try:
            self.minimum = money(self.low.text() or "0")
            self.maximum = money(self.high.text()) if self.high.text() else 10**16
        except ValueError:
            self.minimum, self.maximum = 1, 0
        super().filter_rows()
        if self.minimum > self.maximum:
            self.totals.setText("请检查金额范围")
        if self.extra.currentIndex() == 3:
            self.totals.setText(f"不计收支  {len(self.visible)} 笔   ·   不包含在总账和统计中")
        self.export.setEnabled(self.extra.currentIndex() != 3 and self.minimum <= self.maximum)
        self.back.setVisible(bool(self.origin))
        self.back.setText("返回" + getattr(self.origin, "caption", "来源页"))
        tags = [w.currentText() for w in self.boxes if w.currentData()]
        if self.limited is not None:
            tags.append("指定流水")
        self.tags.setText("  ·  ".join(tags))
        self.tags.setVisible(bool(tags))

    def selection(self):
        super().selection()
        if not hasattr(self, "extra"):
            return
        if self.extra.currentIndex() == 3:
            for w in self.actions:
                w.setEnabled(False)
        selected = self.selected()
        if selected:
            selected_amount = sum(self.state["entries"][k][4] for k in selected)
            self.count.setText(f"已选 {len(selected)} 笔  ·  金额 {yuan(selected_amount)}")
            self.count.setToolTip(totals(self.state["entries"][k] for k in selected))
        else:
            self.count.setToolTip("")

    def focus(self, i, j, *_):
        if i < 0 or j <= 0 or i >= len(self.keys) or self.table.isRowHidden(i):
            return
        k = self.focus_key = self.keys[i]
        row = self.state["entries"][k]
        omitted = k in self.raw.get("omitted", {})
        self.head.setText(row[0][:24] + f"\n{row[2]}  ¥ {yuan(row[4])}   ·   {row[5]}")
        self.info.setPlainText(provenance(self.state, k, self.details[k]))
        self.edit.setVisible(not omitted)
        self.edit.setText("核对退款" if k in self.raw["conflicts"] else "编辑")
        self.omit.setText("恢复计入" if omitted else "不计收支")
        self.panel.show()
        self.columns()

    def _form(self, dialog, submit):
        dialog.save.clicked.disconnect()
        dialog.save.clicked.connect(submit)
        dialog.exec()
        dialog.deleteLater()

    def new_entry(self):
        self._entry(None)

    def edit_entry(self, key):
        self._entry(key)

    def _entry(self, key):
        self.sync_snapshot()
        dialog = EntryDialog(self.raw, key, self)

        def save():
            values = dialog.values()
            if key is None:
                self.host.submit_form(dialog, "add", values)
            elif dialog.also.isChecked():
                from .rules_ui import from_entry

                command = from_entry(self.host, key, values)
                if command:
                    self.host.submit_form(
                        dialog, "edit_rule", key, values, command, confirm=dialog.confirm.isChecked()
                    )
            else:
                self.host.submit_form(dialog, "edit", key, values, confirm=dialog.confirm.isChecked())

        self._form(dialog, save)

    def resolve_entry(self, key):
        self.sync_snapshot()
        dialog = RefundDialog(self.raw, key, self)
        self._form(dialog, lambda: self.host.submit_form(dialog, "resolve", key, *dialog.result_values()))

    def do_edit(self):
        k = self.focus_key
        if k in self.raw["conflicts"]:
            self.resolve_entry(k)
        else:
            self.edit_entry(k)

    def open_row(self, i, j):
        if self.extra.currentIndex() != 3:
            super().open_row(i, j)

    def menu(self, pos):
        if self.extra.currentIndex() != 3:
            super().menu(pos)

    def toggle(self):
        k = self.focus_key
        if k in self.raw["omitted"]:
            row = self.raw["omitted"][k]
            if k in self.raw["restoring"]:
                self.resolve_entry(k)
            elif self.host.ask(
                "恢复计入",
                f"{row[0]}  {yuan(row[4])} 元。按最新退款重算，全退留在明细，金额有争议时去待核对确认。",
            ):
                self.host.commit("include", k)
        else:
            reason, ok = QInputDialog.getItem(
                self,
                "不计收支",
                "请选择原因。将从统计中移除，保留原始凭证。",
                ["借贷本金", "个人资金划转", "其他"],
                0,
                True,
            )
            if ok and reason.strip():
                self.host.commit("exclude", k, reason.strip())
