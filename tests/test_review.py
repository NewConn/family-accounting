from ledger.model import Result, Row, detail, issue
from ledger.review import accept_missing, suggestions


def test_review_accepts_only_eligible_items():
    r = Row(
        "微信",
        "digest",
        31,
        "2026-04-01 18:02:33",
        "转账",
        "某店",
        "付款",
        "支出",
        3000,
        "",
        "已支付",
        "1",
        "",
        member="甲",
    )
    q = issue(r, "P1", "历史区间内请核实是否漏记", "确认是另一笔")
    res = Result(
        details=[detail(r, "P1", "待核对", "待核对")], issues=[q, issue(r, "P2", "退款", "关联退款")]
    )
    opts = suggestions(res)
    assert len(opts) == 1
    cfg = {"核对决定": []}
    accept_missing(cfg, opts, ["P1"])
    assert cfg["核对决定"][0]["动作"] == "确认是另一笔"
    assert cfg["核对决定"][0]["证据指纹"] == q["证据指纹"]
