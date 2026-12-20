"""Small finance editors. All input is previewed in isolation before host commit."""

from uuid import uuid4

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import finance as f
from . import finance_excel as excel
from .dialogs import button, label


def action(text, callback, style=""):
    b = button(text, style)
    b.clicked.connect(lambda: callback())
    return b


def bar(layout, *widgets):
    line = QHBoxLayout()
    layout.addLayout(line)
    for w in widgets:
        if w is None:
            line.addStretch()
        else:
            line.addWidget(w)
    return line


def combo(items, editable=False):
    w = QComboBox()
    w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    w.setMinimumContentsLength(6)
    w.addItems(items)
    w.setEditable(editable)
    return w


def members(state):
    return list(
        dict.fromkeys(
            [
                f.HOME,
                *[r["姓名"] for r in state.get("config", {}).get("成员", [])],
                *state.get("finance", {}).get("members", {}),
            ]
        )
    )


def calendar(d):
    w = QDateEdit(QDate.fromString(d, "yyyy-MM-dd"))
    w.setCalendarPopup(True)
    w.setDisplayFormat("yyyy-MM-dd")
    w.setMaximumDate(QDate.currentDate())
    w.setMinimumDate(QDate(1900, 1, 1))
    return w


def verify(parent, title, text, caption="确认保存"):
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.resize(560, 380)
    layout = QVBoxLayout(dlg)
    layout.addWidget(label(title, "section"))
    lines = QPlainTextEdit()
    lines.setReadOnly(True)
    lines.setPlainText(text)
    layout.addWidget(lines)
    bar(layout, None, action("返回修改", dlg.reject), action(caption, dlg.accept, "primary"))
    return dlg.exec() == QDialog.DialogCode.Accepted


def preview(state, command):
    command.update(expected=len(state.get("finance", {}).get("log", [])), token=uuid4().hex)
    if state.get("revision"):
        command.update(book_id=state["book_id"])
    result = state.copy()
    f.apply(result, command)
    return result


def impact(state, result):
    lines = []
    for name, key in [("金融资产", "assets"), ("负债", "debts"), ("净金融资产", "net")]:
        lines.append(f"{name}    {f.money(f.totals(state)[key])} → {f.money(f.totals(result)[key])}")

    def groups(s):
        amounts = {}
        for r in f.loans(s):
            k = (r["name"], r["member"], r["side"])
            amounts[k] = amounts.get(k, 0) + r["balance"]
        return amounts

    a, b = groups(state), groups(result)
    for k in sorted(a.keys() | b.keys()):
        if a.get(k) != b.get(k):
            lines.append(f"{' · '.join(k)}    {f.money(a.get(k, 0))} → {f.money(b.get(k, 0))}")
    dates = [s["date"] for s in f.snapshots(result) if f.stale(result, s)]
    if dates:
        lines.append("以下盘点与当前记录有差异，请到盘点历史复核\n" + "、".join(dates))
    return "\n".join(lines) + "\n\n既有快照与流水保持不变。"


