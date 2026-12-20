from ledger import archive
from ledger.dialogs import BindingDialog, PendingDialog, apply_theme
from ledger.model import GROUPS, Bill


def test_mapping(qtbot, tmp_path, qapp):
    apply_theme(qapp)
    bill = Bill(tmp_path / "账单.xlsx", "digest", "微信", "昵称", "", "", "", "", [])
    cfg = {"成员": [{"姓名": "甲", "账户": []}], "文件归属": {}}
    w = BindingDialog(bill, cfg, ["甲", "乙"])
    qtbot.addWidget(w)
    assert not w.save_button.isEnabled()
    w.member.setCurrentText("乙")
    assert w.save_button.isEnabled()
    assert w.binding() == ("乙", "", True)


def test_pending(qtbot, tmp_path):
    state = {"entries": {"A": ["小吃", "2026-03-03 12:00:00", "支出", "餐饮", 2300, "甲"]}}
    archive.refresh(state)
    d = PendingDialog(state, tmp_path)
    qtbot.addWidget(d)
    assert not d.submit.isEnabled()
    assert d.checks[GROUPS[0]].isEnabled()
    assert not d.checks[GROUPS[1]].isEnabled()
    d.checks[GROUPS[0]].click()
    assert d.submit.isEnabled()


def test_alipay_redaction_includes_ascii_dots_and_absent_account(qtbot, tmp_path):
    for account in ("138...1234", "138****1234", ""):
        bill = Bill(tmp_path / "账单.csv", "digest", "支付宝", "甲", account, "", "", "", [])
        d = BindingDialog(bill, {"成员": []}, ["甲"])
        qtbot.addWidget(d)
        d.member.setCurrentText("甲")
        assert not d.save_button.isEnabled()
        for mode in ("=", "+"):
            d.account.setCurrentIndex(d.account.findData(mode))
            assert d.binding() == ("甲", mode, False)
            assert d.save_button.isEnabled()
