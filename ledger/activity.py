"""Review and time-stamped reports. Keep old batch snapshots separate from today's rows."""

from collections import Counter

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .dialogs import ReviewDialog, body, label
from .overview import action, purge, title
from .panels import decision, table
from .records import describe, yuan
from .share import ExportDialog
from .surface import frame


def page(widget, caption):
    widget.caption = caption
    v = QVBoxLayout(widget)
    v.setContentsMargins(24, 20, 24, 18)
    v.setSpacing(12)
    head = QHBoxLayout()
    head.addWidget(label(caption, "title"))
    head.addStretch()
    v.addLayout(head)
    return v, head


def kind(q):
    reason = q["原因"] + q["建议动作"]
    return next((term for term in ("退款", "重复", "转账", "代付", "历史") if term in reason), "其他")


class Review(QWidget):
    def __init__(self, h):
        super().__init__()
        self.h = h
        self.ids = None
        self.v, head = page(self, "待核对")
        self.group = QComboBox()
        self.group.addItems(["全部问题", "退款", "重复", "转账", "代付", "历史", "其他"])
        self.group.currentIndexChanged.connect(self.reload)
        head.addWidget(self.group)
        self.more = action("查看全账", self.reset, "link")
        head.addWidget(self.more)
        self.multi = action("批量确认历史漏记", self.batch)
        head.addWidget(self.multi)
        head.addWidget(action("核对记录", self.config))
        self.note = label("", "hint")
        self.v.addWidget(self.note)
        self.row = QHBoxLayout()
        self.v.addLayout(self.row, 1)
        self.idx = 0

    def config(self):
        self.h.edit_config()
        self.h.pages.currentWidget().tabs.setCurrentIndex(5)

    def reset(self):
        self.ids = None
        self.idx = 0
        self.group.setCurrentIndex(0)
        self.reload()

    def batch(self):
        d = ReviewDialog(self.h.state["review"], self)
        if d.exec() and d.selected():
            self.h.commit("run", missing=d.selected())

    def reload(self):
        s = self.h.state
        self.more.setVisible(self.ids is not None)
        self.multi.setVisible(bool(s.get("review")) and self.ids is None)
        self.qs = [
            q
            for q in s["questions"]
            if (not self.group.currentIndex() or kind(q) == self.group.currentText())
            and (self.ids is None or q["对象编号"] in self.ids)
        ]
        purge(self.row)
        if not self.qs:
            self.note.setText("当前范围内没有待核对事项。")
            self.row.addStretch()
            return
        self.note.setText(f"{len(self.qs)} 项   ·   涉及金额仅供核对，不可重复相加。跳过不会修改账本。")
        rows = [
            [
                str(q.get("日期", ""))[:10],
                q["涉及成员"],
                kind(q),
                yuan(q["涉及金额"]) if q.get("涉及金额") else "—",
            ]
            for q in self.qs
        ]
        t = self.table = table(["日期", "成员", "类型", "涉及金额"], rows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        self.row.addWidget(t, 10)
        box, v = frame("panel", True, 15, 10)
        self.row.addWidget(box, 11)
        self.reason = label("", "section")
        self.reason.setWordWrap(True)
        v.addWidget(self.reason)
        self.evidence = QPlainTextEdit()
        self.evidence.setReadOnly(True)
        v.addWidget(self.evidence, 1)
        bar = QHBoxLayout()
        bar.addWidget(action("跳过", self.skip))
        bar.addStretch()
        bar.addWidget(action("核对并继续", self.resolve, "primary"))
        v.addLayout(bar)
        t.itemSelectionChanged.connect(self.show_evidence)
        t.cellDoubleClicked.connect(lambda *_: self.resolve())
        t.selectRow(min(self.idx, len(rows) - 1))

    def show_evidence(self):
        self.idx = max(0, self.table.currentRow())
        q = self.qs[self.idx]
        k = q["对象编号"]
        s = self.h.state
        current = s["entries"].get(k)
        self.reason.setText(q["原因"])
        facts = [
            q["平台"] + "  ·  " + q.get("日期", ""),
            "当前已计入  " + describe(current) if current else "当前疑点未单独计入",
            "",
            "建议  " + q["建议动作"],
            q.get("候选及来源", ""),
        ]
        if k in s["conflicts"]:
            c = s["conflicts"][k]
            facts.extend(["", f"手改金额 {yuan(c['current'])}，平台净额 {yuan(c['net'])}"])
        for d in s["details"]:
            if k in (d.get("对象编号"), d["事件编号"]):
                facts.extend(
                    [
                        "",
                        d["原始时间"] + "   " + d["平台"],
                        d["对方"] + "   " + d["说明"],
                        "原金额  " + yuan(d["原金额"]) if d["原金额"] is not None else "金额未知",
                        d.get("原因", ""),
                    ]
                )
        self.evidence.setPlainText("\n".join(facts))

    def skip(self):
        self.table.selectRow((self.idx + 1) % len(self.qs))

    def resolve(self):
        q = self.qs[self.idx]
        if q["对象编号"] in self.h.state["conflicts"]:
            self.h.records.resolve_entry(q["对象编号"])
        else:
            decision(self.h, q)


def details(h, key, undo=False):
    s = h.state
    r = s["batches"][key]
    d = QDialog(h)
    d.resize(850, 540)
    v = body(d, r["kind"], r["time"].replace("T", " ") + "   ·   当时的六列数据")
    info = QPlainTextEdit()
    info.setReadOnly(True)
    rows = []
    for x in r["new"].values():
        rows.append("新增   " + describe(x))
    for a, b in r["changes"].values():
        rows.extend(["原值   " + describe(a), "改为   " + describe(b), ""])
    if r.get("disputes"):
        rows.append(f"暂缓增量   {len(r['disputes'])} 笔")
    info.setPlainText("\n".join(rows) or "本次操作没有改变已入账的六列。")
    v.addWidget(info)
    bar = QHBoxLayout()
    if undo and key in s.get("undo_log", {}) and not s["undo_log"][key].get("reversed"):
        bar.addWidget(action("撤销这次操作", lambda: d.done(2)))
    bar.addStretch()
    bar.addWidget(action("关闭", d.accept))
    v.addLayout(bar)
    if d.exec() == 2 and h.ask(
        "确认撤销", f"恢复以上操作前的状态，重新核算 {len(r['changes'])} 笔变动。已导出的文件不变。"
    ):
        h.commit("reverse", key)


class History(QWidget):
    def __init__(self, h):
        super().__init__()
        self.h = h
        v, head = page(self, "历史记录")
        head.addWidget(action("导出 Excel", h.export_dialog))
        self.tabs = QTabWidget()
        v.addWidget(self.tabs, 1)
        v.addWidget(label("双击查看详情。导出记录仅表示本地生成过文件，请自行核对外部进度。", "hint"))

    def reload(self):
        s = self.h.state
        i = self.tabs.currentIndex()
        while self.tabs.count():
            w = self.tabs.widget(0)
            self.tabs.removeTab(0)
            w.deleteLater()

        def add(name, headers, rows, fn=None):
            t = table(headers, rows)
            if fn:
                t.cellDoubleClicked.connect(lambda i, j: fn(i))
            self.tabs.addTab(t, name)
            return t

        ids = list(reversed(s["reports"]))
        add(
            "导入报告",
            ["时间", "读取行数", "新增笔数", "旧账变更", "当时待核对"],
            [
                [r["time"].replace("T", " "), r["本次读取"], r["本次新增"], r["本次变更"], r["待核对"]]
                for r in map(s["reports"].get, ids)
            ],
            lambda i: self.h.last_receipt(ids[i]),
        )
        keys = list(reversed(s["batches"]))
        add(
            "流水操作",
            ["时间", "操作", "新增", "变更", "操作编号"],
            [
                [r["time"].replace("T", " "), r["kind"], len(r["new"]), len(r["changes"]), k[-6:]]
                for k in keys
                for r in [s["batches"][k]]
            ],
            lambda i: details(self.h, keys[i], True),
        )
        actions = list(reversed(s.get("activity", [])))
        add(
            "财务及账户操作",
            ["时间", "操作", "对象"],
            [
                [a["time"].replace("T", " "), OPS.get(a["kind"], a["kind"]), str(a["ref"])[:12]]
                for a in actions
            ],
            lambda i: self.show_finance(actions[i]),
        )
        exports = list(reversed(s.get("exports", [])))
        t = add(
            "导出历史",
            ["时间", "工作表", "条数", "范围", "文件位置"],
            [
                [
                    r["time"].replace("T", " "),
                    "、".join(r["sheets"]),
                    r["count"],
                    r.get("scope") or "、".join(r.get("batches", [])),
                    r["path"],
                ]
                for r in exports
            ],
            lambda j: self.open(exports[j]),
        )
        t.horizontalHeader().setSectionResizeMode(4, QHeaderView.Interactive)
        t.setColumnWidth(4, 280)
        self.tabs.setCurrentIndex(max(0, i))

    def show_finance(self, row):
        if row["kind"] == "成员与账户":
            self.h.edit_config()
            self.h.pages.currentWidget().tabs.setCurrentIndex(1)
            return
        data = self.h.state["finance"]
        logs = data.get("log", [])
        action = next(
            (
                a
                for a in reversed(logs)
                if a["id"] == row["ref"] and a["command"]["op"] == row["kind"] and a["at"] == row["time"]
            ),
            None,
        )
        if not action:
            self.h.message("请到资产或借贷管理查看当时的记录。")
            return
        d = QDialog(self)
        v = body(d, OPS.get(row["kind"], "财务操作"), row["time"].replace("T", " "))
        info = QPlainTextEdit()
        info.setReadOnly(True)
        lines = []
        for section, x in (("操作内容", action["command"]), ("变更前", action.get("before"))):
            if not x:
                continue
            lines.append(section)
            for key, caption in [
                ("name", "名称"),
                ("member", "持有人"),
                ("bank", "机构"),
                ("account", "账户"),
                ("category", "分类"),
                ("side", "类型"),
                ("date", "日期"),
                ("amount", "金额"),
                ("interest", "利息"),
                ("note", "备注"),
                ("reason", "原因"),
            ]:
                if x.get(key) is not None and x[key] != "":
                    val = yuan(x[key]) if key in ("amount", "interest") else str(x[key])
                    lines.append(f"{caption}    {val}")
            if "values" in x:
                lines.append(f"盘点项目    {len(x['values'])} 项")
        info.setPlainText("\n".join(lines))
        v.addWidget(info)
        d.resize(490, 420)
        d.exec()

    def open(self, r):
        from .dialogs import open_path

        if self.h.ask("打开历史副本", f"文件可能已在外部更新。\n{r['path']}\n确认打开？"):
            open_path(r["path"], self)


OPS = {
    "product": "新增产品",
    "edit_product": "修改产品",
    "close": "结清停用",
    "balance": "更新余额",
    "snapshot": "资产盘点",
    "draft": "盘点草稿",
    "loan": "登记借据",
    "payment": "登记还款",
    "edit_loan": "修改借据",
    "edit_payment": "修改还款",
    "void_loan": "作废借据",
    "void_payment": "作废还款",
}


class Receipt(QWidget):
    caption = "导入报告"

    def __init__(self, h):
        super().__init__()
        self.h = h
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(24, 22, 24, 20)
        self.v.setSpacing(14)
        self.key = None

    def reload(self):
        s = self.h.state
        purge(self.v)
        if self.key not in s["reports"]:
            return
        r = s["reports"][self.key]
        b = s["batches"].get(r["batch"], {"new": {}, "changes": {}})
        head = QHBoxLayout()
        head.addWidget(label("整理结果", "title"))
        head.addStretch()
        head.addWidget(action("导出 Excel", lambda: ExportDialog(self.h, report=self.key).exec()))
        if self.h.import_origin:
            head.addWidget(action("返回账单完整性", self.h.back_to_coverage, "link"))
        head.addWidget(action("继续导入", self.h.show_import))
        self.v.addLayout(head)
        self.v.addWidget(
            label(
                f"{r['time'].replace('T', ' ')}    ·    读取 {r['本次读取']} 行    新增文件 {r['新增文件']} 份    跳过 {r['跳过文件']} 份    载入历史 {r['历史载入']} 笔",
                "hint",
            )
        )
        strip = QHBoxLayout()
        for side in ("支出", "收入"):
            p, v = frame("panel", True, 15, 5)
            v.addWidget(label(f"新增{side}   {r['新增' + side + '笔数']} 笔", "hint"))
            v.addWidget(title("¥ " + yuan(r["新增" + side]), 23, "#097165", 650))
            v.addWidget(label(f"旧账{side}变动   {r[side + '变动'] / 100:+,.2f} 元", "hint"))
            strip.addWidget(p)
        p, v = frame("panel", True, 15, 5)
        v.addWidget(label("历史变更", "hint"))
        v.addWidget(title(f"{r['本次变更']} 笔", 23, "#193339", 650))
        v.addWidget(label(f"含移除 {r['移除']} 笔，恢复 {r['恢复']} 笔", "hint"))
        strip.addWidget(p)
        self.v.addLayout(strip)
        months = Counter()
        for before, after in b["changes"].values():
            for x, factor in ((before, -1), (after, 1)):
                if x:
                    months[x[1][:7], x[2]] += factor * x[4]
        if months:
            msg = label(
                "历史月份变动    "
                + "    ".join(f"{m}  {side} {v / 100:+,.2f}" for (m, side), v in sorted(months.items())),
                "hint",
            )
            msg.setWordWrap(True)
            self.v.addWidget(msg)
        t = table(
            ["文件", "平台", "总行数", "处理结果", "行数"],
            [[n, p, num, k, c] for n, p, num, stats in r["文件"] for k, c in stats.items()],
        )
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        t.setColumnWidth(0, 258)
        self.v.addWidget(t, 1)
        bar = QHBoxLayout()
        bar.addWidget(action("历史记录", self.h.history_folder, "link"))
        bar.addStretch()
        if b["new"]:
            bar.addWidget(action("查看新增流水", lambda: self.h.drill({"keys": list(b["new"])}, self)))
        if b["changes"]:
            bar.addWidget(action("查看当时变更", lambda: details(self.h, r["batch"])))
        if r.get("疑点"):
            bar.addWidget(
                action(f"核对本次 {len(r['疑点'])} 项", lambda: self.h.review(r["疑点"]), "primary")
            )
        self.v.addLayout(bar)
