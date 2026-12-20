"""Read-only views of receipts, statistics, decisions and journal."""

import json

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import books
from . import database as db
from .dialogs import ReviewDialog, body, controls, label, open_path
from .overview import action, cash, purge, title
from .surface import frame


def table(headers, items):
    t = QTableWidget(len(items), len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.verticalHeader().hide()
    t.setShowGrid(False)
    t.verticalHeader().setDefaultSectionSize(35)
    for i, row in enumerate(items):
        for j, v in enumerate(row):
            txt = "" if v is None else str(v)
            c = QTableWidgetItem(txt)
            c.setToolTip(txt)
            t.setItem(i, j, c)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return t


class Receipt(QWidget):
    def __init__(self, host):
        super().__init__()
        self.h = host
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(26, 24, 26, 22)
        self.v.setSpacing(14)

    def reload(self):
        v = self.v
        h = self.h
        s = h.state
        purge(v)
        if not s.get("report_id"):
            return
        r = s["reports"][s["report_id"]]
        bar = QHBoxLayout()
        bar.addWidget(label("导入报告", "title"))
        bar.addStretch()
        bar.addWidget(label(r["time"].replace("T", " "), "hint"))
        bar.addWidget(action("继续导入", h.show_import))
        v.addLayout(bar)
        text = f"载入历史账 {r['历史载入']:,} 笔，已登记为归档。" if r["历史载入"] else ""
        v.addWidget(
            label(
                text + f"新增文件 {r['新增文件']} 份，跳过 {r['跳过文件']} 份，读取 {r['本次读取']:,} 行。"
            )
        )
        cards = QHBoxLayout()
        for side in ("支出", "收入"):
            p, b = frame("panel", True, 16, 7)
            b.addWidget(label(f"新增{side}   {r['新增' + side + '笔数']} 笔", "hint"))
            b.addWidget(title("¥ " + cash(r["新增" + side]), 24, "#0c7166", 650))
            b.addWidget(label(f"旧账{side}变动    {r[side + '变动'] / 100:+,.2f} 元", "hint"))
            cards.addWidget(p)
        p, b = frame("panel", True, 16, 7)
        b.addWidget(label("旧账变更", "hint"))
        b.addWidget(title(f"{r['本次变更']} 笔", 24, "#193339", 650))
        b.addWidget(label(f"含移除 {r['移除']} 笔   恢复 {r['恢复']} 笔", "hint"))
        cards.addWidget(p)
        v.addLayout(cards)
        v.addWidget(label("处理明细", "section"))
        rows = [[name, src, n, k, count] for name, src, n, stats in r["文件"] for k, count in stats.items()]
        if rows:
            t = table(["来源文件", "平台", "文件总行数", "处理结果", "行数"], rows)
            t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
            t.setColumnWidth(0, 290)
            v.addWidget(t, 1)
        else:
            v.addWidget(label("没有新文件。已按当前账本重新核对。", "hint"))
            v.addStretch()
        v.addWidget(
            label(
                f"整理时全账   {r['全账笔数']:,} 笔     ·     待核对 {r['待核对']} 项     ·     待归档 {r['待归档']} 项",
                "section",
            )
        )
        row = QHBoxLayout()
        show = action("打开报告 Excel", lambda: open_path(h.root / s["last_report"], h))
        show.setEnabled("报告/" + s["report_id"] not in s["stale"])
        row.addWidget(show)
        row.addWidget(action("全量账本", h.open_total))
        row.addStretch()
        row.addWidget(action("待核对", h.review))
        row.addWidget(action("查看待归档", h.pending, "primary"))
        v.addLayout(row)


def stats(h):
    d = QDialog(h)
    d.resize(950, 610)
    v = body(d, "统计分析", "每月全家合计已包含个人金额。可选择成员单独查看。")
    who = QComboBox()
    who.addItems(["全家", *sorted({row[5] for row in h.state["entries"].values()})])
    v.addWidget(who)
    tabs = QTabWidget()
    v.addWidget(tabs)
    data = books._stats(list(h.state["entries"].values()))

    def reload():
        current = max(tabs.currentIndex(), 0)
        while tabs.count():
            t = tabs.widget(0)
            tabs.removeTab(0)
            t.deleteLater()
        for caption, cols, rows in zip(["月度收支", "分类统计"], [books.MONTH, books.CATEGORY], data):
            values = [
                [cash(x) if col in books.AMOUNTS else x for col, x in zip(cols, row)]
                for row in rows
                if (row[2] or "全家") == who.currentText()
            ]
            values.sort(key=lambda a: a[0], reverse=True)
            tabs.addTab(table(cols, values), caption)
        tabs.setCurrentIndex(current)

    who.currentTextChanged.connect(lambda _: reload())
    reload()
    d.exec()


def logs(h):
    d = QDialog(h)
    d.resize(910, 585)
    v = body(d, "历史与日志", "双击流水操作查看当时的修改。已导出的工作簿按批次保留。")
    tabs = QTabWidget()
    v.addWidget(tabs)
    rows = list(reversed(h.state["journal"]))
    log = table(
        ["时间", "操作", "涉及流水", "操作编号"],
        [[r["time"].replace("T", " "), r["kind"], len(r.get("keys", [])), r["id"]] for r in rows],
    )
    tabs.addTab(log, "操作日志")

    def detail(i, j):
        x = QDialog(d)
        x.resize(720, 480)
        b = body(x, "操作记录", "下方为存储值。六列中的金额单位为分。")
        box = QPlainTextEdit()
        box.setPlainText(json.dumps(rows[i], ensure_ascii=False, indent=2))
        box.setReadOnly(True)
        b.addWidget(box)
        x.exec()

    log.cellDoubleClicked.connect(detail)
    tabs.addTab(
        table(
            ["批次", "类型", "新增", "变化"],
            [
                [k, r["kind"], len(r["new"]), len(r["changes"])]
                for k, r in reversed(list(h.state["batches"].items()))
            ],
        ),
        "整理批次",
    )
    row = QHBoxLayout()
    row.addWidget(action("打开导出目录", lambda: open_path(h.root / db.OUTPUT, d)))
    row.addStretch()
    if h.state.get("report_id"):
        row.addWidget(action("最近导入报告", d.accept, "primary"))
    v.addLayout(row)
    if d.exec():
        h.last_receipt()


def review(h):
    s = h.state
    qs = s["questions"]
    if not qs:
        h.message("当前没有待核对事项。")
        return
    d = QDialog(h)
    d.resize(980, 630)
    v = body(d, "待核对", f"共 {len(qs)} 项。选中一行查看证据，只有确认的决定会保存。")
    rows = [
        [
            q.get("日期", "")[:16],
            q["涉及成员"],
            q["平台"],
            cash(q["涉及金额"]) if q.get("涉及金额") else "—",
            q["原因"],
        ]
        for q in qs
    ]
    t = table(["日期", "成员", "来源", "涉及金额", "原因"], rows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
    t.setColumnWidth(4, 310)
    v.addWidget(t, 1)
    detail = QPlainTextEdit()
    detail.setReadOnly(True)
    detail.setMaximumHeight(124)
    v.addWidget(detail)

    def show():
        q = qs[t.currentRow()]
        line = next(
            (
                f"{x['对方']}  {x['说明']}"
                for x in s["details"]
                if q["对象编号"] in (x.get("对象编号"), x["事件编号"])
            ),
            "",
        )
        detail.setPlainText(f"{line}\n{q['原因']}\n{q.get('候选及来源', '')}\n建议  {q['建议动作']}")

    t.itemSelectionChanged.connect(show)
    t.selectRow(0)
    t.cellDoubleClicked.connect(lambda *_: d.accept())
    bar = QHBoxLayout()
    if s.get("review"):
        bar.addWidget(action("批量确认历史漏记", lambda: d.done(2)))
    bar.addStretch()
    bar.addWidget(action("稍后处理", d.reject))
    bar.addWidget(action("核对所选", d.accept, "primary"))
    v.addLayout(bar)
    choice = d.exec()
    if choice == 2:
        dialog = ReviewDialog(s["review"], h)
        if dialog.exec() and dialog.selected():
            h.commit("run", missing=dialog.selected())
    elif choice == 1:
        q = qs[t.currentRow()]
        if q["对象编号"] in s["conflicts"]:
            h.records.resolve_entry(q["对象编号"])
        else:
            decision(h, q)


def decision(h, q):
    state = h.state
    key = q["对象编号"]
    d = QDialog(h)
    d.setMinimumWidth(600)
    v = body(d, "核对来源", q["原因"])
    hint = label(q.get("候选及来源", "")[:350], "hint")
    hint.setWordWrap(True)
    v.addWidget(hint)
    opts = QComboBox()
    names = {
        "关联已有流水": "同一笔，关联已有流水",
        "确认是另一笔": "确认是另一笔，单独记账",
        "指定合并主记录": "同一笔，选择保留的记录",
    }
    for name in dict.fromkeys(
        [
            q["建议动作"],
            "关联已有流水",
            "确认是另一笔",
            "排除",
            "指定成员",
            "确认家里替外人付",
            "确认外人替家里付",
            "停用决定",
        ]
    ):
        opts.addItem(names.get(name, name), name)
    v.addWidget(opts)
    targets = QComboBox()
    targets.setMinimumContentsLength(30)
    targets.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    targets.setEditable(True)
    targets.addItem("请核实后选择对应记录", "")
    indexed = {}
    for k, x in state["entries"].items():
        if k != key:
            indexed[k] = f"{x[1][:16]}   {x[5]}   {x[0][:23]}   {cash(x[4])} 元"
    for x in state["details"]:
        k = x.get("对象编号") or x["事件编号"]
        if k != key and k not in state["deleted"] and x["处理结果"] != "已删除" and x["角色"] != "退款":
            indexed.setdefault(
                k,
                f"{x['原始时间'][:16]}  {x['所属成员']}   {x['对方'][:16]} {x['说明'][:18]}   {cash(x['原金额'])} 元",
            )
    candidates = q.get("候选及来源", "")
    for k in sorted(indexed, key=lambda k: k not in candidates):
        targets.addItem(("候选   " if k in candidates else "") + indexed[k] + "   " + k[:9], k)
    v.addWidget(targets)
    keep = QComboBox()
    keep.addItems(["保留下拉框所选流水", "保留当前待核对流水"])
    v.addWidget(keep)
    member = QComboBox()
    for m in h.config["成员"]:
        member.addItem(m["姓名"], m["编号"])
    member.setCurrentText(q["涉及成员"])
    v.addWidget(member)
    direction = QComboBox()
    direction.addItems(["支出", "收入"])
    direction.setCurrentText(q.get("方向", ""))
    when = QLineEdit(q.get("日期", ""))
    when.setPlaceholderText("确认发生日期 YYYY-MM-DD HH:mm")
    versions = QComboBox()
    versions.addItem("请选择实际发生的版本", None)
    for x in state["details"]:
        if key in (x.get("对象编号"), x["事件编号"]):
            versions.addItem(
                f"{x['原始时间']}   {cash(x['原金额']) if x['原金额'] is not None else '—'}    {x['状态']}   {x['文件摘要'][:8]} 第{x['行号']}行",
                x["版本编号"],
            )
    for w in (direction, when, versions):
        v.addWidget(w)
    summary = label("", "hint")
    summary.setWordWrap(True)
    v.addWidget(summary)
    needs = [
        "关联已有流水",
        "关联退款",
        "指定合并主记录",
        "指定重复行的主单",
        "指定代付对应的消费单",
        "采信指定版本",
    ]

    def refresh():
        act = opts.currentData()
        targets.setVisible(act in needs and act != "采信指定版本")
        versions.setVisible(act == "采信指定版本")
        member.setVisible(act in ("指定成员", "确认独立收支"))
        direction.setVisible(act == "确认独立收支")
        when.setVisible(act == "确认独立收支")
        t = targets.currentData()
        a = state["entries"].get(key)
        b = state["entries"].get(t)
        keep.setVisible(bool(a and b and act in ("关联已有流水", "指定合并主记录")))
        retain_current = bool(a and b and keep.currentIndex())
        removed = t if retain_current else key
        impact = ("保留当前流水。" if retain_current else "保留所选流水。") + (
            "另一笔已归档，将提示移除更正。"
            if state["archived"].get(removed)
            else "未归档的重复流水不再追加。"
        )
        if state.get("version") == 3:
            row = state["entries"].get(removed)
            impact = "仅保留一笔。" + (
                f"预计{row[2]}减少 {cash(row[4])} 元。" if row and a and b else "不会把两笔金额相加。"
            )
        summary.setText(
            impact
            + "\n"
            + "\n".join(
                "  ·  ".join(str(v) if n != 4 else cash(v) for n, v in enumerate(x)) for x in (a, b) if x
            )
            if act in ("关联已有流水", "指定合并主记录")
            else "保存后重新核算并刷新当前列表。"
        )

    opts.currentIndexChanged.connect(refresh)
    keep.currentIndexChanged.connect(refresh)
    targets.currentIndexChanged.connect(refresh)
    refresh()
    controls(v, d, "预览影响" if state.get("version") == 3 else "确认并重算")
    while d.exec():
        act = opts.currentData()
        op = {"对象编号": key, "证据指纹": q["证据指纹"], "动作": act, "启用": True}
        if act == "采信指定版本":
            if not versions.currentData():
                QMessageBox.warning(d, "未选目标", "请选择实际发生的版本。")
                continue
            op["目标编号"] = versions.currentData()
        elif act in needs:
            t = targets.currentData()
            if targets.currentText() != targets.itemText(targets.currentIndex()) or not t:
                QMessageBox.warning(d, "未选目标", "请从下拉列表选择对应的记录。")
                continue
            op["目标编号"] = t
            if act in ("指定合并主记录", "关联已有流水"):
                op["主记录"] = (
                    key if keep.currentIndex() and key in state["entries"] and t in state["entries"] else t
                )
        if act in ("指定成员", "确认独立收支"):
            op["成员编号"] = member.currentData()
        if act == "确认独立收支":
            op.update(日期=when.text(), 方向=direction.currentText())
        if act == "排除":
            op["说明"] = "人工核对排除"
        if act in ("补齐原件", "单笔改分类", "关联整组订单"):
            QMessageBox.information(
                d, "需要更多信息", "请补齐缺失原件。分类冲突可在全部流水中手动改类，或在设置中调整规则。"
            )
            return
        if state.get("version") == 3:
            h.preview_decision(op)
        else:
            h.commit("run", decisions=[op])
        return