class Editor(QDialog):
    def __init__(self, page, title, hint, command):
        super().__init__(page)
        self.page = page
        self.state = page.host.state
        self.command = command
        self.fields = {}
        self.setWindowTitle(title)
        self.resize(490, 510)
        layout = QVBoxLayout(self)
        layout.addWidget(label(title, "section"))
        note = label(hint, "hint")
        note.setWordWrap(True)
        layout.addWidget(note)
        area = QScrollArea()
        area.setWidgetResizable(True)
        panel = QWidget()
        self.form = QFormLayout(panel)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        area.setWidget(panel)
        layout.addWidget(area)
        self.save = action("预览并保存", self.submit, "primary")
        bar(layout, None, action("取消", self.reject), self.save)

    def field(self, key, title, value="", kind="text", widget=None):
        w = widget
        if kind == "date":
            w = calendar(value or f.today())
        elif kind == "check":
            w = QCheckBox()
            w.setChecked(bool(value))
        elif w is None:
            w = QLineEdit()
            if value is not None:
                w.setText(
                    f.money(value) if kind in ("money", "optional") and type(value) is int else str(value)
                )
        elif value:
            if kind == "id":
                w.setCurrentIndex(w.findData(value))
            else:
                w.setCurrentText(value)
        self.form.addRow(title, w)
        self.fields[key] = (kind, w)
        return w

    def collect(self):
        c = self.command.copy()
        for k, (kind, w) in self.fields.items():
            if w.isHidden() or not w.isEnabled():
                continue
            if isinstance(w, QComboBox):
                value = w.currentData() if kind == "id" else w.currentText().strip()
            elif kind == "check":
                value = w.isChecked()
            else:
                value = w.text().strip()
                if kind in ("money", "optional"):
                    value = None if not value and kind == "optional" else f.cents(value)
            c[k] = value
        return c

    def submit(self):
        try:
            command = self.collect()
            result = preview(self.state, command)
            text = impact(self.state, result)
            if command["op"] in ("balance", "close"):
                p = self.state["finance"]["products"][command["id"]]
                r = f.record(p, command["date"])
                before = f.money(r["amount"]) if r else "暂无余额"
                warning = (
                    "同日已有记录，确认追加并采用本次金额。\n" if r and r["date"] == command["date"] else ""
                )
                text = (
                    warning
                    + f"{p['name']} · {command['date']}    {before} → {f.money(command.get('amount', 0))}\n\n"
                    + text
                )
            if command["op"] == "product" and command.get("account_id"):
                text = "原余额将保留为独立明细。请确认其中没有包含新增产品的金额，避免重复统计。\n\n" + text
            if not verify(self, "核对本次影响", text):
                return
            if hasattr(self.page.host, "submit_form"):
                self.page.host.submit_form(self, "finance", command)
            else:
                self.save.setDisabled(True)
                self.page.host.commit("finance", command)
                self.accept()
        except ValueError as e:
            self.save.setEnabled(True)
            QMessageBox.warning(self, "请核对输入", str(e))


def product(page, p=None):
    p = p or {}
    cmd = {"op": "edit_product", "id": p["id"]} if p else {"op": "product"}
    dlg = Editor(
        page,
        "修改产品资料" if p else "新增账户或产品",
        "单一余额只建一项。多产品账户逐项录入，后续选择已有账户。请只留卡号尾号，按手工确认的人民币市值或剩余本金登记。",
        cmd,
    )
    field = dlg.field
    if not p:
        side = field(
            "side",
            "类型",
            "负债" if page.tabs.currentIndex() == 1 else "资产",
            widget=combo(["资产", "负债"]),
        )
        existing = combo([])
        existing.addItem("新账户", "")
        for key, r in dlg.state.get("finance", {}).get("accounts", {}).items():
            existing.addItem(f"{r['member']} · {r['bank']} · {excel.account(r)}", key)
        field("account_id", "所属账户", kind="id", widget=existing)
        member = field("member", "持有人", widget=combo(members(dlg.state), True))
        bank = field("bank", "机构（可空）")
        account = field("account", "账户（可同名称）")
        tail = field("tail", "银行卡尾号")

        def toggle():
            for w in [member, bank, account, tail]:
                dlg.form.setRowVisible(w, not existing.currentData())

        existing.currentIndexChanged.connect(toggle)
    field("name", "产品或账户名称", p.get("name", ""))
    category = field("category", "分类（可自填）", widget=combo([], True))

    def categories():
        category.clear()
        current = p["side"] if p else side.currentText()
        category.addItems(f.ASSETS if current == "资产" else f.DEBTS)
        if p:
            category.setCurrentText(p["category"])

    categories()
    if not p:
        side.currentIndexChanged.connect(categories)
        field("date", "建档日", kind="date")
        field("amount", "首次余额（空白未知）", kind="optional")
    field("note", "备注", p.get("note", ""))
    extra = QCheckBox("填写定期、投资或黄金资料")
    dlg.form.addRow(extra)
    optional = []
    for key, title in (
        ("start", "起息日"),
        ("due", "到期日"),
        ("rate", "利率 %"),
        ("code", "代码"),
        ("cost", "持有成本"),
        ("quantity", "持有数量"),
        ("weight", "黄金重量（克）"),
        ("price", "参考单价"),
    ):
        w = field(key, title, p.get(key), "optional" if key == "cost" else "text")
        optional.append(w)
        if key in ("start", "due"):
            w.setPlaceholderText("yyyy-MM-dd")

    def more():
        for w in optional:
            dlg.form.setRowVisible(w, extra.isChecked())

    extra.toggled.connect(more)
    extra.setChecked(any(w.text() for w in optional))
    more()
    return dlg


