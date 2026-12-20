"""Small modal decisions. They never write into the data folder themselves."""

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .archive import versions
from .identity import _full
from .model import GROUPS


def apply_theme(app):
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet("""
    QWidget {color: #193339; font-family: 'Microsoft YaHei UI'; font-size: 14px;}
    QMainWindow, QDialog, QWidget#canvas {background: #f5f7f8;}
    QLabel, QCheckBox {background:transparent;}
    QToolTip {background:white; color:#233a40; padding:5px;border:1px solid #dae5e5;}
    QLabel#title {font-size:25px; font-weight:700; color:#102f36;}
    QLabel#section {font-size:17px; font-weight:600; color:#173b42;}
    QLabel#hint {color:#556d74;font-size:13px;}
    QLabel#warning {background:#fff1d9; color:#87480d; padding:9px; border-radius:6px;}
    QWidget#panel {background:white; border:1px solid #dce6e7; border-radius:12px;}
    QPushButton {background:white; color:#224850; border:1px solid #cbdada;
        border-radius:7px; padding:8px 14px; min-height:19px; font-weight:500;}
    QPushButton:hover {background:#e7f2f1; border-color:#86bdb9;}
    QPushButton:pressed {background:#d0eae8;}
    QPushButton:focus {border-color:#148578;}
    QPushButton#primary {background:#0a7168; color:white; border-color:#0a7168; font-weight:600;}
    QPushButton#primary:hover {background:#085d56;}
    QPushButton#link {background:transparent; color:#036e65; border:none; padding:4px 6px;}
    QPushButton#link:hover {background:#ddf2ef;}
    QPushButton:disabled,QPushButton#primary:disabled,QPushButton#link:disabled {color:#839698;background:#e5ebeb;border-color:#e5ebeb;}
    QComboBox,QLineEdit,QTextEdit,QPlainTextEdit {background:white; border:1px solid #c8d8da; selection-background-color:#0b7168; selection-color:white; padding:7px; border-radius:5px;}
    QComboBox:focus,QLineEdit:focus {border-color:#0a7168;}
    QComboBox QLineEdit {padding:0;border:none;}
    QComboBox QAbstractItemView {background:white; selection-background-color:#dbf0ef; selection-color:#123739;}
    QCheckBox {spacing:7px;}
    QCheckBox::indicator {width:14px; height:14px; border:1px solid #718f97; border-radius:4px; background:#ffffff;}
    QCheckBox::indicator:checked {background:#087568; border:3px solid #9ed5cf; width:10px; height:10px;}
    QCheckBox::indicator:disabled {border-color:#dae2e4; background:#e6eced;}
    QCheckBox:disabled {color:#7c8c93;}
    QComboBox::drop-down {width:22px; border:0px;}
    QTableWidget,QTableView,QListWidget {background:white; alternate-background-color:#f6f9fa; border:1px solid #dce5e7; border-radius:7px;gridline-color:#edf1f2;selection-background-color:#dbf0ef;selection-color:#103938;}
    QHeaderView::section {background:#eaf1f3;color:#3b5d64;border:none;border-bottom:1px solid #dfe9ea;padding:8px 6px; font-size:13px;}
    QProgressBar {background:#dbe5e6; border:none; border-radius:3px; text-align:center;}
    QProgressBar::chunk {background:#14877b;border-radius:3px;}
    QScrollArea {background:transparent; border:none;}
    QMenu {background:white;border:1px solid #dce5e7;padding:5px;}
    QMenu::item {padding:7px 18px;}
    QMenu::item:selected {background:#dcf3ef;}
    """)


def label(text, style=""):
    out = QLabel()
    out.setTextFormat(Qt.TextFormat.PlainText)
    out.setText(str(text))
    if style:
        out.setObjectName(style)
    return out


def button(text, style=""):
    btn = QPushButton(text)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if style:
        btn.setObjectName(style)
    btn.setAutoDefault(False)
    return btn


def open_path(path, parent=None):
    path = Path(path).resolve()
    if not path.exists():
        QMessageBox.warning(parent, "未找到文件", "文件不存在，请重新整理或检查数据目录。")
        return False
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
        return False
    return True


def body(dialog, title, desc):
    dialog.setWindowTitle(title)
    v = QVBoxLayout(dialog)
    v.setContentsMargins(24, 24, 24, 24)
    v.setSpacing(15)
    v.addWidget(label(title, "section"))
    sub = label(desc, "hint")
    sub.setWordWrap(True)
    v.addWidget(sub)
    return v


