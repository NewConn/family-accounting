"""Portable book operations and explicit spreadsheet exchange."""

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import database as db
from . import vault
from .base import add_members
from .config import check_config
from .dialogs import body, controls, label, open_path
from .manual import read_history
from .migrate import migrate
from .overview import action
from .store import dump, safe


def latest(root):
    rows = vault.list_backups(root)
    return rows[0]["time"][:16].replace("T", " ") if rows else "尚无自动备份"


def _read(path):
    if not path.is_file():
        return {}
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise TypeError("配置格式应为对象")
    return value


def auto_open(root):
    try:
        return _read(root / db.CONFIG).get("导出后打开", False)
    except ValueError, OSError, TypeError:
        return False


def _write(root, rel, data):
    p = safe(root, rel)
    with TemporaryDirectory(dir=p.parent) as t:
        q = Path(t) / p.name
        dump(q, data)
        q.replace(p)


def remember_size(h):
    try:
        prefs = _read(h.root / db.PREFS)
        prefs.update(宽度=h.width(), 高度=h.height())
        _write(h.root, db.PREFS, prefs)
    except ValueError, OSError:
        pass


def _pick(h, title):
    s = QFileDialog.getExistingDirectory(h, title, str(h.root.parent))
    return Path(s) if s else None


def pick_book(h):
    if p := _pick(h, "选择含 config 和 data 的账本目录"):
        h.open_book(p)


