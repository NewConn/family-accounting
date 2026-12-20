"""Desktop import and confirmation workflow. Only the GUI thread touches widgets."""

import subprocess
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QTableWidgetItem,
)

from .base import CONFIG, REPORT, empty_state
from .config import load_config
from .dialogs import BindingDialog, PendingDialog, ReviewDialog, body, button, open_path, repair_manual
from .identity import bind, coverage, suggest
from .manual import ManualError
from .model import Bill
from .readers import read_bill
from .service import Ledger
from .sources import MissingOriginal
from .surface import Surface


class Worker(QThread):
    progress = Signal(str)

    def __init__(self, task, parent):
        super().__init__(parent)
        self.task = task
        self.error = None

    def run(self):
        try:
            self.result = self.task(self.progress.emit)
        except Exception as exc:  # noqa: BLE001 - forward all service failures to the GUI thread
            self.error = exc


def read_preview(ledger, paths, progress):
    revision = ledger.revision()
    state = ledger.state()
    config = state.get("config") or load_config(ledger.root)
    files = {}
    for i, path in enumerate(paths, 1):
        progress(f"正在读取 {i} / {len(paths)}   {path.name}")
        try:
            files[path] = read_bill(path)
        except (OSError, ValueError) as exc:
            files[path] = str(exc) or "读取失败，请检查格式"
    if revision != ledger.revision():
        raise ValueError("读取期间账本已变动，请重新选择文件。")
    return state, revision, config, files


def previous_bills(state):
    for item in state["sources"]:
        if item["平台"] not in ("微信", "支付宝"):
            continue
        start, end = item["起始时间"], item["终止时间"]
        yield Bill(
            Path(item["文件名"]),
            item["文件摘要"],
            item["平台"],
            "",
            "",
            start,
            end,
            item.get("导出时间", ""),
            [],
            complete=bool(
                item.get(
                    "完整",
                    start and end and item["范围"] in ("全部", "全部交易") and item["声明笔数"] is not None,
                )
            ),
            member=item["成员"],
            account_id=item["账户编号"],
        )