def controls(layout, dialog, caption):
    row = QHBoxLayout()
    row.addStretch()
    cancel = button("取消")
    cancel.clicked.connect(dialog.reject)
    row.addWidget(cancel)
    save = button(caption, "primary")
    save.clicked.connect(dialog.accept)
    save.setDefault(True)
    row.addWidget(save)
    layout.addLayout(row)
    return save


class BindingDialog(QDialog):
    def __init__(self, bill, config, names, current=None, parent=None):
        super().__init__(parent)
        self.bill = bill
        self.setMinimumWidth(478)
        self.cfg = config
        self.current = current
        self.nickname = bill.platform == "微信" and bool(bill.label)
        self.masked = bill.platform == "支付宝" and not _full(bill.account)
        v = body(
            self, "确认账单归属", f"{bill.path.name}   /   {bill.platform}   /   {bill.label or '无昵称'}"
        )
        source = label(
            f"{bill.start or '起点未知'}  至  {bill.end or '终点未知'}\n共 {len(bill.rows):,} 笔    导出时间 {bill.exported or '未知'}",
            "hint",
        )
        source.setWordWrap(True)
        v.addWidget(source)
        f = QFormLayout()
        f.setSpacing(12)
        self.member = QComboBox()
        self.member.setEditable(True)
        self.member.addItems(list(dict.fromkeys(names)))
        self.member.setCurrentText(current[0] if current else "")
        self.member.lineEdit().setPlaceholderText("选择成员，或输入新成员姓名")
        f.addRow("所属成员", self.member)
        self.account = QComboBox()
        f.addRow("平台账户", self.account)
        self.remember = QComboBox()
        self.remember.addItem("仅本文件", False)
        self.remember.addItem("记住昵称（若同名，今后逐份确认）", True)
        self.remember.addItem("更新默认成员（仅影响未来文件）", "replace")
        if self.nickname:
            f.addRow("下次导入", self.remember)
        if self.nickname:
            self.remember.setCurrentIndex(self.remember.findData(current[2]) if current else 1)
        self.batch = QCheckBox("同时用于本批相同昵称的文件")
        v.addLayout(f)
        if self.nickname:
            v.addWidget(self.batch)
        self.save_button = controls(v, self, "确认归属")
        self.member.currentTextChanged.connect(self.fill)
        self.account.currentIndexChanged.connect(self.validate)
        self.fill()
        if current and current[1]:
            i = self.account.findData(current[1])
            if i >= 0:
                self.account.setCurrentIndex(i)

    def fill(self):
        name = self.member.currentText().strip()
        self.account.clear()
        accounts = [
            a
            for m in self.cfg["成员"]
            if m["姓名"] == name
            for a in m.get("账户", [])
            if a["平台"] == self.bill.platform
        ]
        if self.masked or len(accounts) > 1:
            self.account.addItem("请选择账户", None)
        elif not accounts:
            self.account.addItem("自动建立账户", "")
        for a in accounts:
            suffix = str(a.get("账号", ""))[-4:]
            title = " / ".join(a.get("昵称", [])) or ("尾号 " + suffix if suffix else "已绑定")
            self.account.addItem(title + "   " + a["编号"][:8], a["编号"])
        if self.masked:
            self.account.addItem("本批相同脱敏账号归为同一账户", "=")
        if accounts or self.masked:
            self.account.addItem("新建独立账户", "+")
        if self.nickname and self.current and self.current[0] and self.current[0] != name:
            self.remember.setCurrentIndex(0)
        self.validate()

    def validate(self):
        self.save_button.setEnabled(
            self.member.currentText().strip() not in ("", "全家", "未标明")
            and self.account.currentData() is not None
        )

    def binding(self):
        return (
            self.member.currentText().strip(),
            self.account.currentData(),
            self.remember.currentData() if self.nickname else False,
        )


