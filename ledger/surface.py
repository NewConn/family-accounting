"""Main desktop layout. No filesystem access or ledger mutations here."""

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QMainWindow,
    QProgressBar,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from .dialogs import button, label
from .model import GROUPS

STYLE = """
QWidget#rail {background:#123937;}
QWidget#rail QLabel {color:#ebfaf7;}
QWidget#rail QLabel#caption {color:#a3bfbb;font-size:12px;}
QWidget#rail QLabel#brand {font-size:20px; font-weight:700;}
QWidget#rail QPushButton {color:#e1f3ee; background:transparent; border:0; text-align:left;padding:11px 13px;font-size:14px;}
QWidget#rail QPushButton:hover {background:#29514f;}
QWidget#rail QPushButton#active {background:#286158;color:white;font-weight:600;}
QWidget#rail QPushButton:disabled {color:#7daba0;}
QWidget#drop {background:#fcfefe; border:2px dashed #bbd5d3;border-radius:14px;}
QLabel#number {font-size:23px;font-weight:600;color:#133b3b;}
QLabel#tag {font-size:12px;background:#e0f3ef;color:#07665e;padding:5px 10px;border-radius:9px;}
QLabel#alert {font-size:12px;background:#fff1d9;color:#82460a;padding:5px 10px;border-radius:9px;}
QWidget#divider {background:#e8edef;}
QPushButton#choose {background:#e1f3ef;color:#07665e;padding:9px 25px;border-color:#d1e9e4;}
QPushButton#choose:hover {background:#d1ede6;}
QPushButton#choose:disabled {background:#f0f4f3;color:#859495;}
"""


