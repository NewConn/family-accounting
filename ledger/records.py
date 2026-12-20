"""Formal entries and decisions. Only the host commits the user's accepted changes."""

from collections import defaultdict
from html import escape

from PySide6.QtCore import QDate, QDateTime, QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDateTimeEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .dialogs import body, button, controls, label
from .model import CATEGORIES, HEAD, money
from .portable import validated


def yuan(cents):
    return f"{'-' if cents < 0 else ''}{abs(cents) // 100:,}.{abs(cents) % 100:02d}"


def totals(rows):
    sums = {"收入": 0, "支出": 0}
    for v in rows:
        sums[v[2]] += v[4]
    return f"收入  {yuan(sums['收入'])}     支出  {yuan(sums['支出'])}     结余  {yuan(sums['收入'] - sums['支出'])}"


def combo(items, editable=False):
    box = QComboBox()
    box.setEditable(editable)
    box.addItems(list(items))
    box.setCurrentIndex(-1)
    box.setMinimumContentsLength(6)
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    return box


def choices(state, side):
    if state.get("version") == 3:
        from .rules import names

        return names(state, side)
    return CATEGORIES[side]


def member_box(s):
    names = {m["姓名"] for m in s["config"]["成员"]} | {v[5] for v in s["entries"].values()}
    box = combo(sorted(names - {"未标明"}), True)
    box.lineEdit().setPlaceholderText("选择成员，或输入姓名")
    return box


def date_edit(widget, fmt):
    widget.setCalendarPopup(True)
    widget.setDisplayFormat(fmt)
    widget.setMinimumDate(QDate(1900, 1, 1))
    widget.setStyleSheet(
        "QAbstractSpinBox {background:white; border:1px solid #c8d8da; padding:7px; border-radius:5px;}"
    )
    return widget


def refund_facts(c):
    delta = "新增退款" if c["new"] >= 0 else "退款减少"
    return (
        f"平台原额  {yuan(c['original'])}     {delta}  {yuan(abs(c['new']))}     累计已退  {yuan(c['refunded'])}\n"
        f"当前记账  {yuan(c['current'])}     平台净额  {yuan(c['net'])}    （元）"
    )


