"""Date-specific inventory editor. Only explicit confirmations enter values()."""

from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from openpyxl.utils.exceptions import InvalidFileException
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QBrush, QColor, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from . import exchange
from . import finance as f
from . import finance_excel as excel
from .dialogs import label
from .finance_forms import action, bar, calendar, combo, preview, verify


class Inventory(QDialog):
    def __init__(self, page, d=None):
        super().__init__(page)
        self.page = page
        self.state = page.host.state
        self.drafts = self.state.get("finance", {}).get("drafts", {})
        self.d = d or (
            max(self.drafts, key=lambda key: self.drafts[key]["seq"]) if self.drafts else f.today()
        )
        self.setWindowTitle("家庭整体盘点")
        self.resize(900, 595)
        self.dirty = False
        layout = QVBoxLayout(self)
        self.when = calendar(self.d)
        self.choose = combo(["继续草稿", *sorted(self.drafts, reverse=True)])
        self.choose.setVisible(bool(self.drafts))
        bar(
            layout,
            label("盘点日", "section"),
            self.when,
            self.choose,
            None,
            action("生成盘点模板", self.template),
            action("导入盘点表", self.read),
        )
        self.bank = combo([])
        self.member = combo([])
        self.pending = QCheckBox("只看未确认")
        self.counter = label("", "hint")
        bar(layout, self.bank, self.member, self.pending, None, self.counter)
        self.table = t = QTableWidget(0, 6)
        t.setHorizontalHeaderLabels(["账户 / 产品", "上次余额", "确认日", "本次余额", "变化", "状态"])
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        t.horizontalHeader().setMinimumSectionSize(80)
        t.setColumnWidth(2, 116)
        t.setColumnWidth(3, 118)
        t.installEventFilter(self)
        layout.addWidget(t)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("该日已有盘点，保存将新增修订版。请填写修订原因。")
        self.reason.textEdited.connect(self.changed)
        layout.addWidget(self.reason)
        self.hint = label("", "hint")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        bar(
            layout,
            action("确认所选未变", self.confirm),
            action("清空所选", self.clear_selected),
            None,
            action("取消", self.reject),
            action("保存草稿", self.save_draft),
            action("预览并完成盘点", self.complete, "primary"),
        )
        self.load()
        self.when.dateChanged.connect(lambda: self.switch(self.when.text()))
        self.choose.activated.connect(lambda i: self.switch(self.choose.currentText()) if i else None)
        self.member.currentIndexChanged.connect(self.refresh)
        self.bank.currentIndexChanged.connect(self.refresh)
        self.pending.toggled.connect(self.refresh)
        t.itemChanged.connect(self.edited)

    def changed(self):
        self.dirty = True

    def switch(self, d):
        if self.d != d and (
            not self.dirty
            or QMessageBox.question(self, "切换盘点日", "放弃当前未保存的修改？")
            == QMessageBox.StandardButton.Yes
        ):
            self.d = d
            self.load()
        self.when.blockSignals(True)
        self.when.setDate(self.when.date().fromString(self.d, "yyyy-MM-dd"))
        self.when.blockSignals(False)
        self.choose.setCurrentIndex(0)

    def load(self):
        self.dirty = False
        self.rows = f.checklist(self.state, self.d)
        self.notes = [r for r in f.loans(self.state, self.d) if r["balance"] != 0]
        self.old = next((s for s in f.snapshots(self.state) if s["date"] == self.d), None)
        self.reason.clear()
        self.reason.setVisible(bool(self.old))
        for w, key, all_text in ((self.bank, "bank", "全部机构"), (self.member, "member", "全部成员")):
            w.blockSignals(True)
            w.clear()
            w.addItem(all_text)
            for v in sorted({r[key] for r in self.rows}):
                w.addItem(v or "无机构", v)
            w.blockSignals(False)
        draft = self.drafts.get(self.d, {}).get("values", {})
        t = self.table
        t.blockSignals(True)
        t.setRowCount(0)
        t.setRowCount(len(self.rows) + len(self.notes))

        def put(i, values, editable):
            for j, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if j in (1, 3, 4):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if j != 3 or not editable:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                else:
                    item.setBackground(QBrush(QColor("#e1f3ef")))
                t.setItem(i, j, item)

        for i, r in enumerate(self.rows):
            name = " · ".join(
                dict.fromkeys(x for x in [r["member"], r["bank"], excel.account(r), r["name"]] if x)
            )
            old = f.money(r["amount"]) if r["amount"] is not None else "未知"
            value = draft.get(r["id"])
            put(i, [name, old, r["date"], f.money(value) if value is not None else "", "", ""], True)
            self.update_line(i)
        for i, r in enumerate(self.notes, len(self.rows)):
            put(
                i,
                [
                    f"{r['side']} · {r['name']} · {r['member']} · {r['date']}",
                    "",
                    "",
                    f.money(r["balance"]),
                    "",
                    "期初前未知" if r["balance"] is None else "借贷只读",
                ],
                False,
            )
        t.blockSignals(False)
        self.hint.setText(
            ("已载入草稿。 " if self.d in self.drafts else "")
            + "绿色列填写余额，空白待确认。可粘贴一列金额，Enter 换行。借贷来自盘点日的借据与还款，请在借贷管理更正。"
        )
        self.refresh()

    def update_line(self, i):
        r = self.rows[i]
        cell = self.table.item(i, 3)
        old = r["amount"]
        cell.setToolTip("空白待确认" if not cell.text() else cell.text())
        delta = "—"
        status = "待确认"
        if cell.text().strip():
            try:
                value = f.cents(cell.text())
                status = "确认未变" if value == old else "已更新"
                if old is not None:
                    delta = f.money(value - old)
            except ValueError:
                status = "金额错误"
        self.table.item(i, 4).setText(delta)
        self.table.item(i, 5).setText(status)

    def edited(self, item):
        if item.column() != 3:
            return
        self.dirty = True
        self.table.blockSignals(True)
        self.update_line(item.row())
        self.table.blockSignals(False)
        self.refresh()

    def refresh(self):
        count = 0
        for i, r in enumerate(self.rows):
            done = self.table.item(i, 5).text() in ("已更新", "确认未变")
            count += done
            hidden = (
                (self.member.currentIndex() > 0 and r["member"] != self.member.currentData())
                or (self.bank.currentIndex() > 0 and r["bank"] != self.bank.currentData())
                or (self.pending.isChecked() and done)
            )
            self.table.setRowHidden(i, hidden)
        self.counter.setText(f"全体已确认 {count} / {len(self.rows)}    待确认 {len(self.rows) - count}")

    def values(self):
        result = {}
        for i, r in enumerate(self.rows):
            text = self.table.item(i, 3).text().strip()
            if text:
                try:
                    result[r["id"]] = f.cents(text)
                except ValueError as e:
                    raise ValueError(f"第 {i + 1} 行 · {r['name']} · {e}") from e
        return result

    def selected(self):
        return [
            idx.row()
            for idx in self.table.selectionModel().selectedRows()
            if idx.row() < len(self.rows) and not self.table.isRowHidden(idx.row())
        ]

    def confirm(self):
        for i in self.selected():
            n = self.rows[i]["amount"]
            if n is not None:
                self.table.item(i, 3).setText(f.money(n))

    def clear_selected(self):
        for i in self.selected():
            self.table.item(i, 3).setText("")

    def eventFilter(self, watched, e):
        if watched is self.table and e.type() == QEvent.Type.KeyPress:
            t = self.table
            row = t.currentRow()
            if e.matches(QKeySequence.StandardKey.Paste):
                lines = QApplication.clipboard().text().splitlines()
                indices = [i for i in range(max(row, 0), len(self.rows)) if not t.isRowHidden(i)]
                try:
                    f.check(len(lines) <= len(indices), "粘贴超出可见项目数")
                    values = [f.money(f.cents(x)) if x.strip() else "" for x in lines]
                    for i, value in zip(indices, values, strict=False):
                        t.item(i, 3).setText(value)
                except ValueError as exc:
                    QMessageBox.warning(self, "请粘贴一列金额", str(exc))
                return True
            if e.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
                next_i = next((i for i in range(row + 1, len(self.rows)) if not t.isRowHidden(i)), None)
                if next_i is not None:
                    t.setCurrentCell(next_i, 3)
                    t.editItem(t.item(next_i, 3))
                return True
        return super().eventFilter(watched, e)

    def template(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "保存盘点模板", f"盘点模板-{self.d}.xlsx", "Excel (*.xlsx)"
        )
        if path:
            try:
                exchange.to_file(
                    self.page.host.root, path, lambda temp: excel.template(temp, self.state, self.d)
                )
            except (OSError, ValueError) as e:
                QMessageBox.warning(self, "无法生成，请核对日期或另存", str(e))

    def read(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入盘点模板", "", "Excel (*.xlsx)")
        if path:
            try:
                values = excel.read(path, self.state, self.d)
                lines = []
                for i, r in enumerate(self.rows):
                    if r["id"] in values:
                        value = values[r["id"]]
                        before = self.table.item(i, 3).text() or self.table.item(i, 1).text()
                        after = "待确认" if value is None else f.money(value)
                        lines.append(
                            f"{r['member']} · {excel.account(r)} · {r['name']}    {before} → {after}"
                        )
                if verify(self, f"通过校验 · {len(lines)} 行", "\n".join(lines), "仅填入草稿"):
                    for i, r in enumerate(self.rows):
                        if r["id"] in values:
                            value = values[r["id"]]
                            self.table.item(i, 3).setText("" if value is None else f.money(value))
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                BadZipFile,
                ParseError,
                InvalidFileException,
            ) as e:
                QMessageBox.warning(self, "未导入，请检查模板", str(e))

    def save_draft(self):
        self.submit(False)

    def complete(self):
        self.submit(True)

    def submit(self, finish):
        try:
            cmd = {
                "op": "snapshot" if finish else "draft",
                "date": self.d,
                "values": self.values(),
                "reason": self.reason.text().strip(),
                "carry": True,
                "partial": True,
            }
            result = preview(self.state, cmd)
            if finish:
                snap = result["finance"]["snapshots"][-1]
                text = [
                    f"{self.d}   第 {snap['version']} 版",
                    f"金融资产 {f.money(snap['assets'])}   负债 {f.money(snap['debts'])}   净额 {f.money(snap['net'])}",
                    f"应收 {f.money(snap['receivable'])}   应付 {f.money(snap['payable'])}",
                ]
                partial = snap["net"] is None
                if partial:
                    text.append(
                        f"部分盘点，不计入净额趋势。已知资产 {f.money(snap['known_assets'])}，已知负债 {f.money(snap['known_debts'])}"
                    )
                for status in ("已更新", "确认未变", "沿用"):
                    text.append("\n" + status)
                    for r in snap["rows"]:
                        if r["status"] == status:
                            text.append(
                                f"{r['member']} · {excel.account(r)} · {r['name']}    {f.money(r['previous'])} → {f.money(r['amount'])}    {r['date']}"
                            )
                for r in snap["loans"]:
                    text.append(f"{r['side']} · {r['name']}   {r['source']}    {f.money(r['amount'])}")
                later = [
                    s["date"] for s in f.snapshots(result) if s["date"] > self.d and f.stale(result, s)
                ]
                if later:
                    text.append("后续快照有差异，请复核 " + "、".join(later))
                caption = (f"沿用 {snap['carry']} 项并" if snap["carry"] else "") + (
                    "完成部分盘点" if partial else "完成盘点"
                )
                if not verify(self, "确认盘点结果", "\n".join(text), caption):
                    return
            if hasattr(self.page.host, "submit_form"):
                self.page.host.submit_form(self, "finance", cmd)
            else:
                self.page.host.commit("finance", cmd)
                self.accept()
        except ValueError as e:
            QMessageBox.warning(self, "请核对盘点", str(e))

    def reject(self):
        if self.dirty:
            buttons = QMessageBox.StandardButton
            result = QMessageBox.question(
                self, "未保存的盘点", "保存草稿后退出？", buttons.Save | buttons.Discard | buttons.Cancel
            )
            if result == buttons.Save:
                self.save_draft()
                return
            if result != buttons.Discard:
                return
        super().reject()