class Window(Surface):
    ledger_type = Ledger
    report = REPORT

    def __init__(self, root: Path):
        super().__init__()
        self.ledger = self.ledger_type(root)
        self.root = self.ledger.root
        self.worker = None
        self.state = empty_state()
        self.config = {"成员": [], "文件归属": {}}
        self.revision = None
        self.files = {}
        self.bills = []
        self.covered = []
        self.members = []
        self.choices = {}
        self.bindings = {}
        self.setAcceptDrops(True)
        self.setWindowTitle(f"家庭记账   ·   {self.root}")
        self.folder_button.setToolTip(str(self.root))
        self.folder_button.clicked.connect(lambda: open_path(self.root, self))
        self.home_button.clicked.connect(
            lambda: (self.add_button if self.files else self.select_button).setFocus()
        )
        self.select_button.clicked.connect(self.select_files)
        self.add_button.clicked.connect(self.select_files)
        for control in (self.select_button, self.add_button):
            control.setShortcut(QKeySequence.StandardKey.Open)
        self.retry_button.clicked.connect(lambda: self.refresh())
        self.clear_button.clicked.connect(self.clear)
        self.member_button.clicked.connect(self.add_member)
        self.manual_button.clicked.connect(lambda: self.manual("open"))
        self.config_button.clicked.connect(self.edit_config)
        self.report_button.clicked.connect(lambda: open_path(self.root / self.report, self))
        self.output_button.clicked.connect(lambda: open_path((self.root / self.report).parent, self))
        self.output_button.setToolTip(str((self.root / self.report).parent))
        self.history_button.clicked.connect(self.history_folder)
        self.init_button.clicked.connect(self.history)
        self.run_button.clicked.connect(self.submit)
        self.recalc_button.clicked.connect(self.recalc)
        self.coverage_button.clicked.connect(self.show_coverage)
        self.review_button.clicked.connect(self.review)
        self.pending_button.clicked.connect(self.pending)
        self.archive_button.clicked.connect(self.pending)
        self.overview(self.state)
        self.refresh()

    def closeEvent(self, event):
        if self.worker:
            event.ignore()
            self.message("正在处理，请等待完成后关闭。")
        else:
            super().closeEvent(event)

    def message(self, text):
        self.status.setText(text)
        self.status.setToolTip(text)

    def work(self, text, task, done, failure=None):
        if self.worker:
            return
        self.busy(True, text)
        self.done = done
        self.failure = failure
        self.worker = Worker(task, self)
        self.worker.progress.connect(self.message, Qt.ConnectionType.QueuedConnection)
        self.worker.finished.connect(self.finished, Qt.ConnectionType.QueuedConnection)
        self.worker.start()

    @Slot()
    def finished(self):
        worker = self.worker
        worker.wait()
        self.worker = None
        self.busy(False)
        worker.deleteLater()
        done, failure = self.done, self.failure
        self.done = self.failure = None
        if worker.error is None:
            done(worker.result)
            return
        error = worker.error
        self.message(f"操作未完成。{error} 请检查后重试。")
        if failure:
            failure(error)
        elif "手工账单丢失" in str(error):
            self.backups()

    def dragEnterEvent(self, event):
        if (
            not self.worker
            and event.mimeData().hasUrls()
            and all(u.isLocalFile() for u in event.mimeData().urls())
        ):
            event.acceptProposedAction()

    def dropEvent(self, event):
        if not self.worker:
            self.add_files([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])
            event.acceptProposedAction()

    def select_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "选择账单文件", "", "账单文件 (*.csv *.xlsx)")
        self.add_files(paths)

    def add_files(self, paths):
        if paths and not self.worker:
            self.refresh([*self.files, *map(Path, paths)])

    def refresh(self, paths=None, message="", after=None):
        paths = list(dict.fromkeys(self.files if paths is None else paths))
        ledger = self.ledger

        def loaded(result):
            self.state, self.revision, self.config, self.files = result
            self.render()
            if message:
                self.message(message)
            if after:
                after()

        self.work("正在读取本地账目", lambda progress: read_preview(ledger, paths, progress), loaded)

    def clear(self):
        self.files.clear()
        self.members.clear()
        self.choices.clear()
        self.render()

    def remove(self, path):
        del self.files[path]
        self.render()

    def names(self):
        return list(
            dict.fromkeys(
                [
                    *(m["姓名"] for m in self.config["成员"]),
                    *self.members,
                    *(b.label for b in self.bills if b.platform == "支付宝"),
                    *(choice[0] for choice in self.choices.values()),
                ]
            )
        )

    def add_member(self):
        name, ok = QInputDialog.getText(self, "添加成员", "成员姓名")
        if not ok:
            return
        name = name.strip()
        if not name or name in ("未标明", "全家") or name in self.names():
            self.message("请填写新的成员姓名，不能使用「未标明」或「全家」。")
        elif self.files:
            self.members.append(name)
            self.render()
            self.message(f"已添加候选成员「{name}」，成功整理后保存。")
        else:
            self.manual("member", [name])

    def ask(self, title, text):
        return (
            QMessageBox.question(
                self,
                title,
                text,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def choose(self, bill):
        key = bill.digest
        current = self.bindings.get(key) or self.choices.get(key)
        d = BindingDialog(bill, self.config, self.names(), current, self)
        same = [
            b
            for b in self.bills
            if b.platform == "微信" and b.label == bill.label and b.digest not in self.state["files"]
        ]
        if d.nickname:
            d.batch.setText(f"同时用于本批相同昵称的 {len(same)} 份文件")
            d.batch.setEnabled(len(same) > 1 and not self.conflicted(bill.label))
        if not d.exec():
            return
        choice = d.binding()
        group = [bill]
        if d.batch.isChecked():
            if not self.ask(
                "批量确认", f"以下文件都属于「{choice[0]}」？\n" + "\n".join(str(b.path) for b in same)
            ):
                return
            group = same
        if choice[2] == "replace" and not self.ask(
            "更新昵称映射", f"将「{bill.label}」以后的默认归属改为「{choice[0]}」？不会修改已归档的文件。"
        ):
            return
        for b in group:
            self.choices[b.digest] = choice
        self.render()

    def conflicted(self, nickname):
        owners = {
            (m["姓名"], a["编号"])
            for m in self.config["成员"]
            for a in m.get("账户", [])
            if a["平台"] == "微信" and nickname in [n.strip() for n in a.get("昵称", [])]
        }
        for b in self.bills:
            if b.platform != "微信" or b.label != nickname:
                continue
            if b.digest in self.choices:
                member, account, _ = self.choices[b.digest]
                owners.add((member, b.digest if account == "+" else account))
            elif saved := self.config["文件归属"].get(b.digest):
                owners.add((saved.get("所属成员"), saved.get("账户编号")))
        return len(owners) > 1

    def resolve(self):
        """Trial bindings use empty row lists, leaving parsed bills and saved settings intact."""
        self.bindings = {}
        trial = deepcopy(self.config)
        self.covered = list(previous_bills(self.state))
        reasons = {}
        names = self.names()
        for b in sorted(self.bills, key=lambda x: (x.platform, x.digest)):
            key = b.digest
            try:
                member, account, reason = suggest(b, self.config, self.bills)
                if key in self.state["files"]:
                    if not member or key not in self.config["文件归属"]:
                        raise ValueError("历史归属缺失，请恢复配置")
                elif key in self.choices:
                    member, account, _ = self.choices[key]
                    reason = "手动选择"
                elif b.platform == "微信" and b.label and self.conflicted(b.label):
                    member, reason = "", "昵称冲突，请逐份确认"
                elif member and any(
                    name != member and name in path.stem
                    for path, other in self.files.items()
                    if isinstance(other, Bill) and other.digest == key
                    for name in names
                ):
                    member, reason = "", "文件名与归属冲突，请确认"
                if member:
                    remember = self.choices.get(key, ("", "", False))[2]
                    copy = replace(b, rows=[])
                    bind(copy, trial, member, account, remember)
                    self.bindings[key] = (member, account, remember)
                    if key not in self.state["files"]:
                        self.covered.append(copy)
                reasons[key] = reason
            except ValueError as error:
                reasons[key] = str(error)
        return reasons

    def render(self):
        self.overview(self.state)
        fresh = not self.state["batch"] and not self.state.get("manual_exists")
        self.recalc_button.setText("新建空账本" if fresh else "用已有账单重算")
        self.recalc_button.setEnabled(not (fresh and self.files))
        self.stack.setCurrentIndex(int(bool(self.files)))
        unique = {}
        for f in self.files.values():
            if isinstance(f, Bill):
                unique.setdefault(f.digest, f)
        self.bills = list(unique.values())
        self.choices = {
            k: v for k, v in self.choices.items() if k in unique and k not in self.state["files"]
        }
        reasons = self.resolve()
        self.table.setRowCount(len(self.files))
        seen = set()
        first = None
        for i, (path, bill) in enumerate(self.files.items()):
            remove = button("移除", "link")
            remove.clicked.connect(lambda checked=False, p=path: self.remove(p))
            self.table.setCellWidget(i, 4, remove)
            if isinstance(bill, str):
                values = [f"读取失败   {path.name}\n{bill}", "请修复后重新读取", "—"]
                detail = f"{path}\n{bill}"
                choose = button("重试", "link")
                choose.clicked.connect(lambda: self.refresh())
                if first is None:
                    first = i
            else:
                key = bill.digest
                reason = reasons[key]
                member = self.bindings.get(key, ("",))[0]
                if not member and first is None:
                    first = i
                if key in seen:
                    reason = "本批重复"
                seen.add(key)
                interval = (
                    f"{bill.start[:10]} 至\n{bill.end[:10]}" if bill.start and bill.end else "范围未知"
                )
                values = [
                    f"{bill.platform}   {bill.label or '空昵称'}\n{path.name}",
                    interval,
                    str(len(bill.rows)),
                ]
                tail = "尾号 " + bill.account[-4:] if bill.account else ""
                detail = f"{path}\n{reason}   {tail}\n{bill.start} 至 {bill.end}\n导出时间 {bill.exported or '未知'}   {bill.scope}"
                choose = button(
                    (member or "选择成员") + "\n" + (reason if len(reason) <= 10 else reason[:9] + "…"),
                    "link" if member else "",
                )
                choose.clicked.connect(lambda checked=False, b=bill: self.choose(b))
                choose.setDisabled(key in self.state["files"])
                if not member:
                    choose.setStyleSheet("color:#853e05;background:#fff0d9;padding:3px;")
            choose.setToolTip(detail)
            self.table.setCellWidget(i, 3, choose)
            for j, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(detail)
                self.table.setItem(i, j, item)
        self.run_button.setEnabled(bool(self.files) and first is None)
        if not self.files:
            n = sum(s["实读笔数"] for s in self.state["sources"] if s["平台"] == "历史")
            if self.state.get("version") == 3:
                self.message("原件将复制到本地，历史流水保留。整理完成后可按需导出 Excel。")
            elif self.state["batch"] and not (self.root / self.report).is_file():
                self.message("全量账本文件缺失。请点击「用已有账单重算」重新生成。")
            elif n:
                self.message(f"历史账 {n:,} 笔已计入全量，不会重复追加。\n文件保存在 {self.report}")
            else:
                self.message("原件将复制到本地，源文件保持不变。")
            return
        count = sum(len(b.rows) for b in self.bills)
        self.preview_info.setText(f"本次 {len(self.files)} 份文件   ·   {count:,} 条原始记录（去重文件后）")
        new = len(unique.keys() - self.state["files"].keys())
        if first is not None:
            self.table.selectRow(first)
            item = self.files[list(self.files)[first]]
            reason = item if isinstance(item, str) else reasons[item.digest]
            self.message(f"第 {first + 1} 行   {reason}")
            self.location.setText(
                "请修复或移除读取失败的文件。"
                if isinstance(item, str)
                else f"还需核对 {len(unique) - len(self.bindings)} 份账单的所属成员。"
            )
        else:
            saved = sum(bool(v[2]) for v in self.bindings.values())
            self.location.setText(
                f"新增 {new} 份   ·   跳过 {len(self.files) - new} 份   ·   记住昵称 {saved} 份"
            )
            warnings = coverage(self.covered, self.config)
            self.message(
                "没有新增文件，将核验归档并重算。"
                if not new
                else "日期有重叠，将按订单去重。"
                if any("重叠" in s for s in warnings)
                else "部分区间未覆盖或未知，可能影响代付和转账核对。"
                if any(any(w in s for w in ("缺口", "未知", "尚未")) for s in warnings)
                else "请核对成员和账单区间，确认后开始整理。"
            )

    def submit(self):
        if self.files and self.run_button.isEnabled():
            self.calculate(
                bills=[replace(b, rows=[replace(r) for r in b.rows]) for b in self.files.values()],
                bindings=self.bindings.copy(),
                members=list(self.members),
                expected=self.revision,
            )

    def recalc(self):
        if not self.state["batch"] and not self.state.get("manual_exists"):
            self.manual("new")
        else:
            self.calculate()

    def calculate(self, **options):
        ledger = self.ledger

        def run(progress):
            if "expected" not in options:
                options["expected"] = ledger.revision()
            return ledger.run(progress=progress, **options)

        def failure(error):
            if isinstance(error, ManualError):
                choices = repair_manual(error, self)
                if choices:
                    options.setdefault("choices", {}).update(choices)
                    self.calculate(**options)
            elif isinstance(error, MissingOriginal):
                if self.ask("缺少历史原件", f"{error}\n仅另存临时结果？正式账本及归档状态保持不变。"):
                    self.calculate(**{**options, "temporary": True})
            elif "手工账单丢失" in str(error):
                self.backups()
            elif options.get("history"):
                reason = str(error)
                if isinstance(error, PermissionError):
                    reason = "请关闭已打开的手工账单和输出文件，检查目录写入权限后重试。\n" + reason
                self.message("载入历史账失败。请检查文件，再点「载入历史账」重试。")
                QMessageBox.warning(self, "未载入历史账", f"{options['history'].name}\n\n{reason}")

        def completed(state):
            if path := state.get("temporary"):
                self.message(f"历史不完整，仅另存临时结果。请补回原件后重新整理。{path}")
                open_path(path, self)
                return
            if options.get("bills"):
                self.files.clear()
                self.members.clear()
                self.choices.clear()
            info = state["batch_info"]
            if options.get("history"):
                count = sum(s["实读笔数"] for s in state["sources"] if s["平台"] == "历史")
                text = f"已载入历史账 {count:,} 笔，历史流水不重复追加。\n已生成 {REPORT}"
            else:
                text = (
                    f"整理完成   ·   新增 {info['本次新增']} 笔   ·   变更 {info['本次变更']} 笔"
                    f"   ·   原件新增 {info['新增文件']} 份，跳过 {info['跳过文件']} 份"
                )
            if state["issues"]:
                text += "。请查看全量账本的「待核对」。"
            self.refresh(message=text)

        self.work(
            "正在读取本地账目",
            run,
            completed,
            failure,
        )

    def history(self):
        path, _ = QFileDialog.getOpenFileName(self, "载入六列历史账", "", "历史账 (*.xlsx)")
        if path and self.ask(
            "载入历史账",
            f"{path}\n\n将「汇总」登记为已归档的历史账，不重复追加。"
            f"\n保存到 {self.root / self.report}\n\n初始化后不能更换，确定继续？",
        ):
            self.calculate(history=Path(path))

    def history_folder(self):
        folder = self.root / "输出/批次"
        if folder.exists():
            open_path(folder, self)
        elif self.state["batch"]:
            self.message("暂无新增或更正批次。已载入的历史流水请在「全量账本」查看。")
            open_path((self.root / REPORT).parent, self)
        else:
            self.message("暂无历史批次。整理完成后可在这里查看留底。")

    def backups(self):
        folder = self.root / "本地记录/手工备份"
        if self.ask("恢复手工账单", "手工账单丢失。打开备份目录，核实后将正确的文件复制回数据目录？"):
            open_path(folder if folder.exists() else self.root, self)

    def manual(self, action, members=()):
        def ready(path):
            self.refresh(
                message="手工账单已就绪。保存并关闭后可用已有账单重算。",
                after=lambda: (
                    open_path(path, self)
                    if action == "open"
                    else self.edit_config()
                    if action == "config"
                    else None
                ),
            )

        ledger = self.ledger
        self.work("正在准备手工账单", lambda progress: ledger.ensure_manual(members), ready)

    def edit_config(self):
        path = self.root / CONFIG
        if not path.is_file():
            self.manual("config")
            return
        try:
            subprocess.Popen(["notepad.exe", str(path)])
            self.message("请用 UTF-8 保存设置，然后重新读取或重算。")
        except OSError:
            open_path(self.root, self)

    def review(self):
        d = ReviewDialog(self.state.get("review", {}), self)
        if d.exec() and d.selected():
            self.calculate(missing=d.selected(), expected=self.revision)

    def pending(self):
        d = PendingDialog(self.state, self.root, self)
        if d.exec() and d.command:
            method, args = d.command
            command = getattr(self.ledger, method)
            self.work(
                "正在更新归档状态",
                lambda progress: command(*args),
                lambda state: self.refresh(message="本地归档状态已更新。"),
                lambda error: self.refresh(message=self.status.text()),
            )
        else:
            # Opening a group records its version even when the user cancels.
            self.refresh()

    def show_coverage(self):
        d = QDialog(self)
        d.resize(760, 460)
        v = body(
            d, "检查覆盖范围", "合并已归档与本次已确认归属的账单，检查到上月末。历史六列账不证明平台覆盖。"
        )
        start = QLineEdit()
        start.setPlaceholderText("起始日 YYYY-MM-DD，留空按每个账户首份完整账单起算")
        v.addWidget(start)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        v.addWidget(view)
        close = button("关闭")
        close.clicked.connect(d.accept)
        v.addWidget(close)

        def update():
            try:
                lines = coverage(self.covered, self.config, start=start.text().strip())
                view.setPlainText("\n\n".join(lines) or "尚无已确认归属的账单。")
            except ValueError as error:
                view.setPlainText(str(error))

        start.textChanged.connect(update)
        update()
        d.exec()
