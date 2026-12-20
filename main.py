"""家庭记账桌面程序入口。"""

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMessageBox

from ledger.dialogs import apply_theme


def make_icon():
    pix = QPixmap(128, 128)
    pix.fill(QColor("transparent"))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#087568"))
    p.setPen(QPen(QColor("#087568"), 1))
    p.drawRoundedRect(3, 3, 122, 122, 30, 30)
    p.setPen(QPen(QColor("#ffffff"), 8))
    p.drawRoundedRect(32, 25, 65, 79, 8, 8)
    p.drawLine(49, 41, 81, 41)
    p.drawLine(49, 58, 70, 58)
    p.setPen(QPen(QColor("#ffd28d"), 10))
    p.drawLine(50, 79, 61, 90)
    p.drawLine(61, 90, 86, 66)
    p.end()
    return QIcon(pix)


def main():
    parser = argparse.ArgumentParser(description="家庭记账")
    parser.add_argument("--data-dir", type=Path, help="选择本地数据目录")
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    packaged = getattr(sys, "frozen", False)
    root = args.data_dir or (
        Path(sys.executable).parent.parent if packaged else Path(__file__).resolve().parent / "家庭记账-0.3"
    )
    app = QApplication([sys.argv[0]])
    app.setApplicationName("家庭记账")
    app.setWindowIcon(make_icon())
    apply_theme(app)
    try:
        from ledger.workspace import Workspace

        if args.smoke_test:
            # Exercise packaged encodings, Qt and XLSX dependencies with isolated synthetic data.
            from tempfile import TemporaryDirectory

            from openpyxl import load_workbook

            from ledger.database import REPORT
            from ledger.edition import Edition
            from ledger.vault import restore

            with TemporaryDirectory() as folder:
                path = Path(folder) / "测试.csv"
                path.write_text(
                    "姓名：甲\n支付宝账户：001\n共1笔记录\n"
                    "交易时间,交易分类,交易对方,对方账号,商品说明,收/支,金额,收/付款方式,交易状态,交易订单号,商家订单号,备注\n"
                    "2026-04-02 12:30:00,餐饮美食,小店,/,午餐,支出,12.34,信用卡,交易成功,000123,0023,/\n",
                    encoding="gb18030",
                )
                ledger = Edition(Path(folder) / "试算")
                state = ledger.run(ledger.preview([path]))
                if (ledger.root / REPORT).exists():
                    raise RuntimeError("不应自动生成 Excel")
                ledger.export(ledger.root / REPORT)
                book = load_workbook(ledger.root / REPORT, read_only=True)
                try:
                    if state["stale"] or len(state["entries"]) != 1 or book.active["E2"].value != 12.34:
                        raise RuntimeError("应用自检未通过")
                finally:
                    book.close()
                ledger.finance(
                    {"op": "product", "date": "2025-05-01", "id": "card", "name": "示例", "amount": 12000}
                )
                ledger.finance({"op": "snapshot", "date": "2025-05-03", "values": {"card": 15000}})
                from ledger.finance_excel import options

                opened = ledger.state()
                ledger.export(
                    Path(folder) / "资产.xlsx", options={"mode": "finance", **options(opened, "assets")}
                )
                backup = ledger.backup(Path(folder) / "手动.zip")
                if (
                    Edition(restore(backup, Path(folder) / "独立副本")).state()["entries"]
                    != state["entries"]
                ):
                    raise RuntimeError("备份恢复自检失败")
                imported = Edition(Path(folder) / "历史账验证")
                imported.create()
                history = imported.run(history=ledger.root / REPORT)
                imported.export(imported.root / REPORT)
                report = load_workbook(imported.root / REPORT, read_only=True)
                try:
                    if report["汇总"]["E2"].value != 12.34 or any(history["pending"].values()):
                        raise RuntimeError("历史账导入自检未通过")
                finally:
                    report.close()
        window = Workspace(root)
        if args.smoke_test:
            window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        window.show()
        if args.smoke_test:

            def finish_check():
                if window.worker is not None:
                    QTimer.singleShot(100, finish_check)
                    return
                if window.broken:
                    app.exit(1)
                    return
                expected = len(Edition(root).state()["entries"])
                window.statistics()
                window.show_coverage()
                window.edit_config()
                window.show_assets()
                window.show_loans()
                window.history_folder()
                window.review()
                window.show_records()
                app.exit(
                    0
                    if window.count.text() == f"{expected:,}"
                    and len(window.records.visible_keys()) == expected
                    else 1
                )

            QTimer.singleShot(300, finish_check)
        return app.exec()
    except Exception as exc:
        if args.smoke_test:
            raise
        QMessageBox.critical(None, "无法打开账本", f"{exc}\n\n数据目录：{root}\n请检查文件和目录权限。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
