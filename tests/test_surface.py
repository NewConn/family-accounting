from ledger.base import empty_state
from ledger.dialogs import apply_theme
from ledger.surface import Surface


def test_surface(qtbot, qapp):
    apply_theme(qapp)
    w = Surface()
    qtbot.addWidget(w)
    w.overview(empty_state())
    assert "0" in w.count.text()
    assert w.stack.currentIndex() == 0
    assert not w.run_button.isEnabled()
    w.busy(True, "正在读取")
    assert not w.select_button.isEnabled()
    w.busy(False)
    assert w.select_button.isEnabled()