class EntryDialog(QDialog):
    def __init__(self, s, key=None, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(500)
        self.book = s
        old = self.original = s["entries"].get(key)
        v = body(self, "编辑流水" if old else "新增流水", "保存后更新本地账本，已导出的 Excel 保持原样。")
        f = QFormLayout()
        self.desc = QLineEdit()
        self.when = date_edit(QDateTimeEdit(), "yyyy-MM-dd HH:mm:ss")
        self.when.setDateTime(QDateTime.currentDateTime())
        self.side = combo(CATEGORIES)
        self.category = combo([])
        self.amount = QLineEdit()
        self.amount.setPlaceholderText("元，最多两位小数")
        self.member = member_box(s)
        for h, w in zip(HEAD, (self.desc, self.when, self.side, self.category, self.amount, self.member)):
            f.addRow(h, w)
        v.addLayout(f)
        self.side.currentTextChanged.connect(self.fill_categories)
        self.side.setCurrentText(old[2] if old else "支出")
        if old:
            self.desc.setText(old[0])
            self.when.setDateTime(QDateTime.fromString(old[1], "yyyy-MM-dd HH:mm:ss"))
            self.category.setCurrentText(old[3])
            self.amount.setText(yuan(old[4]))
            self.member.setCurrentText(old[5])
        self.confirm = QCheckBox("按此金额完成核对")
        if key in s["conflicts"]:
            v.addWidget(label(refund_facts(s["conflicts"][key]), "warning"))
            v.addWidget(self.confirm)
            v.addWidget(label("未勾选时，新金额计入总账，仍需核对退款。", "hint"))
        self.also = QCheckBox("同时创建自动分类规则")
        if key and s.get("version") == 3:
            v.addWidget(self.also)
            self.also.toggled.connect(self.validate)
        self.note = label("", "hint")
        v.addWidget(self.note)
        self.save = controls(v, self, "保存")
        self.original = old
        for w in (self.desc, self.amount):
            w.textChanged.connect(self.validate)
        for w in (self.member, self.category):
            w.currentTextChanged.connect(self.validate)
        self.when.dateTimeChanged.connect(self.validate)
        self.validate()

    def fill_categories(self, side):
        self.category.clear()
        available = choices(self.book, side)
        if self.original and self.original[2] == side and self.original[3] not in available:
            available = [*available, self.original[3]]
        self.category.addItems(available)
        self.category.setCurrentIndex(-1)
        self.category.setPlaceholderText("请选择分类")

    def values(self):
        if self.book.get("version") == 3:
            from .rules import scope

            with scope(self.book):
                return self._values()
        return self._values()

    def _values(self):
        return validated(
            [
                self.desc.text(),
                self.when.dateTime().toString("yyyy-MM-dd HH:mm:ss"),
                self.side.currentText(),
                self.category.currentText(),
                money(self.amount.text()),
                self.member.currentText(),
            ]
        )

    def validate(self):
        changed = False
        try:
            values = self.values()
            if values[5] == "未标明" and (not self.original or self.original[5] != "未标明"):
                raise ValueError("请填写实际成员。")
            changed = bool(self.original and values[4] != self.original[4])
            self.save.setEnabled(self.original != values or self.also.isChecked())
            self.note.clear()
        except ValueError as error:
            self.save.setEnabled(False)
            self.note.setText(str(error) if self.amount.text() else "请填写全部六项。")
        self.confirm.setEnabled(changed)
        if not changed:
            self.confirm.setChecked(False)


class RefundDialog(QDialog):
    def __init__(self, s, key, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(545)
        self.modern = s.get("version") == 3
        self.excluded = key in s.get("omitted", {})
        self.row = s["omitted"][key] if self.excluded else s["entries"][key]
        self.c = s["conflicts"][key]
        self.archived = s["archived"].get(key)
        v = body(self, "手改金额后收到退款", f"{self.row[1][:16]}    {self.row[5]}    {self.row[0]}")
        v.addWidget(label(refund_facts(self.c), "warning"))
        v.addWidget(
            label(
                "恢复待确认，当前未计入总账。" if self.excluded else "现值已计入总账，暂缓增量导出。",
                "hint",
            )
        )
        self.keep = QRadioButton(f"保留当前金额  {yuan(self.c['current'])} 元")
        self.platform = QRadioButton(f"采用平台净额  {yuan(self.c['net'])} 元，后续退款自动对冲")
        self.custom = QRadioButton("自定最终金额")
        self.amount = QLineEdit()
        self.amount.setPlaceholderText("请输入大于零的金额（元）")
        v.addWidget(self.keep)
        v.addWidget(self.platform)
        row = QHBoxLayout()
        row.addWidget(self.custom)
        row.addWidget(self.amount)
        v.addLayout(row)
        self.preview = label("", "section")
        self.preview.setWordWrap(True)
        v.addWidget(self.preview)
        if s["locked"] and not self.modern:
            v.addWidget(label("已锁定清单保持原样，确认旧版后按实际归档值重算差异。", "hint"))
        buttons = QHBoxLayout()
        later = button("稍后处理")
        later.clicked.connect(self.reject)
        self.save = button("确认核对", "primary")
        self.save.clicked.connect(self.accept)
        buttons.addStretch()
        buttons.addWidget(later)
        buttons.addWidget(self.save)
        v.addLayout(buttons)
        self.amount.textChanged.connect(self.refresh)
        for b in (self.keep, self.platform, self.custom):
            b.toggled.connect(self.refresh)
        self.refresh()

    def result_values(self):
        if self.keep.isChecked():
            return "keep", None
        if self.platform.isChecked():
            return "platform", None
        if self.custom.isChecked() and (value := money(self.amount.text())) > 0:
            return "custom", value
        raise ValueError("请选择处理方式或输入有效金额")

    def refresh(self):
        self.amount.setEnabled(self.custom.isChecked())
        try:
            choice, custom = self.result_values()
        except ValueError:
            self.save.setEnabled(False)
            self.preview.setText("选择处理方式后预览总账变动。")
            return
        self.save.setEnabled(True)
        final = {"keep": self.c["current"], "platform": self.c["net"], "custom": custom}[choice]
        diff = final - (0 if self.excluded else self.row[4])
        change = "不变" if not diff else f"{'增加' if diff > 0 else '减少'} {yuan(abs(diff))} 元"
        value = [*self.row[:4], final, self.row[5]] if final else None
        if value == self.archived:
            archive = "无变动"
        elif not self.archived:
            archive = f"追加 {yuan(final)} 元"
        elif not final:
            archive = f"移除已归档的 {yuan(self.archived[4])} 元"
        else:
            archive = f"更正 {yuan(self.archived[4])} → {yuan(final)} 元"
        summary = f"{yuan(final)} 元" if final else "全额对冲，从汇总移除"
        self.preview.setText(
            f"总账  {summary}，{self.row[2]}{change}" + ("" if self.modern else f"\n归档  {archive}")
        )


def describe(v):
    if not v:
        return "无"
    return "    ".join([*v[:4], yuan(v[4]) + " 元", v[5]])


def provenance(s, key, details):
    lines = ["当前记录", describe(s["entries"][key])]
    if s.get("version") == 3:
        from .rules import reason

        lines.extend(["", "分类依据  " + reason(s, key)])
        if key in s.get("excluded", {}):
            lines.append("不计收支  " + s["excluded"][key]["reason"])
        for d in details:
            if d["处理结果"] == "代付镜像":
                payer = s["files"].get(d.get("文件摘要"), {}).get("成员", "")
                if payer:
                    lines.append(f"家庭代付    付款人 {payer}")
    lines.extend(["", "原始凭证"])
    for d in details:
        path = s["files"].get(d.get("文件摘要"), {}).get("归档路径", "程序录入")
        lines.append(f"{path}    {d.get('表名', '')} 第 {d.get('行号', '')} 行")
        for h in (
            "平台",
            "原始时间",
            "原方向",
            "对方",
            "说明",
            "原金额",
            "订单标识",
            "商户单号",
            "支付方式",
            "备注",
            "累计退款",
            "规则编号",
            "处理结果",
            "原因",
        ):
            if d.get(h) not in ("", None):
                value = yuan(d[h]) + " 元" if h in ("原金额", "累计退款") else d[h]
                lines.append(f"{h}    {value}")
        lines.append("")
    lines.append("操作日志")
    for log in reversed(s["journal"]):
        record = log.get("record", {})
        if isinstance(record, dict):
            record = record.get("撤销", record)
        archived = isinstance(record, dict) and any(
            key in group for group in record.get("values", {}).values()
        )
        if key not in log.get("keys", []) and not archived:
            continue
        lines.append(f"{log['time'].replace('T', ' ')}    {log['kind']}    {log['id']}")
        for field, caption in (("before", "变更前"), ("after", "变更后")):
            if key in log.get(field, {}):
                lines.append(f"{caption}    {describe(log[field][key])}")
    return "\n".join(lines)


class Records(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.keys = []
        self.visible = []
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 24, 24, 24)
        v.setSpacing(14)
        self.title_row = title = QHBoxLayout()
        title.addWidget(label("全部流水", "title"))
        title.addStretch()
        self.export = button("导出 Excel")
        self.export.clicked.connect(host.export_dialog)
        title.addWidget(self.export)
        new = button("新增流水", "primary")
        new.clicked.connect(self.new_entry)
        title.addWidget(new)
        v.addLayout(title)
        filters = QHBoxLayout()
        filters.setSpacing(8)
        self.start, self.end = QDateEdit(), QDateEdit()
        for widget, text in ((self.start, "起始日期"), (self.end, "结束日期")):
            date_edit(widget, "yyyy-MM-dd")
            widget.setFixedWidth(138)
            widget.setMinimumDate(QDate(1899, 12, 31))
            widget.setSpecialValueText(text)
            widget.setDate(widget.minimumDate())
            widget.setAccessibleName(text)
            widget.dateChanged.connect(self.filter_rows)
            filters.addWidget(widget)
        self.side, self.category, self.member, self.source = self.boxes = [combo([]) for _ in range(4)]
        for box in self.boxes:
            box.setMinimumContentsLength(3)
            box.currentIndexChanged.connect(self.filter_rows)
            filters.addWidget(box, 1)
        reset = button("重置", "link")
        reset.clicked.connect(self.reset_filters)
        filters.addWidget(reset)
        v.addLayout(filters)
        overview = QHBoxLayout()
        self.totals = label("")
        overview.addWidget(self.totals, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索简述或单号")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_rows)
        overview.addWidget(self.search)
        v.addLayout(overview)
        self.table = t = QTableWidget(0, 8)
        t.setHorizontalHeaderLabels(["选", *HEAD, "状态"])
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(37)
        t.setShowGrid(False)
        t.setWordWrap(False)
        t.setAlternatingRowColors(True)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for j, size in enumerate((40, 180, 150, 60, 90, 112, 89, 74)):
            t.setColumnWidth(j, size)
        t.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        t.itemSelectionChanged.connect(self.selection)
        t.cellDoubleClicked.connect(self.open_row)
        t.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        t.customContextMenuRequested.connect(self.menu)
        v.addWidget(t, 1)
        footer = QHBoxLayout()
        self.all = QCheckBox("全选")
        self.all.clicked.connect(self.select_all)
        footer.addWidget(self.all)
        self.count = label("已选 0 笔")
        footer.addWidget(self.count)
        footer.addStretch()
        footer.addWidget(label("双击编辑，右键查看凭证和日志", "hint"))
        self.actions = []
        for text, slot in (
            ("改分类", lambda: self.batch(3)),
            ("改成员", lambda: self.batch(5)),
            ("删除", self.delete),
        ):
            btn = button(text)
            btn.clicked.connect(slot)
            btn.setEnabled(False)
            self.actions.append(btn)
            footer.addWidget(btn)
        v.addLayout(footer)

    def order(self, entries):
        return sorted(entries, key=lambda k: (entries[k][1], k), reverse=True)

    def accepts(self, key, row):
        return True

    def reload(self, state):
        switch = not hasattr(self, "state") or self.state["book_id"] != state["book_id"]
        self.state = state
        entries = state["entries"]
        self.keys = self.order(entries)
        self.details = defaultdict(list)
        for d in state["details"]:
            self.details[d["事件编号"]].append(d)
        self.sources = {k: {d["平台"] for d in self.details[k]} for k in self.keys}
        self.terms = {
            k: " ".join(
                [
                    entries[k][0],
                    *(
                        str(d.get(h, ""))
                        for d in self.details[k]
                        for h in ("订单标识", "商户单号", "对方", "备注", "说明")
                    ),
                ]
            ).casefold()
            for k in self.keys
        }
        for box, name, items in zip(
            self.boxes,
            ("收支", "分类", "成员", "来源"),
            (
                CATEGORIES,
                sorted({v[3] for v in entries.values()}),
                sorted({v[5] for v in entries.values()}),
                sorted({d["平台"] for d in state["details"]}),
            ),
        ):
            with QSignalBlocker(box):
                previous = box.currentData()
                box.clear()
                box.addItem("全部" + name, None)
                for item in items:
                    box.addItem(item, item)
                if not switch and previous and previous not in items:
                    # Editing the last match should leave an empty result, not widen an export.
                    box.addItem(previous, previous)
                box.setCurrentIndex(max(0, box.findData(previous)))
        held = set(state["held"]) | state["conflicts"].keys()
        t = self.table
        with QSignalBlocker(t):
            t.setRowCount(0)
            t.setRowCount(len(self.keys))
            for i, k in enumerate(self.keys):
                desc, when, side, cat, cents, member = entries[k]
                modern = state.get("version") == 3
                status = "待核对" if k in held else ""
                amount_text = yuan(cents)
                if modern:
                    origin = state["registry"]["origins"].get(k, {})
                    status = status or (
                        "分类冲突"
                        if origin.get("conflict")
                        else "不计收支"
                        if k in state["omitted"]
                        else "已退款"
                        if any(d.get("累计退款") for d in self.details[k])
                        else ""
                    )
                    amount_text = ("+" if side == "收入" else "−") + amount_text
                for j, value in enumerate(("", desc, when[:16], side, cat, amount_text, member, status)):
                    item = QTableWidgetItem(value)
                    if j == 0:
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                        item.setCheckState(Qt.CheckState.Unchecked)
                    else:
                        item.setToolTip(escape(when if j == 2 else value))
                    if j == 5:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
                        if side == "收入":
                            item.setForeground(QColor("#087568"))
                    elif j == 4 and modern:
                        from .rules import color

                        bg = QColor(color(state, side, cat))
                        bg.setAlpha(22)
                        item.setBackground(bg)
                        item.setToolTip(escape(origin.get("reason", cat)))
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    elif j == 7:
                        item.setForeground(QColor("#975515"))
                    elif j != 1:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    t.setItem(i, j, item)
        if switch:
            self.reset_filters()
        else:
            self.filter_rows()

    def reset_filters(self):
        today = QDate.currentDate()
        for w in (self.start, self.end):
            with QSignalBlocker(w):
                w.setDate(w.minimumDate())
                w.calendarWidget().setCurrentPage(today.year(), today.month())
        for box in self.boxes:
            with QSignalBlocker(box):
                box.setCurrentIndex(0)
        with QSignalBlocker(self.search):
            self.search.clear()
        self.filter_rows()

    def filter_rows(self):
        if not hasattr(self, "state"):
            return
        lo, hi = (
            w.date().toString("yyyy-MM-dd") if w.date() != w.minimumDate() else ""
            for w in (self.start, self.end)
        )
        side, cat, member, source = (box.currentData() for box in self.boxes)
        term = self.search.text().strip().casefold()
        entries = self.state["entries"]
        self.table.clearSelection()
        self.visible = []
        for i, k in enumerate(self.keys):
            v = entries[k]
            match = (
                lo <= v[1][:10]
                and (not hi or v[1][:10] <= hi)
                and (not side or v[2] == side)
                and (not cat or v[3] == cat)
                and (not member or v[5] == member)
                and (not source or source in self.sources[k])
                and term in self.terms[k]
                and self.accepts(k, v)
            )
            self.table.setRowHidden(i, not match)
            if match:
                self.visible.append(k)
        self.selection()
        summary = totals(entries[k] for k in self.visible)
        self.totals.setText(
            f"共 {len(self.visible):,} 笔      {summary}"
            if not hi or hi >= lo
            else "结束日期不能早于起始日期。"
        )

    def visible_keys(self):
        self.sync_snapshot()
        return list(self.visible)

    def sync_snapshot(self):
        # The sidebar and overview can invoke these commands before the first page visit.
        state = getattr(self.host, "state", None)
        if state is not None and state is not getattr(self, "state", None):
            self.reload(state)

    def selected(self):
        return [
            self.keys[i.row()]
            for i in self.table.selectionModel().selectedRows()
            if not self.table.isRowHidden(i.row())
        ]

    def selection(self):
        keys = set(self.selected())
        self.all.setEnabled(bool(self.visible))
        self.all.setChecked(bool(keys) and len(keys) == len(self.visible))
        self.count.setText(f"已选 {len(keys):,} 笔")
        for btn in self.actions:
            btn.setEnabled(bool(keys))
        with QSignalBlocker(self.table):
            for i, k in enumerate(self.keys):
                self.table.item(i, 0).setCheckState(
                    Qt.CheckState.Checked if k in keys else Qt.CheckState.Unchecked
                )

    def select_all(self, checked):
        if checked:
            self.table.selectAll()
        else:
            self.table.clearSelection()

    def open_row(self, i, j):
        key = self.keys[i]
        if j == 7 and key in self.state["conflicts"]:
            self.resolve_entry(key)
        elif j:
            self.edit_entry(key)

    def menu(self, pos):
        i = self.table.rowAt(pos.y())
        if i < 0:
            return
        key = self.keys[i]
        menu = QMenu(self)
        edit = menu.addAction("编辑流水")
        evidence = menu.addAction("查看原始凭证和日志")
        resolve = menu.addAction("核对退款") if key in self.state["conflicts"] else None
        choice = menu.exec(self.table.viewport().mapToGlobal(pos))
        menu.deleteLater()
        if choice == edit:
            self.edit_entry(key)
        elif choice == evidence:
            d = QDialog(self)
            d.resize(700, 540)
            v = body(d, "原始凭证和操作日志", "事件编号  " + key)
            text = QPlainTextEdit()
            text.setReadOnly(True)
            text.setPlainText(provenance(self.state, key, self.details[key]))
            v.addWidget(text)
            d.exec()
            d.deleteLater()
        elif choice and choice == resolve:
            self.resolve_entry(key)

    def new_entry(self):
        self.sync_snapshot()
        d = EntryDialog(self.state, parent=self)
        if d.exec():
            self.host.commit("add", d.values())
        d.deleteLater()

    def edit_entry(self, key):
        self.sync_snapshot()
        d = EntryDialog(self.state, key, self)
        if d.exec():
            self.host.commit("edit", key, d.values(), confirm=d.confirm.isChecked())
        d.deleteLater()

    def resolve_entry(self, key):
        self.sync_snapshot()
        d = RefundDialog(self.state, key, self)
        if d.exec():
            self.host.commit("resolve", key, *d.result_values())
        d.deleteLater()

    def batch(self, index):
        rows = {k: list(self.state["entries"][k]) for k in self.selected()}
        d = QDialog(self)
        d.setMinimumWidth(390)
        v = body(d, "修改" + HEAD[index], f"本次将更新选中的 {len(rows)} 笔流水。")
        f = QFormLayout()
        v.addLayout(f)
        boxes = {}
        for side in sorted({r[2] for r in rows.values()} if index == 3 else {"所属成员"}):
            box = combo(choices(self.state, side)) if index == 3 else member_box(self.state)
            f.addRow(side, box)
            boxes[side] = box
        save = controls(v, d, "确认修改")
        save.setEnabled(False)

        def check():
            save.setEnabled(
                all(w.currentText().strip() not in ("", "全家", "未标明") for w in boxes.values())
            )

        for box in boxes.values():
            box.currentTextChanged.connect(check)
        if d.exec():
            for r in rows.values():
                r[index] = boxes[r[2] if index == 3 else "所属成员"].currentText().strip()
            if self.state.get("version") != 3 or self.host.ask(
                "确认批量修改", f"修改 {len(rows)} 笔的{HEAD[index]}。{totals(rows.values())}，合计不变。"
            ):
                self.host.commit("edit_many", rows)
        d.deleteLater()

    def delete(self):
        keys = self.selected()
        archived = sum(bool(self.state["archived"].get(k)) for k in keys)
        locked = sum(any(k in group for group in self.state["locked"].values()) for k in keys)
        impact = f"已归档 {archived} 笔，将生成移除更正。未归档的从待办撤下。"
        if locked:
            impact += f"其中 {locked} 笔的已锁定清单保持不变，待确认后重算。"
        if self.state.get("version") == 3:
            impact = "原始凭证会保留。请通过历史记录核对最近操作。"
        amount = totals(self.state["entries"][k] for k in keys)
        if (
            QMessageBox.question(
                self,
                "删除流水",
                f"确认删除 {len(keys)} 笔流水？\n{amount}\n{impact}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.host.commit("delete", keys)
