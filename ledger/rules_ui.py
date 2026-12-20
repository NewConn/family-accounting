"""Book-local settings and opt-in history adjustments."""

from copy import deepcopy
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import rules
from .base import add_members
from .dialogs import BindingDialog, body, controls, label
from .identity import bind, suggest
from .management import auto_open
from .overview import action, cash


def combo(items, value=""):
    w = QComboBox()
    w.addItems(list(items))
    if value:
        w.setCurrentText(value)
    return w


def line(parent, *items):
    h = QHBoxLayout()
    for w in items:
        if w is None:
            h.addStretch()
        else:
            h.addWidget(w)
    parent.addLayout(h)


def table(parent, headers):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(t.SelectionBehavior.SelectRows)
    t.setSelectionMode(t.SelectionMode.SingleSelection)
    t.setEditTriggers(t.EditTrigger.NoEditTriggers)
    t.setAlternatingRowColors(True)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(36)
    t.setShowGrid(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    parent.addWidget(t, 1)
    return t


def fill(t, rows):
    t.setRowCount(0)
    for i, row in enumerate(rows):
        t.insertRow(i)
        for j, value in enumerate(row):
            item = QTableWidgetItem(str(value))
            item.setToolTip(str(value))
            t.setItem(i, j, item)
    t.resizeColumnsToContents()
    for j in range(t.columnCount()):
        t.setColumnWidth(j, min(258, max(t.columnWidth(j), 65)))


def choose_rule(host, initial=None, entry=False):
    old = initial or {}
    builtin = old.get("字段") == rules.BUILTIN_FIELD
    d = QDialog(host)
    d.resize(510, 560)
    layout = body(
        d,
        "编辑规则" if old.get("编号") else "新建规则",
        "内置关键词用 | 分隔，按备注与商品、交易对方、交易类型依次查找。"
        if builtin
        else "数字越小越优先。同级命中不同分类时暂归「其他」。",
    )
    form = QFormLayout()
    layout.addLayout(form)
    title = QLineEdit(str(old.get("名称", "")))
    side = combo(["支出", "收入"], old.get("方向"))
    platform = combo(["全部", "微信", "支付宝"], old.get("平台"))
    field = combo(
        [rules.BUILTIN_FIELD]
        if builtin
        else [
            "交易对方",
            "商品说明",
            "备注",
            "交易类型",
            "支付方式",
            *sorted(rules._FIELDS.keys() - {"交易对方", "商品说明", "备注", "交易类型", "支付方式"}),
        ],
        old.get("字段"),
    )
    mode = combo(["包含"] if builtin else ["包含", "精确"], old.get("方式"))
    value = QLineEdit(str(old.get("值", "")))
    target = QComboBox()

    def categories():
        target.clear()
        target.addItems(rules.names(host.state, side.currentText()))
        if old.get("分类"):
            target.setCurrentIndex(target.findText(old["分类"]))

    side.currentIndexChanged.connect(categories)
    categories()
    priority = QSpinBox()
    priority.setRange(-2147483647, 2147483647)
    priority.setValue(old.get("优先级", 100) if type(old.get("优先级", 100)) == int else 100)
    enabled = QCheckBox("启用规则")
    enabled.setChecked(old.get("启用", True))
    for text, w in [
        ("名称", title),
        ("收支", side),
        ("适用平台", platform),
        ("字段", field),
        ("匹配方式", mode),
        ("关键词", value),
        ("目标分类", target),
        ("优先级", priority),
    ]:
        form.addRow(text, w)
    layout.addWidget(enabled)
    adjust = QCheckBox("同时调整历史（先预览，逐笔勾选）")
    if not entry:
        layout.addWidget(adjust)
    layout.addWidget(label("默认仅对今后首次入账的流水生效。", "hint"))
    save = controls(layout, d, "确认规则" if entry else "仅保存规则")
    adjust.toggled.connect(lambda checked: save.setText("预览历史匹配" if checked else "仅保存规则"))
    while d.exec():
        r = {
            "编号": old.get("编号") or "R" + uuid4().hex,
            "名称": title.text().strip(),
            "方向": side.currentText(),
            "平台": platform.currentText(),
            "字段": field.currentText(),
            "方式": mode.currentText(),
            "值": value.text().strip(),
            "分类": target.currentText(),
            "优先级": priority.value(),
            "启用": enabled.isChecked(),
        }
        cmd = {"op": "rule", "rule": r}
        try:
            rules._propose(host.state, cmd)
        except ValueError as e:
            QMessageBox.warning(d, "请检查规则", str(e))
            continue
        return cmd, adjust.isChecked()
    return None, False


def from_entry(host, key, values):
    d = rules._primary(host.state["details"]).get(key, {})
    party = d.get("对方", "")
    word = party or d.get("说明") or values[0]
    return choose_rule(
        host,
        {
            "名称": f"{word[:18]} · {values[3]}",
            "方向": values[2],
            "平台": d.get("平台"),
            "字段": "交易对方" if party else "商品说明",
            "值": word,
            "分类": values[3],
        },
        True,
    )[0]


class HistoryPreview(QDialog):
    def __init__(self, host, p, changed):
        super().__init__(host)
        self.resize(930, 560)
        layout = body(
            self,
            "预览历史匹配",
            f"命中 {p['hits']} 笔    分类相同 {p['same']} 笔    人工或来源保护 {p['protected']} 笔    冲突 {len(p['conflicts'])} 笔    可调整 {len(p['changes'])} 笔",
        )
        self.filters = [combo([name]) for name in ("全部月份", "全部成员", "全部原分类")]
        select = action("全选当前结果", lambda: self.mark(True))
        line(layout, *self.filters, None, select, action("清除勾选", lambda: self.mark(False)))
        self.table = table(layout, ["调整", "日期", "成员", "简述", "金额", "原分类", "新分类", "生效依据"])
        cats = host.state["registry"]["categories"]
        self.keys = list(p["changes"]) + list(p["conflicts"])
        self.criteria = []
        rows = []
        for k in self.keys:
            desc, date, _, cat, amount, member = host.state["entries"][k]
            hit = p["changes"].get(k) or p["conflicts"][k]
            self.criteria.append((date[:7], member, cat))
            rows.append(
                [
                    "",
                    date[:10],
                    member,
                    desc,
                    cash(amount),
                    cat,
                    "不调整" if hit["conflict"] else cats[hit["id"]]["name"],
                    hit["reason"],
                ]
            )
        fill(self.table, rows)
        for i, k in enumerate(self.keys):
            cell = self.table.item(i, 0)
            if k in p["changes"]:
                cell.setCheckState(Qt.Unchecked)
            else:
                cell.setText("冲突")
                cell.setFlags(Qt.NoItemFlags)
        for i, f in enumerate(self.filters):
            f.addItems(sorted({r[i] for r in self.criteria}))
            f.currentIndexChanged.connect(self.filter)
        self.save = action("", self.accept, "primary")
        self.table.itemChanged.connect(self.refresh)
        self.refresh()
        line(
            layout,
            label("收入和支出总额不变", "hint"),
            None,
            action("取消", self.reject),
            action("仅保存规则", lambda: self.done(2)) if changed else None,
            self.save,
        )

    def filter(self):
        for i, values in enumerate(self.criteria):
            self.table.setRowHidden(
                i, any(f.currentIndex() and f.currentText() != v for f, v in zip(self.filters, values))
            )

    def mark(self, checked):
        self.table.blockSignals(True)
        for i in range(len(self.keys)):
            cell = self.table.item(i, 0)
            if not self.table.isRowHidden(i) and not cell.text():
                cell.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.table.blockSignals(False)
        self.refresh()

    def refresh(self):
        self.selected = [
            k for i, k in enumerate(self.keys) if self.table.item(i, 0).checkState() == Qt.Checked
        ]
        self.save.setEnabled(bool(self.selected))
        self.save.setText(f"保存规则并更新所选 {len(self.selected)} 笔")


def masked(a):
    text = a.get("账号", "")
    return ("••••" + text[-4:] if len(text) > 4 else "••••") if text else "未设置"


def split(text):
    return list(
        dict.fromkeys(
            x.strip() for x in text.replace("，", "、").replace(",", "、").split("、") if x.strip()
        )
    )


class CategoryPreview(QDialog):
    def __init__(self, parent, cmd, p):
        super().__init__(parent)
        self.resize(860, 520)
        target = cmd.get("target") or cmd.get("name") or cmd["old"]
        title = f"{cmd['side']} · {cmd['old']} → {target}"
        if cmd.get("target"):
            title += "（迁移后停用原分类）"
        summary = f"影响 {len(p['entries'])} 条历史分类，含人工指定 {p['manual']} 条、其他保护 {p['protected']} 条。"
        if p["external"]:
            summary += " 家庭代付使用此分类。"
        layout = body(self, title, summary)
        tabs = QTabWidget()
        layout.addWidget(tabs)

        def page(caption, headers, rows):
            w = QWidget()
            tabs.addTab(w, f"{caption}  {len(rows)}")
            t = table(QVBoxLayout(w), headers)
            fill(t, rows)
            return t

        def entries(name, items):
            rows = []
            for k, v, status, reason in items:
                rows.append(
                    [
                        status,
                        v[1] if v else "",
                        v[5] if v else "",
                        v[0] if v else "原记录缺失",
                        cash(v[4]) if v else "",
                        reason,
                        k,
                    ]
                )
            return page(name, ["状态", "日期", "成员", "简述", "金额", "分类依据", "流水编号"], rows)

        self.entries = entries("受影响流水", p["entries"])
        refs = [
            [
                r["名称"],
                r.get("平台") or "全部",
                r.get("字段", ""),
                r.get("方式", ""),
                r.get("值", ""),
                r["编号"],
            ]
            for r in p["rules"]
        ]
        if p["external"]:
            refs.append(["家庭代付", "全部", "家外代付", "特殊处理", "家庭实际出资", "家庭代付"])
        self.rules = page("引用规则", ["规则", "平台", "字段", "方式", "关键词", "规则编号"], refs)
        self.previous = entries("停用单笔决定后恢复的分类", p["previous"])
        page(
            "核对决定",
            ["状态", "处理结果", "来源", "对象编号"],
            [
                ["生效" if d.get("启用", True) else "停用", d["动作"], d.get("来源", "未知"), d["对象编号"]]
                for d in p["decisions"]
            ],
        )
        controls(layout, self, "确认迁移" if cmd.get("target") else "确认改名")


class Settings(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.h = host
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 20)
        layout.addWidget(label("记账设置", "title"))
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.pages = []
        for name in ["基本与导出", "成员与账户", "分类管理", "自动分类规则", "转账识别", "核对记录"]:
            page = QWidget()
            self.tabs.addTab(page, name)
            v = QVBoxLayout(page)
            v.setContentsMargins(16, 16, 16, 16)
            v.setSpacing(12)
            self.pages.append(v)
        base, people, cats, auto, transfers, history = self.pages
        base.addWidget(label("当前账本", "section"))
        self.path = label(host.root, "hint")
        self.path.setWordWrap(True)
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        base.addWidget(self.path)
        base.addSpacing(12)
        base.addWidget(label("导出设置", "section"))
        self.open = QCheckBox("导出后自动打开 Excel")
        base.addWidget(self.open)
        base.addWidget(label("全部流水始终包含六列汇总。选择默认附加的工作表。", "hint"))
        self.sheets = [QCheckBox(x) for x in ["月度收支", "分类统计", "待核对", "处理明细"]]
        for w in self.sheets:
            base.addWidget(w)
        line(base, action("保存设置", self.save_base, "primary"), None)
        base.addStretch()
        line(
            people,
            action("添加成员", self.add_member),
            action("手填账户", self.account),
            action("编辑账户", lambda: self.account(True)),
            action("从原始账单识别账户信息", self.recognize, "primary"),
            None,
        )
        people.addWidget(label("识别只保存账户映射。正式记账请到「账单导入」选择原件。", "hint"))
        self.people = table(people, ["成员", "平台", "支付宝实名", "账号", "微信历史昵称", "账户标识"])
        line(
            cats,
            action("新增分类", self.category, "primary"),
            action("编辑", lambda: self.category("edit")),
            action("启用 / 停用", lambda: self.category("toggle")),
            action("迁移分类", lambda: self.category("move")),
            action("删除", lambda: self.category("delete")),
            None,
        )
        self.sides = QTabWidget()
        cats.addWidget(self.sides, 1)
        self.grids = {}
        for side in ("支出", "收入"):
            w = QWidget()
            self.sides.addTab(w, side)
            grid = self.grids[side] = table(
                QVBoxLayout(w), ["分类名称", "颜色", "使用笔数 ↗", "引用规则", "状态", "来源"]
            )
            grid.cellClicked.connect(lambda i, j, side=side: self.drill(side, i) if j == 2 else None)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索规则、分类或关键词")
        line(
            auto,
            self.search,
            action("新建规则", self.rule, "primary"),
            action("编辑", lambda: self.rule("edit")),
            action("启用 / 停用", lambda: self.rule("toggle")),
            action("删除", lambda: self.rule("delete")),
        )
        line(
            auto,
            action("预览历史匹配", lambda: self.rule("preview")),
            action("恢复内置默认", lambda: self.rule("reset")),
            None,
        )
        self.summary = label("", "hint")
        self.summary.setWordWrap(True)
        auto.addWidget(self.summary)
        self.rules = table(
            auto,
            ["来源", "规则名称", "状态", "优先级", "收支", "分类", "关键词", "平台", "匹配字段", "方式"],
        )
        self.search.textChanged.connect(self.show_rules)
        self.rules.cellDoubleClicked.connect(lambda: self.rule("edit"))
        transfers.addWidget(label("按平台、账户维护可信转账别名。昵称不会自动作为内部转账依据。", "hint"))
        line(transfers, action("编辑可信转账别名", self.alias, "primary"), None)
        self.transfer = table(transfers, ["成员", "平台", "账户标识", "可信转账别名"])
        line(history, action("预览并停用决定", self.disable), None)
        self.decisions = table(history, ["状态", "处理结果", "原因", "来源", "操作时间", "对象编号"])

    def reload(self):
        self.s = s = self.h.state
        rules.seed(s)
        self.cfg = cfg = s["config"]
        self.path.setText(str(self.h.root))
        self.open.setChecked(auto_open(self.h.root))
        for w in self.sheets:
            w.setChecked("export_default" not in cfg or w.text() in cfg["export_default"])
        self.accounts = [(m["姓名"], a) for m in cfg["成员"] for a in m.get("账户") or [{}]]
        self.members = list(dict.fromkeys(m["姓名"] for m in cfg["成员"]))
        remaining = {v[5] for v in s["entries"].values()} - set(self.members) - {"未标明", "全家"}
        self.members.extend(sorted(remaining))
        self.accounts.extend((m, {}) for m in sorted(remaining))
        fill(
            self.people,
            [
                [
                    m,
                    a.get("平台", "未绑定"),
                    a.get("实名") or "未设置",
                    masked(a),
                    "、".join(a.get("昵称", [])) or "未设置",
                    a.get("编号", "")[:8],
                ]
                for m, a in self.accounts
            ]
            or [["暂无成员", "未绑定", "未设置", "未设置", "未设置", ""]],
        )
        self.bound = [(m, a) for m, a in self.accounts if a]
        fill(
            self.transfer,
            [
                [m, a["平台"], a["编号"][:8], "、".join(a.get("可信转账别名", [])) or "未设置"]
                for m, a in self.bound
            ],
        )
        for side, t in self.grids.items():
            items = [(k, c) for k, c in s["registry"]["categories"].items() if c["side"] == side]
            fill(
                t,
                [
                    [
                        c["name"],
                        "●  " + c["color"],
                        sum(v[2:4] == [side, c["name"]] for v in s["entries"].values()),
                        sum(rules._target(s, r) == k for r in rules.all_rules(s)),
                        "启用" if c["active"] else "停用",
                        "系统兜底" if c["fallback"] else "内置" if c["builtin"] else "自定义",
                    ]
                    for k, c in items
                ],
            )
            for i, (_, c) in enumerate(items):
                t.item(i, 1).setForeground(QColor(c["color"]))
                t.item(i, 2).setForeground(QColor("#007568"))
        self.show_rules()
        evidence = {d.get("对象编号", d["事件编号"]): d for d in reversed(s["details"])}
        rows = []
        for c in cfg["核对决定"]:
            d = evidence.get(c["对象编号"], {})
            rows.append(
                [
                    "生效" if c.get("启用", True) else "停用",
                    c["动作"],
                    c.get("原因") or d.get("原因") or "原记录未说明",
                    c.get("来源") or d.get("平台") or "来源未知",
                    c.get("操作时间") or "时间未知",
                    c["对象编号"],
                ]
            )
        fill(self.decisions, rows)

    def show_rules(self):
        self.visible = []
        rows = []
        conflicts = [
            o for k, o in self.s["registry"]["origins"].items() if o["conflict"] and k in self.s["entries"]
        ]
        conflict_ids = {key for o in conflicts for key in o["rules"]}
        self.summary.setText(
            f"现有 {len(conflicts)} 笔同优先级分类冲突。优先采用单笔指定、自定义规则、家庭代付、内置关键词、平台类型，最后归入其他。数字越小越优先。"
        )
        for r in rules.all_rules(self.s):
            active = r.get("分类") in rules.names(self.s, r.get("方向"))
            row = [
                "内置" if r in self.s["registry"]["builtin"] else "自定义",
                r["名称"],
                "关闭"
                if not r.get("启用", True)
                else "暂停"
                if not active
                else "启用 · 历史冲突"
                if r["编号"] in conflict_ids
                else "启用",
                r.get("优先级", 100),
                r.get("方向", ""),
                r.get("分类", ""),
                r.get("值", ""),
                r.get("平台") or "全部",
                r.get("字段", ""),
                r.get("方式", ""),
            ]
            if self.search.text().strip().casefold() in " ".join(map(str, row)).casefold():
                rows.append(row)
                self.visible.append(r)
        fill(self.rules, rows)

    def save_base(self):
        sheets = [w.text() for w in self.sheets if w.isChecked()]
        self.h.commit("run", config=dict(self.cfg, export_default=sheets), auto_open=self.open.isChecked())

    def drill(self, side, i):
        self.h.drill({"side": side, "category": self.grids[side].item(i, 0).text()}, self)

    def rule(self, mode="new"):
        index = self.rules.currentRow()
        if mode not in ("new", "reset") and index < 0:
            return self.h.message("请先选择一条规则。")
        try:
            adjust = True
            if mode == "reset":
                cmd = {"op": "reset"}
            else:
                old = self.visible[index] if mode != "new" else None
                if mode in ("new", "edit"):
                    cmd, adjust = choose_rule(self.h, old)
                    if not cmd:
                        return
                else:
                    cmd = {"op": "rule", "rule": old.copy(), "delete": mode == "delete"}
                    if mode == "toggle":
                        cmd["rule"]["启用"] = not old.get("启用", True)
            trial, _ = rules._propose(self.s, cmd)
            changed = (
                rules.all_rules(trial) != rules.all_rules(self.s)
                or trial["registry"]["external"] != self.s["registry"]["external"]
            )
            if adjust:
                p = rules.preview(self.s, cmd)
                dialog = HistoryPreview(self.h, p, changed)
                choice = dialog.exec()
                if not choice:
                    return
                if choice == 1:
                    cmd.update(selected=dialog.selected, token=p["token"])
                elif self.s["revision"]:
                    cmd.update(token=p["token"])
            elif not changed:
                return self.h.message("规则没有变化。")
            self.h.commit("rules", cmd)
        except ValueError as e:
            QMessageBox.warning(self, "请检查规则", str(e))

    def category(self, mode="new"):
        side = self.sides.tabText(self.sides.currentIndex())
        grid = self.grids[side]
        i = grid.currentRow()
        if mode != "new" and i < 0:
            return self.h.message("请先选择一个分类。")
        old = grid.item(i, 0).text() if mode != "new" else ""
        cmd = {"op": "category", "side": side, "old": old}
        reg = self.s["registry"]
        key = rules._find(self.s, side, old)
        cat = reg["categories"].get(key, {})
        if mode in ("new", "edit"):
            dialog = QDialog(self)
            v = body(dialog, "编辑分类" if old else "新增分类", side + " · 同一方向内名称唯一")
            name = QLineEdit(old)
            name.setPlaceholderText("分类名称")
            name.setReadOnly(cat.get("fallback", False))
            v.addWidget(name)
            order = QSpinBox()
            order.setRange(1, grid.rowCount() + int(not old))
            order.setValue(cat.get("order", grid.rowCount()) + 1)
            line(v, label("显示顺序"), order, None)
            color = action(
                cat.get("color", rules.PALETTE[len(reg["categories"]) % len(rules.PALETTE)]), lambda: pick()
            )

            def pick():
                selected = QColorDialog.getColor(QColor(color.text()), dialog, "选择分类颜色")
                if selected.isValid():
                    color.setText(selected.name())
                    color.setStyleSheet(f"color:{selected.name()}")

            line(v, label("点击选择颜色"), color, None)
            controls(v, dialog, "保存分类")
            if not dialog.exec():
                return
            cmd.update(name=name.text().strip(), color=color.text(), order=order.value() - 1)
        elif mode == "toggle":
            cmd["active"] = not cat["active"]
        elif mode == "delete":
            cmd["delete"] = True
        elif mode == "move":
            options = [n for n in rules.names(self.s, side) if n != old]
            target, ok = QInputDialog.getItem(
                self, "迁移分类", f"迁移「{old}」的所有流水和规则，随后停用原分类。", options, 0, False
            )
            if not ok:
                return
            cmd["target"] = target
        try:
            tmp = dict(self.s, registry=deepcopy(reg), config=deepcopy(self.cfg))
            kind, _ = rules.apply(tmp, cmd)
            if tmp == self.s:
                return self.h.message("分类未变化。")
            if mode == "move" or mode == "edit" and old != cmd["name"]:
                impact = rules.category_impact(self.s, cmd)
                if not CategoryPreview(self, cmd, impact).exec():
                    return
            elif mode in ("delete", "toggle"):
                count = sum(rules._target(self.s, r) == key for r in rules.all_rules(self.s))
                desc = "删除" if mode == "delete" else "启用" if cmd["active"] else "停用"
                if not self.h.ask(
                    kind,
                    f"确认{desc}「{old}」？历史分类不变。引用规则 {count} 条。",
                ):
                    return
            self.h.commit("rules", cmd)
        except ValueError as e:
            QMessageBox.warning(self, "请检查分类", str(e))

    def add_member(self):
        name, ok = QInputDialog.getText(self, "添加成员", "姓名")
        if ok and name.strip():
            cfg = deepcopy(self.cfg)
            try:
                add_members(cfg, [name])
            except ValueError as e:
                return QMessageBox.warning(self, "请检查姓名", str(e))
            if cfg != self.cfg:
                self.h.commit("identity", cfg)

    def account(self, edit=False):
        index = self.people.currentRow()
        if edit and (index < 0 or not self.accounts or not self.accounts[index][1]):
            return self.h.message("请先选择已绑定的账户。")
        member, a = self.accounts[index] if index >= 0 and self.accounts else ("", {})
        if not edit:
            a = {}
        dialog = QDialog(self)
        v = body(
            dialog,
            "编辑账户" if edit else "手填账户",
            "历史归属不变。微信昵称可用顿号分隔，可信转账别名单独维护。",
        )
        form = QFormLayout()
        v.addLayout(form)
        person = combo(self.members, member)
        person.setEditable(not edit)
        person.setDisabled(edit)
        platform = combo(["微信", "支付宝"], a.get("平台"))
        platform.setDisabled(edit)
        real = QLineEdit(a.get("实名", ""))
        account = QLineEdit()
        account.setPlaceholderText("留空保留原账号 " + masked(a) if edit else "支付宝账号")
        nickname = QLineEdit("、".join(a.get("昵称", [])))
        for text, w in [
            ("成员", person),
            ("平台", platform),
            ("微信昵称", nickname),
            ("支付宝实名", real),
            ("支付宝账号", account),
        ]:
            form.addRow(text, w)

        def update():
            wechat = platform.currentText() == "微信"
            form.setRowVisible(nickname, wechat)
            form.setRowVisible(real, not wechat)
            form.setRowVisible(account, not wechat)

        platform.currentIndexChanged.connect(update)
        update()
        controls(v, dialog, "保存账户")
        while dialog.exec():
            try:
                cfg = deepcopy(self.cfg)
                name = person.currentText().strip()
                if not name or name in ("全家", "未标明"):
                    raise ValueError("请填写成员姓名。")
                add_members(cfg, [name])
                items = next(m for m in cfg["成员"] if m["姓名"] == name).setdefault("账户", [])
                if edit:
                    target = next(x for x in items if x["编号"] == a["编号"])
                else:
                    target = {
                        "编号": "U" + uuid4().hex,
                        "平台": platform.currentText(),
                        "可信转账别名": [],
                        "昵称": [],
                    }
                    items.append(target)
                if platform.currentText() == "微信":
                    target["昵称"] = split(nickname.text())
                    if not target["昵称"]:
                        raise ValueError("请填写微信昵称。")
                else:
                    target.update(
                        实名=real.text().strip(), 账号=account.text().strip() or a.get("账号", "")
                    )
                    if not target["实名"] or not target["账号"]:
                        raise ValueError("请填写实名和账号。")
                    if any(
                        b.get("账号") == target["账号"] and b["编号"] != target["编号"]
                        for _, b in self.bound
                    ):
                        raise ValueError("此账号已绑定，请核实已有账户。")
                self.h.commit("identity", cfg)
                return
            except ValueError as e:
                QMessageBox.warning(self, "请检查账户", str(e))

    def alias(self):
        i = self.transfer.currentRow()
        if i < 0:
            return self.h.message("请先在「成员与账户」中绑定账户并选择一行。")
        name, a = self.bound[i]
        value, ok = QInputDialog.getText(
            self,
            "可信转账别名",
            f"{name} · {a['平台']}   多个别名用顿号分隔，留空清除",
            text="、".join(a.get("可信转账别名", [])),
        )
        if ok:
            cfg = deepcopy(self.cfg)
            for m in cfg["成员"]:
                for x in m.get("账户", []):
                    if x["编号"] == a["编号"]:
                        x["可信转账别名"] = split(value)
            self.impact(cfg, "更新可信转账别名")

    def recognize(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "仅识别成员与账户", "", "原始账单 (*.csv *.xlsx)")
        if paths:
            self.h.work(
                "正在识别账户",
                lambda progress: self.h.ledger.preview(paths),
                self.bindings,
                lambda e: QMessageBox.warning(self, "识别失败", str(e)),
            )

    def bindings(self, bills):
        cfg = deepcopy(self.cfg)
        try:
            for bill in bills:
                if bill.digest in cfg["文件归属"]:
                    continue
                name, key, _ = suggest(bill, cfg, bills)
                current = (name, key, True) if name else None
                d = BindingDialog(
                    bill, cfg, [*self.members, *(m["姓名"] for m in cfg["成员"])], current, self
                )
                d.batch.hide()
                d.save_button.setText("确认账户")
                if bill.platform == "微信":
                    if not bill.label:
                        raise ValueError("该微信原件没有昵称，请改用手填账户或直接导入。")
                    d.remember.removeItem(0)
                    d.remember.setCurrentIndex(0)
                if not d.exec():
                    return
                bind(bill, cfg, *d.binding())
            if cfg == self.cfg:
                return self.h.message("未发现新的账户信息。")
            if self.h.ask("保存账户映射", "只保存账户信息，不导入流水。确认保存？"):
                self.h.commit("identity", cfg)
        except ValueError as e:
            QMessageBox.warning(self, "请检查账户归属", str(e))

    def disable(self):
        i = self.decisions.currentRow()
        cfg = deepcopy(self.cfg)
        if i < 0 or not cfg["核对决定"][i].get("启用", True):
            return self.h.message("请先选择一项生效中的决定。")
        item = cfg["核对决定"][i]
        if item["动作"] == "单笔改分类":
            key = item["对象编号"]
            event = next((d["事件编号"] for d in self.s["details"] if d.get("对象编号") == key), key)
            prior = self.s["registry"]["origins"].get(event, {}).get("previous", {})
            if "暂不能还原" in prior.get("reason", ""):
                return QMessageBox.warning(self, "原分类依据不足", prior["reason"])
        cfg["核对决定"][i]["启用"] = False
        self.impact(cfg, "停用核对决定")

    def impact(self, cfg, title):
        from .edition import trial

        old = self.s["entries"]

        def done(result):
            new = result.entries
            diff = [k for k in old.keys() | new.keys() if old.get(k) != new.get(k)]

            def describe(v):
                return f"{v[0]} · {v[5]} · {v[2]} / {v[3]} {cash(v[4])}" if v else "未计入"

            dialog = QDialog(self)
            dialog.resize(780, 420)
            v = body(dialog, title, f"将影响 {len(diff)} 笔流水，调整后待核对 {len(result.issues)} 项。")
            t = table(v, ["日期", "当前", "调整后"])
            fill(t, [[(old.get(k) or new[k])[1], describe(old.get(k)), describe(new.get(k))] for k in diff])
            controls(v, dialog, "确认保存")
            if dialog.exec():
                self.h.commit("run", config=cfg)

        self.h.work(
            "正在试算设置变更",
            lambda progress: trial(self.s, cfg),
            done,
            lambda e: QMessageBox.warning(self, title, str(e)),
        )
