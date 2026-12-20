"""Desktop orchestration. All book I/O and calculation runs through the same worker."""

import json
from pathlib import Path

from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QLabel, QMessageBox, QSizePolicy, QStackedWidget

from . import database as db
from . import management, panels
from .dialogs import PendingDialog, button, open_path
from .overview import Dashboard
from .portable import Portable
from .records import Records
from .surface import art
from .ui import Window, read_preview


class Desktop(Window):
    ledger_type = Portable
    records_type = Records
    dashboard_type = Dashboard
    receipt_type = panels.Receipt
    report = db.REPORT

    def __init__(self, root):
        self.ready = False
        super().__init__(root)
        self.resize(1210, 792)
        self.setMinimumSize(1020, 660)
        self.state = db.fresh()
        self.broken = ""
        self.backup_time = "尚无备份"
        self.pages = QStackedWidget()
        layout = self.centralWidget().layout()
        layout.removeWidget(self.main)
        layout.addWidget(self.pages, 1)
        self.records = self.records_type(self)
        self.overview_page = self.dashboard_type(self)
        self.receipt = self.receipt_type(self)
        for page in (self.overview_page, self.main, self.records, self.receipt):
            self.pages.addWidget(page)
        self.rail.setFixedWidth(188)
        nav = self.rail.layout()
        self.setStyleSheet(
            self.styleSheet()
            + """
        QWidget#rail QPushButton {padding:9px 11px}
        QStatusBar{background:#e8f1ef;color:#23574e;font-size:13px;}
        QStatusBar::item{border:0;}
        """
        )

        def item(name, glyph, index, fn):
            b = button("  " + name)
            b.setIcon(QIcon(art(glyph)))
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.clicked.connect(lambda: fn())
            nav.insertWidget(index, b)
            return b

        self.dash_button = item("家庭概览", "brand", 1, self.go_home)
        self.list_button = item("全部流水", "book", 2, self.show_records)
        self.review_nav = item("待核对", "check", 5, self.review)
        self.stat_button = item("统计分析", "settings", 7, self.statistics)
        self.manage_button = item("账本管理", "folder", nav.indexOf(self.config_button), self.manage)
        self.navigation = [self.dash_button, self.home_button, self.list_button, self.history_button]
        for b, fn in [
            (self.home_button, self.show_import),
            (self.manual_button, self.records.new_entry),
            (self.report_button, self.open_total),
            (self.folder_button, self.data_folder),
        ]:
            b.clicked.disconnect()
            b.clicked.connect(lambda checked=False, cb=fn: cb())
        self.manual_button.setText("  记一笔")
        self.report_button.setText("  全量 Excel")
        self.history_button.setText("  历史与日志")
        for w in self.rail.findChildren(QLabel):
            if "v0.1" in w.text():
                w.setText("   本地离线    /    v0.2")
        self.statusBar().setSizeGripEnabled(False)
        self.retry_export = button("刷新导出", "link")
        self.retry_export.clicked.connect(lambda: self.commit("retry"))
        self.statusBar().addPermanentWidget(self.retry_export)
        self.retry_export.hide()
        self.template_button = button("Excel 补录")
        self.template_button.clicked.connect(lambda: management.template(self))
        self.main.layout().itemAt(0).layout().insertWidget(2, self.template_button)
        self.shortcuts = []
        for key, fn in (
            ("Ctrl+N", self.records.new_entry),
            ("Ctrl+F", self.find_record),
            ("Ctrl+E", self.export_dialog),
            ("F5", self.refresh),
        ):
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(lambda cb=fn: cb() if not self.worker and not self.broken else None)
            self.shortcuts.append(sc)
        self.ready = True
        self._select(self.overview_page, self.dash_button)
        self._preferences()
        self.refresh()

    def _preferences(self):
        try:
            prefs = json.loads((self.root / db.PREFS).read_text(encoding="utf8"))
            self.resize(
                max(1070, min(int(prefs.get("宽度", 1210)), 1800)),
                max(690, min(int(prefs.get("高度", 792)), 1120)),
            )
        except OSError, ValueError, TypeError, AttributeError:
            pass

    def closeEvent(self, event):
        if not self.worker and not self.broken and self.ledger.exists():
            management.remember_size(self)
        super().closeEvent(event)

    def _select(self, page, nav):
        for b in self.navigation:
            b.setObjectName("active" if b is nav else "")
            b.style().unpolish(b)
            b.style().polish(b)
        self.pages.setCurrentWidget(page)

    def go_home(self):
        self.overview_page.reload()
        self._select(self.overview_page, self.dash_button)

    def show_records(self):
        self.records.reload(self.state)
        self._select(self.records, self.list_button)

    def find_record(self):
        self.show_records()
        self.records.search.setFocus()

    def show_import(self):
        self._select(self.main, self.home_button)

    def add_files(self, paths):
        if self.broken:
            self.message(self.broken)
            return
        self.show_import()
        super().add_files(paths)

    def busy(self, running, msg=""):
        super().busy(running, msg)
        self.pages.setDisabled(running)
        self.retry_export.setDisabled(running)
        if running:
            self.message(msg)

    def message(self, text):
        super().message(text)
        if getattr(self, "ready", False):
            self.statusBar().showMessage(text.replace("\n", "   "))
            self.statusBar().setToolTip(text)

    def _accept(self, state, files=None, text="", backup_time=None):
        self.state = state
        self.revision = state["revision"]
        self.config = state["config"]
        if files is not None:
            self.files = files
        if backup_time is not None:
            self.backup_time = backup_time
        self.setWindowTitle(f"家庭记账   ·   {self.root}")
        self.folder_button.setToolTip(str(self.root / "data"))
        self.output_button.setToolTip(str(self.root / db.OUTPUT))
        broken = bool(self.broken)
        for b in self.rail.findChildren(type(self.manage_button)):
            b.setEnabled(not broken or b in (self.manage_button, self.dash_button, self.folder_button))
        self.render()
        self.review_nav.setText("  待核对" + (f"   {state['issues']}" if state["issues"] else ""))
        count = sum(map(len, state["pending"].values()))
        self.pending_button.setText("  待归档" + (f"   {count}" if count else ""))
        self.retry_export.setVisible(bool(state["stale"]))
        if state["stale"]:
            self.report_button.setEnabled("全量账本" not in state["stale"])
            reason = next(iter(state.get("export_errors", {}).values()), "")
            text = (
                (text + "  " if text else "")
                + "账已保存，Excel 未更新。旧清单已过期，请关闭文件并刷新导出。 "
                + reason
            )
        if self.pages.currentWidget() == self.records:
            self.records.reload(state)
        if self.pages.currentWidget() == self.overview_page:
            self.overview_page.reload()
        if self.pages.currentWidget() == self.receipt:
            self.receipt.reload()
        if broken:
            self.run_button.setEnabled(False)
            self.go_home()
        if text:
            self.message(text)
        elif self.pages.currentWidget() != self.main:
            self.message(f"本地账本   ·   共 {len(state['entries']):,} 笔     |     {self.root}")

    def refresh(self, paths=None, message="", after=None):
        if not self.ready:
            return
        paths = list(dict.fromkeys(self.files if paths is None else paths))
        ledger = self.ledger

        def task(progress):
            return read_preview(ledger, paths, progress), management.latest(ledger.root)

        def done(pair):
            (state, _, _, files), backup_time = pair
            self.broken = ""
            self._accept(state, files, message, backup_time)
            if after:
                after()

        def fail(exc):
            if self.revision is None:
                self.broken = str(exc)
                self._accept(db.fresh(), {}, self.broken)

        self.work("正在读取账本", task, done, fail)

    def commit(self, method, *args, **kwargs):
        if self.worker:
            return
        ledger = self.ledger
        editor = kwargs.pop("_editor", None)
        command = getattr(ledger, method)
        if method in (
            "run",
            "edit",
            "edit_many",
            "add",
            "delete",
            "resolve",
            "export",
            "finance",
            "rules",
            "reverse",
            "exclude",
            "include",
            "edit_rule",
            "identity",
        ):
            kwargs.setdefault("expected", self.revision)

        def task(progress):
            if method == "run":
                kwargs["progress"] = progress
            result = command(*args, **kwargs)
            if method == "export" and getattr(ledger, "modern", False) and ledger.exists():
                result = (result, ledger.state())
            return result, management.latest(ledger.root)

        def complete(pair):
            result, latest = pair
            if editor is not None:
                editor.accept()
            if isinstance(result, tuple):
                result, state = result
                self._accept(state, backup_time=latest)
            if isinstance(result, Path):
                self.backup_time = latest
                self.message(f"已保存到 {result}")
                if method == "export" and management.auto_open(ledger.root):
                    open_path(result, self)
                if self.pages.currentWidget() == self.overview_page:
                    self.overview_page.reload()
                return
            if kwargs.get("bills"):
                self.files.clear()
                self.members.clear()
                self.choices.clear()
            show_result = (
                method == "run"
                and result.get("report_id")
                and result.get("report_id") != self.state.get("report_id")
            )
            note = {
                "confirm": "归档已确认",
                "undo": "已撤销最近确认",
                "retry": "已刷新导出",
                "create": "空账本已建立",
                "delete": "流水已删除",
                "restore_group": "已找回旧版，核实后再确认",
            }.get(method, "已保存")
            self._accept(result, text=result.pop("preference_error", note), backup_time=latest)
            if show_result:
                self.last_receipt()

        def fail(exc):
            text = str(exc)
            if method in ("confirm", "undo", "restore_group", "lock_group"):
                self.refresh(message=text)
            else:
                self.message("操作未完成。" + text)
            if "没有有效输入" not in text:
                QMessageBox.warning(editor or self, "操作未完成", text)

        self.work("正在处理，请稍候", task, complete, fail)

    def calculate(self, **options):
        self.commit("run", **options)

    def recalc(self):
        if not self.ledger.exists():
            self.commit("create")
        else:
            self.calculate()

    def render(self):
        super().render()
        if self.ledger.exists():
            self.recalc_button.setText("用已有账单重算")
            self.recalc_button.setEnabled(True)
        self.review_button.setText("处理待核对")
        self.review_button.setVisible(bool(self.state["issues"]))

    def manual(self, action, members=()):
        if members:
            self.commit("run", members=list(members))
        else:
            self.records.new_entry()

    def pending(self):
        dialog = PendingDialog(self.state, self.root, self, self.ledger)
        if dialog.exec() and dialog.command:
            method, args = dialog.command
            self.commit(method, *args)
        else:
            self.refresh()

    def edit_config(self):
        management.settings(self)

    def manage(self):
        management.manage(self)

    def data_folder(self):
        open_path(self.root / "data" if (self.root / "data").is_dir() else self.root, self)

    def export_dialog(self):
        management.export_dialog(self)

    def pick_book(self):
        management.pick_book(self)

    def migrate_book(self):
        management.migrate_book(self)

    def restore_book(self):
        management.restore_book(self)

    def history_folder(self):
        panels.logs(self)

    def review(self):
        panels.review(self)

    def statistics(self):
        panels.stats(self)

    def open_total(self):
        if "全量账本" in self.state["stale"] or not (self.root / db.REPORT).exists():
            self.commit("retry")
        else:
            open_path(self.root / db.REPORT, self)

    def last_receipt(self):
        if self.state.get("report_id"):
            self.receipt.reload()
            self._select(self.receipt, self.history_button)
        else:
            self.message("暂无导入报告。")

    def open_book(self, path):
        path = Path(path).resolve()
        if path.name in ("data", "app", "config") and (path.parent / db.DB).exists():
            path = path.parent
        if self.files and not self.ask("切换账本", "尚有导入预览，确定放弃本次预览？"):
            return
        ledger = self.ledger_type(path)

        def read(progress):
            if not ledger.exists():
                raise ValueError("请选择包含 data/ledger.db 的账本目录。旧版请使用迁移功能。")
            return ledger.state(), management.latest(path)

        def done(result):
            self.ledger = ledger
            self.root = ledger.root
            self.broken = ""
            self.choices.clear()
            self.members.clear()
            self.overview_page.month = ""
            self._accept(result[0], {}, backup_time=result[1])
            self.go_home()
            self._preferences()

        self.work("正在核对账本", read, done, lambda e: QMessageBox.warning(self, "切换失败", str(e)))