def art(name):
    """Original, scale-independent line art for navigation and file import."""
    big = name == "upload"
    size = QSize(152, 88) if big else QSize(24, 24)
    pix = QPixmap(size * 2)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    def pen(color, width=1.6):
        p.setPen(
            QPen(
                QColor(color),
                width,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
        )

    def lines(*coords):
        path = QPainterPath(QPointF(*coords[0]))
        for point in coords[1:]:
            path.lineTo(*point)
        p.drawPath(path)

    pen("#c5e7df")
    if big:
        for x, y, deg, bg, col in ((58, 46, -14, "#e0ecff", "#5285c8"), (93, 42, 11, "#dcf3eb", "#188675")):
            p.save()
            p.translate(x, y)
            p.rotate(deg)
            pen(col)
            p.setBrush(QColor(bg))
            p.drawRoundedRect(QRectF(-23, -30, 46, 60), 6, 6)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawLine(-14, -20, 4, -20)
            p.drawLine(-14, -14, -3, -14)
            p.drawRoundedRect(QRectF(-14, -6, 28, 24), 2, 2)
            for yn in [2, 10]:
                p.drawLine(-13, yn, 13, yn)
            p.drawLine(-4, -6, -4, 17)
            p.restore()
        p.setBrush(QColor("#0d756b"))
        pen("#fcfefe", 3)
        p.drawEllipse(QPointF(78, 65), 19, 19)
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen("#ffffff", 2.5)
        lines((70, 64), (78, 56), (86, 64))
        p.drawLine(78, 57, 78, 74)
        pen("#e9b471", 2)
        p.drawLine(16, 38, 24, 38)
        p.drawLine(20, 34, 20, 42)
        p.drawLine(132, 22, 138, 22)
        p.drawLine(135, 19, 135, 25)
    elif name in ("book", "brand"):
        if name == "brand":
            pen("#ffda98", 2)
        p.drawRoundedRect(QRectF(4, 2, 16, 20), 3, 3)
        p.drawLine(8, 3, 8, 21)
        p.drawLine(11, 8, 16, 8)
        p.drawLine(11, 12, 14, 12)
    elif name == "assets":
        p.drawRoundedRect(QRectF(2, 5, 20, 15), 3, 3)
        p.drawRoundedRect(QRectF(14, 10, 8, 5), 1, 1)
        lines((5, 5), (16, 2), (17, 5))
    elif name == "loans":
        lines((3, 8), (21, 8), (16, 3))
        lines((21, 16), (3, 16), (8, 21))
    elif name == "stats":
        for x, y in [(5, 12), (12, 4), (19, 8)]:
            p.drawRoundedRect(QRectF(x - 2, y, 4, 21 - y), 1, 1)
    elif name == "calendar":
        p.drawRoundedRect(QRectF(3, 5, 18, 16), 2, 2)
        p.drawLine(3, 10, 21, 10)
        for x in (8, 16):
            p.drawLine(x, 2, x, 7)
            p.drawLine(x, 15, x, 16)
    elif name == "home":
        lines(
            (2, 10),
            (12, 2),
            (22, 10),
            (20, 10),
            (20, 21),
            (14, 21),
            (14, 14),
            (10, 14),
            (10, 21),
            (4, 21),
            (4, 10),
            (2, 10),
        )
    elif name == "import":
        lines((3, 15), (3, 20), (21, 20), (21, 15))
        lines((6, 9), (12, 3), (18, 9))
        p.drawLine(12, 3, 12, 15)
    elif name == "edit":
        lines((4, 15), (16, 3), (21, 8), (9, 20), (3, 21), (4, 15), (9, 20))
        p.drawLine(14, 5, 19, 10)
    elif name == "folder":
        lines((2, 7), (2, 4), (10, 4), (13, 7), (22, 7), (22, 20), (2, 20), (2, 7), (12, 7))
    elif name == "settings":
        for h, x in [(5, 7), (12, 16), (19, 11)]:
            p.drawLine(3, h, x - 3, h)
            p.drawEllipse(QPointF(x, h), 2.5, 2.5)
            p.drawLine(x + 3, h, 21, h)
    elif name == "check":
        p.drawRoundedRect(QRectF(3, 3, 18, 18), 4, 4)
        lines((7, 12), (11, 16), (17, 9))
    elif name == "clock":
        p.drawEllipse(QPointF(12, 12), 9, 9)
        lines((12, 6), (12, 12), (16, 14))
    p.end()
    return pix


def frame(name, vertical=False, pad=0, gap=8):
    box = QWidget()
    if name:
        box.setObjectName(name)
        box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    layout = (QVBoxLayout if vertical else QHBoxLayout)(box)
    layout.setContentsMargins(pad, pad, pad, pad)
    layout.setSpacing(gap)
    return box, layout


class Surface(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("家庭记账")
        self.resize(1100, 730)
        self.setMinimumSize(910, 610)
        self.setStyleSheet(STYLE)
        canvas, layout = frame("canvas", gap=0)
        self.setCentralWidget(canvas)
        self.rail, nav = frame("rail", True, 14, 5)
        self.rail.setFixedWidth(184)
        layout.addWidget(self.rail)
        logo = QHBoxLayout()
        img = label("")
        img.setPixmap(
            art("brand").scaled(
                32, 32, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
        )
        logo.setContentsMargins(8, 14, 0, 26)
        logo.addWidget(img)
        logo.addWidget(label("家庭记账", "brand"))
        logo.addStretch()
        nav.addLayout(logo)

        def menu(name, txt, active=False):
            b = button("  " + txt, "active" if active else "")
            b.setIcon(QIcon(art(name)))
            b.setIconSize(QSize(19, 19))
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            nav.addWidget(b)
            return b

        self.home_button = menu("import", "账单导入", True)
        self.manual_button = menu("edit", "手工账单")
        self.report_button = menu("book", "全量账本")
        self.pending_button = menu("check", "待归档")
        self.history_button = menu("clock", "历史批次")
        nav.addStretch()
        self.config_button = menu("settings", "记账设置")
        self.folder_button = menu("folder", "数据目录")
        nav.addSpacing(10)
        nav.addWidget(label("   仅在本机处理    /    v0.1", "caption"))
        nav.addSpacing(6)
        self.main, main = frame("", True, 25, 15)
        layout.addWidget(self.main, 1)
        title = QHBoxLayout()
        title.addWidget(label("账单导入", "title"))
        title.addStretch()
        self.member_button = button("添加成员")
        self.init_button = button("载入历史账")
        title.addWidget(self.member_button)
        title.addWidget(self.init_button)
        main.addLayout(title)
        metrics, grid = frame("panel", pad=16, gap=18)
        for i, (attr, name) in enumerate(
            [("count", "总账笔数"), ("review_count", "待核对"), ("todo_count", "待归档")]
        ):
            if i:
                sep, _ = frame("divider")
                sep.setFixedWidth(1)
                grid.addWidget(sep)
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(label(name, "hint"))
            value = label("0", "number")
            setattr(self, attr, value)
            col.addWidget(value)
            grid.addLayout(col, 1)
        extra = QVBoxLayout()
        self.review_button = button("核对历史补录", "link")
        self.archive_button = button("查看待归档", "link")
        extra.addWidget(self.review_button)
        extra.addWidget(self.archive_button)
        grid.addLayout(extra)
        main.addWidget(metrics)
        self.stack = QStackedWidget()
        self.drop, empty = frame("drop", True, 12, 9)
        self.stack.addWidget(self.drop)
        empty.addStretch()
        center = Qt.AlignmentFlag.AlignHCenter
        picture = label("")
        picture.setPixmap(art("upload"))
        empty.addWidget(picture, 0, center)
        empty.addWidget(label("将账单文件拖到这里", "section"), 0, center)
        empty.addWidget(label("支付宝 CSV   /   微信支付 XLSX     可一次添加多份", "hint"), 0, center)
        self.select_button = button("选择账单文件", "choose")
        empty.addSpacing(6)
        empty.addWidget(self.select_button, 0, center)
        empty.addStretch()
        page, v = frame("", True, gap=8)
        head = QHBoxLayout()
        self.preview_info = label("本次导入", "section")
        head.addWidget(self.preview_info)
        head.addStretch()
        self.retry_button = button("重新读取", "link")
        self.clear_button = button("清空本次", "link")
        self.add_button = button("继续添加")
        for b in [self.retry_button, self.clear_button, self.add_button]:
            head.addWidget(b)
        v.addLayout(head)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["来源与账单标识", "账单区间", "笔数", "所属成员", "操作"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(65)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i, w in enumerate([170, 58, 165, 74], 1):
            self.table.setColumnWidth(i, w)
        v.addWidget(self.table)
        self.stack.addWidget(page)
        main.addWidget(self.stack, 1)
        row = QHBoxLayout()
        self.coverage_button = button("检查覆盖范围", "link")
        self.output_button = button("打开输出目录", "link")
        self.output_button.hide()
        self.status = label("原件将复制到本地，源文件保持不变。", "hint")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setMaximumHeight(61)
        row.addWidget(self.status, 1)
        row.addWidget(self.output_button)
        row.addWidget(self.coverage_button)
        main.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        main.addWidget(self.progress)
        bar = QHBoxLayout()
        self.location = label("", "hint")
        self.location.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.location.setWordWrap(True)
        self.location.setMaximumHeight(43)
        bar.addWidget(self.location, 1)
        self.recalc_button = button("用已有账单重算")
        self.run_button = button("整理并生成 Excel", "primary")
        self.run_button.setEnabled(False)
        bar.addWidget(self.recalc_button)
        bar.addWidget(self.run_button)
        main.addLayout(bar)
        self.select_button.clicked.connect(lambda: self.home_button.setFocus())

    def overview(self, state):
        n = len(state["entries"])
        self.count.setText(f"{n:,}")
        self.review_count.setText(f"{state.get('issues', 0):,}")
        pending = sum(len(state["pending"].get(g, {})) for g in GROUPS)
        self.todo_count.setText(f"{pending:,}")
        self.review_button.setVisible(bool(state.get("review")))
        self.archive_button.setEnabled(bool(pending or state.get("undo")))
        self.report_button.setEnabled(bool(state.get("batch")))
        self.output_button.setVisible(bool(state.get("batch")))
        self.init_button.setVisible(not state.get("history"))
        self.recalc_button.setEnabled(bool(state.get("batch") or state.get("manual_exists")))
        self.location.setText(
            f"最近整理   {state['batch']}" if state.get("batch") else "已有旧账？请先载入六列历史账。"
        )

    def busy(self, running, msg=""):
        self.rail.setDisabled(running)
        self.main.setDisabled(running)
        self.progress.setVisible(running)
        if msg:
            self.status.setText(msg)
            self.status.setToolTip(msg)