class PendingDialog(QDialog):
    """Result command is executed by the parent worker after closing Excel."""

    def __init__(self, state, root, parent=None, ledger=None):
        super().__init__(parent)
        self.ledger = ledger
        self.setMinimumWidth(660)
        self.command = None
        self.tokens = versions(state)
        self.opened = dict(state.get("opened", {}))
        self.checks = {}
        v = body(
            self,
            "确认归档进度",
            "请在飞书处理完所选组的全部记录，再确认。只完成了一部分可锁定该组，保留本版清单。确认只更新本地标记。",
        )
        grid = QGridLayout()
        grid.setSpacing(10)
        for i, g in enumerate(GROUPS):
            items = state["pending"][g]
            locked = g in state.get("locked", {})
            cb = QCheckBox(g)
            available = bool(items) and g not in state.get("stale", [])
            cb.setEnabled(available and (self.ledger is None or self.opened.get(g) == self.tokens[g]))
            cb.toggled.connect(self.toggle)
            self.checks[g] = cb
            grid.addWidget(cb, i, 0)
            amount = sum((x or state["archived"][k])[4] for k, x in items.items())
            desc = "无待办" if not items else f"{len(items)} 笔   ¥ {amount / 100:,.2f}"
            if g == "旧账更正" and items:
                desc = f"{len(items)} 笔   涉及 ¥ {amount / 100:,.2f}"
            grid.addWidget(label(desc), i, 1)
            grid.addWidget(label(self.tokens[g][:8] if items else "", "hint"), i, 2)
            op = button("继续原版" if locked else "打开", "link")
            op.setEnabled(available)
            op.clicked.connect(lambda _, g=g: self.open_group(root, g))
            grid.addWidget(op, i, 3)
            lock = button("取消锁定" if locked else "锁定本版")
            lock.setEnabled(available)
            lock.clicked.connect(lambda _, g=g, l=locked: self.change(g, l))
            grid.addWidget(lock, i, 4)
        v.addLayout(grid)
        stale = [g for g in GROUPS if self.stale(g)]
        if stale:
            warning = label(
                "、".join(stale) + "已变化。已粘贴过旧版时请先「找回旧版」，未粘贴才打开新版。",
                "warning",
            )
            warning.setWordWrap(True)
            v.addWidget(warning)
            for g in stale:
                self.checks[g].setEnabled(False)
        tip = label("先点「打开」核对清单，处理整组后关闭文件再勾选。撤销只影响本地记录。", "hint")
        v.addWidget(tip)
        footer = QHBoxLayout()
        previous = button("找回旧版", "link")
        previous.clicked.connect(lambda: self.pick_older(root))
        footer.addWidget(previous)
        undo = button("撤销上次确认", "link")
        undo.setEnabled(bool(state.get("undo")))
        last = state.get("undo") or {}
        undo.clicked.connect(
            lambda: self.finish(
                "undo",
                (last.get("confirmation_id", ""),),
                f"已核对飞书，撤销 {last.get('time', '')} 对「{'、'.join(last.get('versions', {}))}」的本地确认？",
            )
        )
        footer.addWidget(undo)
        footer.addStretch()
        close = button("关闭")
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        self.submit = button("确认所选组已归档", "primary")
        self.submit.setEnabled(False)
        self.submit.clicked.connect(self.send)
        footer.addWidget(self.submit)
        v.addLayout(footer)

    def stale(self, group):
        return self.opened.get(group, self.tokens[group]) != self.tokens[group]

    def open_group(self, root, group):
        from .base import BaseLedger

        if (
            self.stale(group)
            and QMessageBox.question(
                self,
                "核对版本",
                f"上次打开的是 {self.opened[group][:8]}。如果已经粘贴，请取消并找回旧版。确定尚未使用旧版，继续打开新版？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            if self.ledger is None:
                path = BaseLedger(root).note_opened(group, self.tokens[group], self.opened.get(group))
            else:
                path = self.ledger._check_file(self.ledger.state(), group, self.tokens[group])
            if open_path(path, self):
                if self.ledger is not None:
                    self.ledger.note_opened(group, self.tokens[group], self.opened.get(group))
                self.opened[group] = self.tokens[group]
                self.checks[group].setEnabled(True)
        except (ValueError, RuntimeError, OSError) as error:
            QMessageBox.warning(self, "无法打开清单", str(error))

    def pick_older(self, root):
        from PySide6.QtWidgets import QInputDialog

        from .base import BaseLedger

        try:
            options = (self.ledger or BaseLedger(root)).prior_groups()
            if not options:
                QMessageBox.information(self, "找回旧版", "没有可恢复且未被后续确认覆盖的旧版清单。")
                return
            labels = [desc for _, desc in options]
            chosen, ok = QInputDialog.getItem(
                self, "找回旧版", "选择之前打开过、尚未确认的清单", labels, 0, False
            )
            if ok:
                self.finish(
                    "restore_group",
                    (options[labels.index(chosen)][0],),
                    "锁定此版本以核对曾经粘贴的内容？确认后程序会重新计算剩余差异。",
                )
        except (ValueError, KeyError, OSError, RuntimeError, TypeError) as exc:
            QMessageBox.warning(self, "无法读取旧版", str(exc))

    def change(self, g, locked):
        self.finish(
            "lock_group",
            (g, self.tokens[g], not locked),
            "已撤回本组未完成的外部操作，改用最新清单？"
            if locked
            else f"锁定「{g}」当前版本？完成整组后再确认，期间的变化会保留到下一版。",
        )

    def toggle(self):
        self.submit.setEnabled(any(c.isChecked() for c in self.checks.values()))

    def send(self):
        selected = {g: self.tokens[g] for g, c in self.checks.items() if c.isChecked()}
        self.finish(
            "confirm",
            (selected,),
            "确认已经完整处理以下清单？\n" + "\n".join(g + "   " + t[:8] for g, t in selected.items()),
        )

    def finish(self, op, args, msg):
        if (
            QMessageBox.question(
                self,
                "确认操作",
                msg,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.command = (op, args)
            self.accept()


def repair_manual(error, parent=None):
    if not error.missing and not error.conflicts:
        return None
    d = QDialog(parent)
    d.resize(820, 490)
    v = body(d, "核对手工账单", str(error))
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    box = QWidget()
    form = QFormLayout(box)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    items = {}
    required = []

    def describe(val):
        return f"{val[1]}  {val[5]}  {val[2]}  {val[3]}  {val[4] / 100:,.2f} 元  {val[0]}"

    def choice(key, text):
        cb = QComboBox()
        cb.addItem("暂不处理", None)
        items[key] = cb
        title = label(text)
        title.setWordWrap(True)
        form.addRow(title, cb)
        return cb

    for key, (old, rows) in error.conflicts.items():
        prior = label("上次记录  " + describe(old) if old else f"未知编号  {key}", "warning")
        prior.setWordWrap(True)
        form.addRow(prior)
        group = []
        for n, val in rows.items():
            cb = choice(f"行{n}", f"第 {n} 行  " + (describe(val) if val else "空行"))
            if not val:
                cb.addItem("清除空行编号", "清除")
            else:
                if old:
                    cb.addItem("保留原编号", "保留")
                    group.append(cb)
                cb.addItem("确认为独立新账", "新增")
        if group:
            required.append(group)
    for key, val in error.missing.items():
        cb = choice(key, "上次记录  " + describe(val))
        cb.addItem("恢复上次记录", "恢复")
        cb.addItem("确认删除", "删除")
        for n, r in error.unbound.items():
            cb.addItem(f"关联第 {n} 行  {describe(r)}", n)
    scroll.setWidget(box)
    v.addWidget(scroll)
    save = controls(v, d, "应用并重新检查")
    save.setEnabled(False)

    def validate():
        values = [cb.currentData() for cb in items.values()]
        claimed = [v for v in values if isinstance(v, int)]
        save.setEnabled(
            None not in values
            and len(set(claimed)) == len(claimed)
            and all(sum(c.currentData() == "保留" for c in group) == 1 for group in required)
        )

    for cb in items.values():
        cb.currentIndexChanged.connect(validate)
    return {k: c.currentData() for k, c in items.items()} if d.exec() else None


class ReviewDialog(QDialog):
    def __init__(self, options, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem

        self.resize(950, 585)
        self.keys = list(options)
        v = body(
            self,
            "确认历史漏记",
            "仅勾选确实没有记过的流水。勾选后会将「确认是另一笔」写入配置并重新整理。与旧账相同、需要关联的交易请按待核对表处理。",
        )
        t = self.table = QTableWidget(len(options), 7)
        t.setHorizontalHeaderLabels(["补记", "日期", "成员", "收支", "原金额", "明细", "历史候选"])
        t.verticalHeader().hide()
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setAlternatingRowColors(True)
        t.setShowGrid(False)
        for j, w in enumerate((55, 152, 78, 60, 96, 240, 180)):
            t.setColumnWidth(j, w)
        t.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        for i, x in enumerate(options.values()):
            cb = QTableWidgetItem()
            cb.setCheckState(Qt.CheckState.Unchecked)
            t.setItem(i, 0, cb)
            for j, val in enumerate(
                [x["日期"][:16], x["成员"], x["收支"], f"{x['金额'] / 100:,.2f}", x["内容"], x["候选"]], 1
            ):
                it = QTableWidgetItem(val)
                it.setToolTip(val)
                t.setItem(i, j, it)
        v.addWidget(t)
        self.info = label("选择一行查看内容和旧账候选。", "hint")
        self.info.setWordWrap(True)
        self.info.setMaximumHeight(95)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(self.info)
        self.submit = controls(v, self, "确认补记并重算")
        self.submit.setEnabled(False)
        t.itemChanged.connect(self.count)
        t.currentCellChanged.connect(self.show_info)

    def count(self):
        n = len(self.selected())
        self.submit.setEnabled(n > 0)
        self.submit.setText(f"确认补记 {n} 笔并重算")

    def show_info(self, row, *args):
        if row >= 0:
            self.info.setText(self.table.item(row, 5).text() + "\n" + self.table.item(row, 6).text())

    def selected(self):
        return [
            k
            for i, k in enumerate(self.keys)
            if self.table.item(i, 0).checkState() == Qt.CheckState.Checked
        ]
