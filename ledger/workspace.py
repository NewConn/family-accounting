"""Main 0.3 window and page routing."""

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QShortcut
from PySide6.QtWidgets import QFileDialog, QLabel, QMessageBox, QScrollArea, QSizePolicy

from .activity import History, Receipt, Review
from .browse import Browse
from .desktop import Desktop
from .dialogs import label
from .edition import Edition
from .home import Home
from .overview import action
from .share import ExportDialog
from .surface import art


class Workspace(Desktop):
    ledger_type = Edition
    records_type = Browse
    receipt_type = Receipt
    dashboard_type = Home

    def __init__(self, root):
        self.routes = {}
        self.import_origin = None
        self.last_root = None
        self.seen_notice = set()
        super().__init__(root)
        self.setStyleSheet(
            self.styleSheet()
            + """
        QWidget#rail QPushButton { padding:6px 11px; min-height:21px; }
        QWidget#rail QPushButton#new {background:#1b756b;color:white;font-weight:600;padding:9px 13px;}
        QWidget#rail QPushButton#new:hover {background:#248779;}
        QWidget#rail QLabel#caption {color:#91b8ae;font-size:12px;padding:6px 10px 1px 10px}
        QTabWidget::pane {border:1px solid #dce6e7; background:white;border-radius:8px;}
        QTabBar::tab {padding:10px 14px;background:transparent;color:#567173;border-bottom:3px solid transparent;}
        QTabBar::tab:selected {color:#07665e;border-bottom:3px solid #0a776b;font-weight:600;}
        QTabBar::tab:hover {background:#e6f4ef;}
        QScrollBar:vertical {width:12px;}
        """
        )
        self.setup_nav()
        self.retry_export.hide()
        self.run_button.setText("一键整理")
        self.archive_button.hide()
        self.output_button.hide()
        for w in self.main.findChildren(QLabel):
            if w.text() == "待归档":
                w.setText("已导入文件")
        self.step = label("1   选择账单         2   确认信息         3   查看整理结果", "hint")
        self.main.layout().insertWidget(1, self.step)
        self.origin_button = action("返回账单完整性", self.back_to_coverage, "link")
        self.origin_button.hide()
        self.main.layout().itemAt(0).layout().insertWidget(1, self.origin_button)
        self.shortcuts.append(QShortcut("Ctrl+I", self, activated=self.show_import))
        self.shortcuts.append(
            QShortcut(
                "Esc",
                self.records,
                activated=self.records.dismiss,
                context=Qt.WidgetWithChildrenShortcut,
            )
        )
        self.routes.update(
            {
                self.overview_page: self.dash_button,
                self.records: self.list_button,
                self.main: self.home_button,
                self.receipt: self.history_button,
            }
        )
        self._select(self.overview_page, self.dash_button)
        self.pages.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)

    def setup_nav(self):
        nav = self.rail.layout()
        nav.setSpacing(3)
        nav.setContentsMargins(13, 12, 13, 12)
        nav.itemAt(0).layout().setContentsMargins(9, 6, 0, 14)
        for i in reversed(range(1, nav.count())):
            item = nav.takeAt(i)
            if item.widget():
                item.widget().hide()
        self.navigation = []
        self.history_button.setText("  历史记录")
        self.manual_button.setObjectName("new")
        self.manual_button.setText("  记一笔")
        self.report_button.setText("")
        self.pending_button.setText("")
        self.archive_button.setText("")
        self.assets_nav = action("  资产管理", self.show_assets)
        self.loans_nav = action("  借贷管理", self.show_loans)
        self.cover_nav = action("  账单完整性", self.show_coverage)
        for b, icon in [
            (self.manual_button, "edit"),
            ("日常记账", ""),
            (self.dash_button, "home"),
            (self.list_button, "book"),
            (self.home_button, "import"),
            (self.review_nav, "check"),
            ("家庭财务", ""),
            (self.assets_nav, "assets"),
            (self.loans_nav, "loans"),
            (self.stat_button, "stats"),
            ("数据管理", ""),
            (self.cover_nav, "calendar"),
            (self.history_button, "clock"),
            (self.manage_button, "folder"),
            (None, ""),
            (self.config_button, "settings"),
        ]:
            if b is None:
                nav.addStretch()
            elif isinstance(b, str):
                nav.addWidget(label(b, "caption"))
            else:
                b.setIcon(QIcon(art(icon)))
                b.setIconSize(QSize(19, 19))
                b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                nav.addWidget(b)
                b.show()
                if b != self.manual_button:
                    self.navigation.append(b)
        nav.addWidget(label("本地离线    /    v0.3", "caption"))
        rail = QScrollArea()
        rail.setWidgetResizable(True)
        rail.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        rail.setFixedWidth(188)
        self.rail.setMinimumWidth(160)
        self.rail.setMaximumWidth(188)
        rail.setWidget(self.rail)
        rail.setStyleSheet("QScrollArea {background:#123937;border:0;}")
        self.centralWidget().layout().insertWidget(0, rail)

    def _accept(self, state, files=None, text="", backup_time=None):
        page = self.pages.currentWidget()
        switched = self.last_root != self.root or self.state.get("book_id") != state.get("book_id")
        self.last_root = self.root
        if switched:
            self._clear_import_origin()
            self.records.origin = None
            self.records.raw = None
            self.records.focus_key = None
            self.records.limited = None
            if hasattr(self.records, "state"):
                del self.records.state
            self.records.dismiss()
            self.receipt.key = None
            for p in list(self.routes):
                if p not in (self.main, self.records, self.overview_page, self.receipt):
                    self.pages.removeWidget(p)
                    self.routes.pop(p)
                    p.deleteLater()
            if page not in self.routes:
                self._select(self.overview_page, self.dash_button)
        super()._accept(state, files, text, backup_time)
        from .periods import gap_count

        gaps = gap_count(state)
        self.cover_nav.setText("  账单完整性" + (f"   {gaps}" if gaps else ""))
        self.pending_button.setText("")
        if page in self.routes and page not in (self.main, self.records, self.overview_page, self.receipt):
            page.reload()
        if state.get("legacy_notice") and state["book_id"] not in self.seen_notice:
            self.seen_notice.add(state["book_id"])
            self.message("旧版有尚未处理的清单。请在原目录核实，旧账不会自动补发。")

    def render(self):
        super().render()
        self.todo_count.setText(str(len(self.state["files"])))
        self.output_button.hide()
        self.archive_button.hide()
        if not self.files:
            self.location.setText(
                "账本在本机保存，导出副本不会回写。"
                if self.state["entries"]
                else "已有旧账？可以载入六列历史账。"
            )
        self._update_import_step()

    def _update_import_step(self):
        if hasattr(self, "step") and not self.import_origin:
            self.step.setText(
                "✓  已选文件          2   确认信息          3   查看整理结果"
                if self.files
                else "1   选择账单          2   确认信息          3   查看整理结果"
            )

    def closeEvent(self, event):
        if not self.worker and not self.broken:
            self.records.remember()
        super().closeEvent(event)

    def submit_form(self, editor, method, *args, **kwargs):
        self.commit(method, *args, _editor=editor, **kwargs)

    def _page(self, cls, nav):
        for p in self.routes:
            if isinstance(p, cls):
                return p
        page = cls(self)
        self.pages.addWidget(page)
        self.routes[page] = nav
        return page

    def visit(self, p):
        if self.worker:
            return
        p.reload()
        self._select(p, self.routes[p])

    def show_records(self):
        self.records.origin = None
        super().show_records()

    def drill(self, filters, origin):
        self.show_records()
        self.records.drill(filters, origin)

    def return_to(self, p):
        if p in self.routes:
            self.visit(p)
        else:
            self.go_home()

    def find_record(self):
        if search := getattr(self.pages.currentWidget(), "search", None):
            search.setFocus()
            search.selectAll()
        else:
            super().find_record()

    def preview_decision(self, op):
        from copy import deepcopy

        from .edition import trial
        from .exports import amount
        from .records import yuan

        s = self.state
        key = op["对象编号"]

        def task(progress):
            cfg = deepcopy(s["config"])
            if op["动作"] == "停用决定":
                for prior in cfg["核对决定"]:
                    if prior["对象编号"] == key:
                        prior["启用"] = False
            else:
                cfg["核对决定"].append(op)
            return trial(s, cfg)

        def done(result):
            impact = []
            for side in ("收入", "支出"):
                diff = amount(result.entries.values(), side) - amount(s["entries"].values(), side)
                impact.append(f"{side}  {('+' if diff > 0 else '') + yuan(diff)} 元")
            affected = sum(
                s["entries"].get(k) != result.entries.get(k)
                for k in s["entries"].keys() | result.entries.keys()
            )
            pending = next((q for q in result.issues if q["对象编号"] == key), None)
            if pending and op["动作"] != "停用决定":
                QMessageBox.information(
                    self, "这项仍需核对", pending["原因"] + "。当前选择未保存，请核实凭证后重试。"
                )
                return
            msg = (
                f"{op['动作']}   ·   影响 {affected} 笔流水\n"
                + "      ".join(impact)
                + f"\n全账待核对   {s['issues']} → {len(result.issues)} 项"
            )
            if self.ask("确认核对结果", msg):
                self.commit("run", decisions=[op], expected=s["revision"])

        self.work(
            "正在试算本次决定对总账的影响",
            task,
            done,
            lambda e: QMessageBox.warning(self, "无法试算", str(e)),
        )

    def review(self, ids=None):
        p = self._page(Review, self.review_nav)
        p.ids = set(ids) if ids else None
        p.idx = 0
        p.group.setCurrentIndex(0)
        self.visit(p)

    def history_folder(self):
        self.visit(self._page(History, self.history_button))

    def history(self):
        path = QFileDialog.getOpenFileName(self, "载入六列历史账", "", "Excel (*.xlsx)")[0]
        if path and self.ask(
            "载入历史账",
            f"{path}\n「汇总」会作为初始历史载入本地账本，不列为本次新增。只能初始化一次，确认继续？",
        ):
            self.calculate(history=Path(path))

    def last_receipt(self, key=None):
        self.receipt.key = key or self.state.get("report_id")
        if self.receipt.key:
            self.visit(self.receipt)

    def show_assets(self):
        from .finance_ui import Assets

        self.visit(self._page(Assets, self.assets_nav))

    def show_loans(self):
        from .finance_ui import Loans

        self.visit(self._page(Loans, self.loans_nav))

    def show_trend(self):
        self.show_assets()
        self.pages.currentWidget().show_trend()

    def statistics(self):
        from .insights import Stats

        self.visit(self._page(Stats, self.stat_button))

    def _clear_import_origin(self):
        self.import_origin = None
        self.origin_button.hide()
        self.step.setToolTip("")
        self.step.setWordWrap(False)
        self._update_import_step()

    def _select(self, page, nav):
        if self.import_origin and (
            page not in (self.main, self.receipt)
            or (page is self.main and self.pages.currentWidget() is self.receipt)
        ):
            self._clear_import_origin()
        super()._select(page, nav)

    def import_from_coverage(self, origin, hint):
        self.import_origin = origin
        self.origin_button.show()
        self.step.setText("补导提示   " + hint.replace("\n", " ")[:68])
        self.step.setToolTip(hint)
        self.step.setWordWrap(True)
        self.show_import()

    def back_to_coverage(self):
        self.show_coverage()

    def show_coverage(self):
        from .insights import Coverage

        self.visit(self._page(Coverage, self.cover_nav))

    def edit_config(self):
        from .rules_ui import Settings

        self.visit(self._page(Settings, self.config_button))

    def export_dialog(self):
        page = self.pages.currentWidget()
        if not self.ledger.exists():
            self.message("请先新建或打开账本。")
            return
        try:
            if page is self.records and self.records.extra.currentIndex() == 3:
                self.message("不计收支的流水可在全账的处理明细中查看。")
                return
            selection = page.visible_keys() if hasattr(page, "visible_keys") else None
            options = page.export_options() if hasattr(page, "export_options") else None
            report = page.key if page is self.receipt else None
            ExportDialog(self, selection, options, report).exec()
        except ValueError as e:
            QMessageBox.warning(self, "请检查导出内容", str(e))