def balance(page, p, close=False):
    dlg = Editor(
        page,
        "结清停用" if close else "单项更新",
        p["member"] + " · " + excel.account(p) + " · " + p["name"],
        {"op": "close" if close else "balance", "id": p["id"], "confirm": True},
    )
    dlg.resize(435, 340)
    dlg.field("date", "结清日期" if close else "确认日期", kind="date")
    if close:
        dlg.form.addRow(label("结清日将记零并停用，历史记录保留。", "warning"))
    else:
        dlg.field("amount", "余额（元）", kind="money")
    dlg.field("note", "备注")
    return dlg


def loan(page, side, r=None):
    r = r or {}
    command = {"op": "edit_loan", "id": r["id"]} if r else {"op": "loan"}
    dlg = Editor(
        page,
        "更正借据" if r else ("登记借出" if side == "应收" else "登记借入"),
        "每笔借据独立核算。只知道剩余本金时，勾选期初余额并填写截至日。",
        command,
    )
    field = dlg.field
    field("side", "方向", side, widget=combo(f.SIDES))
    people = combo([])
    people.addItem("新建往来人", "")
    for key, obj in dlg.state.get("finance", {}).get("people", {}).items():
        people.addItem(obj["name"] + (" · " + obj["alias"] if obj["alias"] else ""), key)
    field("person", "往来人", r.get("person"), "id", people)
    name = field("name", "对方姓名")
    alias = field("alias", "同名称呼")

    def toggle():
        for w in (name, alias):
            dlg.form.setRowVisible(w, not people.currentData())

    people.currentIndexChanged.connect(toggle)
    toggle()
    field("member", "家庭成员", r.get("member"), widget=combo(members(dlg.state), True))
    field("opening", "登记为期初余额", r.get("opening"), "check")
    field("date", "借款日或截至日", r.get("date"), "date")
    field("amount", "本金（元）", r.get("amount"), "money")
    field("due", "到期日", r.get("due")).setPlaceholderText("yyyy-MM-dd，可空")
    field("terms", "利息约定", r.get("terms"))
    field("note", "备注", r.get("note"))
    if r:
        field("reason", "更正原因")
    return dlg


def repayment(page, r, p=None):
    p = p or {}
    command = {"op": "edit_payment", "id": p["id"]} if p else {"op": "payment", "loan": r["id"]}
    dlg = Editor(
        page,
        "更正还款" if p else ("登记收回" if r["side"] == "应收" else "登记归还"),
        f"{r['name']} · {r['date']} · {r['member']} · 尚余 {f.money(r['balance'])} 元。利息单列，不抵本金。",
        command,
    )
    dlg.field("date", "收付日", p.get("date"), "date")
    dlg.field("amount", "本次本金", p.get("amount", 0), "money")
    dlg.field("interest", "实际利息", p.get("interest", 0), "money")
    dlg.field("note", "备注", p.get("note"))
    if p:
        dlg.field("reason", "更正原因")
    return dlg


def void(page, r, p=None):
    obj = p or r
    dlg = Editor(
        page,
        "作废还款" if p else "作废借据",
        f"{r['name']} · {obj['date']} · 本金 {f.money(obj['amount'])} 元",
        {"op": "void_payment" if p else "void_loan", "id": obj["id"]},
    )
    dlg.resize(440, 260)
    dlg.field("reason", "作废原因")
    return dlg