def _target(h, name):
    parent = _pick(h, "为新副本选择父目录")
    if not parent:
        return
    if parent.resolve().is_relative_to(h.root):
        QMessageBox.warning(h, "位置不合适", "请在当前账本外选择位置。")
        return
    target = parent / (name + "_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    if h.ask(name, f"保存到 {target}\n将保留原账本。是否继续？"):
        return target


def _copy_app(target):
    if getattr(sys, "frozen", False):
        source = Path(sys.executable).resolve().parent
        if source.name.lower() != "app":
            raise ValueError("请从 app 目录启动程序。")
        folder = target / "app"
        folder.mkdir()
        shutil.copy2(sys.executable, folder / "家庭记账.exe")
        shutil.copytree(source / "_internal", folder / "_internal")


def _new(h, target, task, restored=False):
    if not target:
        return

    def build(progress):
        if target.exists():
            raise ValueError("目标已存在，请选择其他位置。")
        with TemporaryDirectory(dir=target.parent) as folder:
            stage = Path(folder) / "新账本"
            task(stage)
            db.load(stage)
            _copy_app(stage)
            stage.rename(target)

    def done(_):
        text = f"副本已保存在 {target}。"
        if restored and not getattr(h.ledger, "modern", False):
            text += "\n归档标记已回到备份时点，请与飞书核对后再追加。"
        if h.ask("副本已就绪", text + "\n现在打开这个账本？"):
            h.open_book(target)

    h.work("正在创建并验证新账本", build, done, lambda e: QMessageBox.warning(h, "创建未完成", str(e)))


def migrate_book(h):
    source = _pick(
        h,
        "选择旧版家庭记账目录（0.1 或 0.2）"
        if getattr(h.ledger, "modern", False)
        else "选择包含本地记录和 config.json 的 0.1 目录",
    )
    if source:
        target = _target(h, "家庭记账")
        from .edition import upgrade

        fn = upgrade if getattr(h.ledger, "modern", False) else migrate
        _new(h, target, lambda stage: fn(source, stage))


def restore_book(h, path=None):
    if not path:
        path = QFileDialog.getOpenFileName(
            h, "选择本地备份", str(h.root / "data/备份"), "ZIP 文件 (*.zip)"
        )[0]
    if path:
        from .edition import upgrade

        fn = upgrade if getattr(h.ledger, "modern", False) else vault.restore
        _new(h, _target(h, "家庭记账_恢复"), lambda stage: fn(Path(path), stage), True)


def _manual_backup(h):
    p, _ = QFileDialog.getSaveFileName(
        h,
        "手动备份到新文件",
        str(h.root.parent / f"家庭账本_{datetime.now():%Y%m%d-%H%M%S}.zip"),
        "ZIP 文件 (*.zip)",
    )
    if p:
        h.commit("backup", Path(p))


def manage(h):
    d = QDialog(h)
    d.setMinimumWidth(620)
    v = body(d, "账本管理", f"本次使用   {h.root}\n下次启动默认打开 app 的上级目录。切换仅在本次运行生效。")

    def item(name, fn, enabled=True, style=""):
        def go():
            d.accept()
            fn()

        b = action(name, go, style)
        b.setEnabled(enabled)
        return b

    line = QHBoxLayout()
    line.addWidget(item("打开已有账本", h.pick_book, True, "primary"))
    line.addWidget(
        item(
            "新建独立账本",
            lambda: _new(h, _target(h, "家庭记账"), lambda stage: h.ledger_type(stage).create()),
        )
    )
    line.addWidget(item("迁移旧版", h.migrate_book))
    if getattr(h.ledger, "modern", False):
        line.addWidget(item("数据目录", h.data_folder, h.ledger.exists()))
    v.addLayout(line)
    v.addWidget(label("备份与恢复", "section"))
    rows = vault.list_backups(h.root)
    combo = QComboBox()
    for r in rows:
        combo.addItem(
            f"{r['time'][:19].replace('T', ' ')}    ·    {r['count']:,} 笔    ·    {r['path'].name[:25]}",
            r["path"],
        )
    if not rows:
        combo.addItem("暂无本地备份")
    v.addWidget(combo)
    line = QHBoxLayout()
    line.addWidget(item("恢复所选副本", lambda: restore_book(h, combo.currentData()), bool(rows)))
    line.addWidget(item("选择其他 ZIP", h.restore_book))
    line.addWidget(item("手动备份", lambda: _manual_backup(h), h.ledger.exists() and not h.broken))
    v.addLayout(line)
    msg = label(
        "自动保留最近 10 个不同版本。备份含未加密账务，建议定期手动备份到另一块磁盘。恢复将创建新目录。",
        "hint",
    )
    msg.setWordWrap(True)
    v.addWidget(msg)
    v.addWidget(item("关闭", lambda: None, True, "link"))
    d.exec()


def settings(h):
    d = QDialog(h)
    d.resize(710, 560)
    v = body(d, "记账设置", "成员和规则保存在此账本的 SQLite 数据库里。新规则会用于重算。")
    tabs = QTabWidget()
    v.addWidget(tabs)
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.addWidget(label("家庭成员", "section"))
    layout.addWidget(label("、".join(h.names()) or "尚未添加成员"))
    name = QLineEdit()
    name.setPlaceholderText("输入一位新成员的姓名")
    layout.addWidget(name)
    check = QCheckBox("导出副本后自动打开 Excel")
    check.setChecked(auto_open(h.root))
    layout.addWidget(check)
    layout.addWidget(label("便携目录   config / data", "hint"))
    layout.addStretch()
    layout.addWidget(action("打开配置目录", lambda: open_path(h.root / "config", d)))
    tabs.addTab(page, "基本设置")
    editors = {}
    for key, text in [("成员", "账户与昵称"), ("分类规则", "分类规则"), ("核对决定", "核对记录")]:
        p = QWidget()
        l = QVBoxLayout(p)
        tip = label(
            '示例  {"方向":"支出","字段":"商品","方式":"包含","值":"洗衣液","分类":"家用"}'
            if key == "分类规则"
            else "高级编辑。请保留编号及原有记录，停用规则可将「启用」改成 false。",
            "hint",
        )
        tip.setWordWrap(True)
        l.addWidget(tip)
        ed = QPlainTextEdit()
        ed.setPlainText(json.dumps(h.config[key], ensure_ascii=False, indent=2))
        editors[key] = ed
        l.addWidget(ed)
        tabs.addTab(p, text)
    controls(v, d, "保存设置")
    while d.exec():
        try:
            cfg = check_config(
                {**h.config, **{k: json.loads(ed.toPlainText()) for k, ed in editors.items()}}
            )
            if name.text().strip():
                add_members(cfg, [name.text()])
            if cfg != h.config or not h.ledger.exists() or check.isChecked() != auto_open(h.root):
                h.commit("run", config=cfg, auto_open=check.isChecked())
            break
        except (OSError, ValueError, TypeError) as e:
            QMessageBox.warning(d, "请检查设置", str(e))


def template(h):
    d = QDialog(h)
    v = body(d, "批量补录", "按六列填写「汇总」页。相同文件只导入一次，疑似重复的流水需要核对。")
    v.addWidget(action("保存空白模板", lambda: d.done(2)))
    v.addWidget(action("选择填好的模板", d.accept, "primary"))
    choice = d.exec()
    if choice == 2:
        p = QFileDialog.getSaveFileName(h, "保存模板", "补录模板.xlsx", "Excel (*.xlsx)")[0]
        if p:
            h.commit("export", Path(p), [])
    elif choice == 1:
        p = QFileDialog.getOpenFileName(h, "选择六列模板", "", "Excel (*.xlsx)")[0]
        if not p:
            return

        def read(progress):
            if h.state.get("version") == 3:
                from .rules import scope

                with scope(h.state):
                    rows = read_history(Path(p))
            else:
                rows = read_history(Path(p))
            if any(r.member == "未标明" for r in rows):
                raise ValueError("请填写实际成员。")
            old = {(v[1][:10], v[2], v[4]) for v in h.state["entries"].values()}
            n = sum((r.time[:10], r.direction, r.cents) in old for r in rows)
            return rows[0].source, n, len(rows)

        def done(info):
            key, n, count = info
            if key in h.state["files"]:
                QMessageBox.information(h, "无需补录", "该模板已经导入。")
            elif h.ask(
                "补录预览",
                f"{Path(p).name}\n共 {count} 行，与旧账同日同方向同额 {n} 行。实际以重算和待核对为准。\n确认导入？",
            ):
                h.commit("run", template=Path(p), template_digest=key)

        h.work("正在检查补录模板", read, done, lambda e: QMessageBox.warning(h, "模板未导入", str(e)))


def export_dialog(h):
    d = QDialog(h)
    d.setMinimumWidth(480)
    v = body(d, "导出 Excel", "全量账本含五张工作表。筛选和日期导出保留六列。待归档需使用当前分组版本。")
    mode = QComboBox()
    mode.addItems(["全量账本", "当前筛选结果", "日期范围", "指定批次新增", "待归档清单"])
    if h.pages.currentWidget() == h.records:
        mode.setCurrentIndex(1)
    v.addWidget(mode)
    dates = QWidget()
    row = QHBoxLayout(dates)
    end = QDate.currentDate()
    start = QDate(end.year(), end.month(), 1)
    a, b = QDateEdit(start), QDateEdit(end)
    for x in [a, b]:
        x.setCalendarPopup(True)
        x.setDisplayFormat("yyyy-MM-dd")
        row.addWidget(x)
    v.addWidget(dates)
    batches = QComboBox()
    for key, r in reversed(list(h.state["batches"].items())):
        if r["new"]:
            batches.addItem(f"{r['time']}   {r['kind']}  新增 {len(r['new'])} 笔", key)
    v.addWidget(batches)

    def toggle(index):
        dates.setVisible(index == 2)
        batches.setVisible(index == 3)

    toggle(mode.currentIndex())
    mode.currentIndexChanged.connect(toggle)
    controls(v, d, "继续")
    if not d.exec():
        return
    i = mode.currentIndex()
    if i == 4:
        h.pending()
        return
    keys = None
    if i == 1:
        keys = h.records.visible_keys()
    if i == 2:
        keys = [
            k
            for k, v in h.state["entries"].items()
            if a.date().toString("yyyy-MM-dd") <= v[1][:10] <= b.date().toString("yyyy-MM-dd")
        ]
    if keys == [] or (i == 3 and not batches.currentData()):
        QMessageBox.information(h, "无需导出", "当前范围没有流水。")
        return
    p = QFileDialog.getSaveFileName(
        h, "保存 Excel 副本", str(h.root.parent / (mode.currentText() + ".xlsx")), "Excel (*.xlsx)"
    )[0]
    if p:
        h.commit("export", Path(p), keys, batch=batches.currentData() if i == 3 else None)
