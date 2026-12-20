"""Calendar periods shared by list filters, reports and the Excel preview."""

from PySide6.QtCore import QDate, QSignalBlocker, Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from .dialogs import button

RANGES = ("本月", "上月", "本季度", "本年", "上年", "近 12 个月")
ALL = "全部日期"


def date_span(name, today=None):
    """Inclusive dates, anchored to the computer's local calendar."""
    today = today or QDate.currentDate()
    month = QDate(today.year(), today.month(), 1)
    start, length = {
        "本月": (month, 1),
        "上月": (month.addMonths(-1), 1),
        "本季度": (month.addMonths(-((month.month() - 1) % 3)), 3),
        "本年": (QDate(today.year(), 1, 1), 12),
        "上年": (QDate(today.year() - 1, 1, 1), 12),
        "近 12 个月": (month.addMonths(-11), 12),
    }[name]
    return start, start.addMonths(length).addDays(-1)


class DateShortcuts(QWidget):
    chosen = Signal(str)

    def __init__(self, names=(*RANGES, ALL)):
        super().__init__()
        bar = QHBoxLayout(self)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(4)
        self.setStyleSheet("""
            QPushButton {color:#345956; padding:5px 9px; border-radius:6px; border:1px solid #d5e3e3;}
            QPushButton:hover {background:#e5f4f0; border-color:#83b9b0;}
            QPushButton:checked {background:#d9f1eb; color:#075e53; border-color:#79b6aa; font-weight:600;}
            QPushButton:focus {border-color:#10776e;}
        """)
        self.buttons = {}
        self.current = None
        for name in names:
            b = button(name)
            b.setCheckable(True)
            b.clicked.connect(lambda _, name=name: self.chosen.emit(name))
            if name == ALL:
                b.setToolTip("仅清除日期限制，保留其他筛选条件")
            bar.addWidget(b)
            self.buttons[name] = b

    def mark(self, name):
        self.current = name
        for key, b in self.buttons.items():
            b.setChecked(key == name)

    def sync(self, start, end):
        # In December both the current year and the last 12 months can match.
        dates = start.date(), end.date()
        if start.specialValueText() and dates == (start.minimumDate(), end.minimumDate()):
            self.mark(ALL)
            return
        today = QDate.currentDate()
        matches = [k for k in self.buttons if k != ALL and date_span(k, today) == dates]
        self.mark(self.current if self.current in matches else next(iter(matches), None))

    def apply(self, name, start, end, all_dates=None):
        # Apply both endpoints together. The caller refreshes its result once.
        if name == ALL:
            lo, hi = all_dates or (start.minimumDate(), end.minimumDate())
        else:
            lo, hi = date_span(name)
        with QSignalBlocker(start), QSignalBlocker(end):
            start.setDate(lo)
            end.setDate(hi)
            if name == ALL and all_dates is None:
                now = QDate.currentDate()
                for w in start, end:
                    w.calendarWidget().setCurrentPage(now.year(), now.month())
        self.mark(name)
