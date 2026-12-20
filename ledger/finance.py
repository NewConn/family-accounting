"""Independent balance histories, frozen inventories and principal ledgers.

Commands receive integer fen and ISO business dates. Sequence numbers order
same-day records. A revised inventory inherits its original sequence number.
"""

import re
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

HOME = "家庭共有"
LIQUID = ("现金", "活期存款", "第三方支付余额")
ASSETS = (*LIQUID, "定期存款", "投资理财", "公积金", "保险现金价值", "黄金", "其他资产")
DEBTS = ("信用卡", "消费信贷", "房贷", "车贷", "其他机构贷款")
SIDES = ("应收", "应付")
UNKNOWN = "资料不足"


def today():
    return date.today().isoformat()


def check(ok, message):
    if not ok:
        raise ValueError(message)


def day(value, future=False):
    try:
        d = date.fromisoformat(value)
        check(d.isoformat() == value and d.year >= 1900, "日期请按年-月-日填写")
    except TypeError, ValueError:
        raise ValueError("日期请按年-月-日填写，例如 2025-01-31") from None
    check(future or value <= today(), "业务日期不能晚于今天")
    return value


def amount(value, positive=False):
    check(type(value) is int and 0 <= value <= 999_999_999_999_999, "金额须为非负整数分，最多 13 位整数元")
    check(not positive or value > 0, "本金必须大于零")
    return value


def cents(value):
    text = str(value).strip()
    check(
        re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?", text),
        "请填写非负金额，最多两位小数",
    )
    return amount(int(Decimal(text.replace(",", "")) * 100))


def money(value):
    return UNKNOWN if value is None else f"{Decimal(value) / 100:,.2f}"


def required(value, title):
    check(isinstance(value, str) and value.strip(), f"请填写{title}")
    return value.strip()


def _uid():
    return uuid4().hex


def _item(table, key):
    check(key in table, "编号无效，请刷新后重试")
    return table[key]


def _lookup(table, name):
    return table.setdefault(name, _uid()) if name else ""


def _details(c):
    details = {
        key: str(c.get(key, "")).strip()
        for key in (
            "name",
            "category",
            "code",
            "start",
            "due",
            "rate",
            "quantity",
            "weight",
            "price",
            "note",
        )
    }
    required(details["name"], "名称")
    check(
        details["category"] not in (*SIDES, "应收款", "应付款", "个人应付", "房产", "车辆"),
        "个人借贷请在借贷管理登记，房产和车辆估值不纳入",
    )
    for k in ("start", "due"):
        if details[k]:
            day(details[k], True)
    check(not details["due"] or details["due"] >= details["start"], "到期日不能早于起息日")
    for k in ("rate", "quantity", "weight", "price"):
        if details[k]:
            check(
                re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", details[k]), "利率、数量、重量和参考单价须为非负数字"
            )
    cost = c.get("cost")
    return dict(details, cost=None if cost is None else amount(cost))


def _product(data, c, key, seq):
    products = data["products"]
    op = c["op"]
    if op == "product":
        check(key not in products, "产品编号已存在")
        d = day(c["date"])
        account = c.get("account_id")
        if not account:
            tail = c.get("tail", "").strip()
            check(not tail or re.fullmatch("[0-9]{1,4}", tail), "银行卡只填写末尾 1 至 4 位数字")
            member = required(c.get("member", HOME), "持有人")
            bank = c.get("bank", "").strip()
            account = _uid()
            data["accounts"][account] = {
                "account": c.get("account", "").strip() or required(c.get("name"), "名称"),
                "tail": tail,
                "member": member,
                "bank": bank,
                "member_id": _lookup(data["members"], member),
                "bank_id": _lookup(data["banks"], bank),
            }
        info = _item(data["accounts"], account)
        side = c.get("side", "资产")
        check(side in ("资产", "负债"), "请选择资产或负债")
        cat = c.get("category") or ("现金" if side == "资产" else "其他机构贷款")
        p = products[key] = dict(
            **info,
            account_id=account,
            id=key,
            side=side,
            date=d,
            open_seq=seq,
            closed="",
            records=[],
            **_details(dict(c, category=cat)),
        )
        if c.get("amount") is None:
            return
    else:
        p = _item(products, key)
        if op == "edit_product":
            check(
                all(c.get(k, p[k]) == p[k] for k in ("member", "bank", "account_id", "side")),
                "不能转移历史所有权或改变类型，请另建账户",
            )
            p.update(_details(p | c))
            return
        d = day(c["date"])
        check(d >= p["date"] and (not p["closed"] or d < p["closed"]), "只能在建档日起、结清日前更新")
    prev = record(p, d)
    if op == "close":
        check(not p["closed"] and all(r["date"] <= d for r in p["records"]), "请核对结清日和后续余额记录")
        check(c.get("confirm"), "请确认结清日期并将该项记零")
        p.update(closed=d, close_seq=seq)
        value = 0
    else:
        value = amount(c["amount"])
        check(not prev or prev["date"] != d or c.get("confirm"), "当天已有记录，请核对新旧余额并确认")
    p["records"].append(
        {
            "date": d,
            "seq": seq,
            "amount": value,
            "note": c.get("note", ""),
            "source": {"product": "建档", "balance": "单项更新", "close": "结清"}[op],
        }
    )


def record(p, d, seq=float("inf")):
    return max(
        (r for r in p["records"] if (r["date"], r["seq"]) <= (d, seq)),
        key=lambda r: (r["date"], r["seq"]),
        default=None,
    )


def _loan(data, c, key, seq):
    op = c["op"]
    payment = op.endswith("payment")
    table = data["payments" if payment else "loans"]
    edit = op.startswith(("edit_", "void_"))
    if edit:
        old = _item(table, key)
        required(c.get("reason"), "更正或作废原因")
        if op.startswith("void_"):
            check(
                payment or not any(r["loan"] == key for r in data["payments"].values()),
                "请先处理该借据的还款记录",
            )
            del table[key]
            return
        c = old | c
        seq = old["seq"]
    else:
        check(key not in table, "已登记，请勿重复提交")
    common = {
        "id": key,
        "date": day(c["date"]),
        "seq": seq,
        "amount": amount(c["amount"], not payment),
        "note": c.get("note", "").strip(),
    }
    if payment:
        interest = amount(c.get("interest", 0))
        check(interest + common["amount"] > 0, "本金和利息至少一项大于零")
        table[key] = dict(common, loan=c["loan"], interest=interest)
    else:
        side = c.get("side", "应收")
        check(side in SIDES, "方向无效")
        person = c.get("person")
        if not person:
            name = required(c.get("name"), "往来人姓名")
            alias = c.get("alias", "").strip()
            for other in data["people"].values():
                if other["name"] == name:
                    check(
                        alias and alias != other["alias"], "已有同名往来人，请选择已有对象或填写不同的称呼"
                    )
            person = _uid()
            data["people"][person] = {"name": name, "alias": alias}
        _item(data["people"], person)
        member = required(c.get("member", HOME), "家庭成员")
        due = c.get("due", "")
        opening = bool(c.get("opening"))
        if due:
            check(day(due, True) >= common["date"] or opening, "到期日不能早于借款日")
        table[key] = dict(
            common,
            person=person,
            member=member,
            member_id=_lookup(data["members"], member),
            due=due,
            opening=opening,
            terms=c.get("terms", ""),
            side=side,
        )
    _check_loans(data)


def _check_loans(data):
    remaining = {}
    for key, r in data["loans"].items():
        check(r["id"] == key and r["side"] in SIDES, "借据资料不完整")
        _item(data["people"], r["person"])
        day(r["date"])
        remaining[key] = amount(r["amount"], True)
    for r in sorted(data["payments"].values(), key=lambda p: (p["date"], p["seq"])):
        key = r["loan"]
        loan = _item(data["loans"], key)
        check(day(r["date"]) >= loan["date"], "还款不能早于借款或期初日")
        check(amount(r["amount"]) + amount(r["interest"]) > 0, "本金和利息不能全为零")
        remaining[key] -= r["amount"]
        check(remaining[key] >= 0, f"{r['date']} 出现超还，请核对本次本金及后续还款")


def loans(state, d=None, member="", query="", status=""):
    """One line per outstanding, settled or unknown loan at the requested date."""
    data = state.get("finance", {})
    d = d or today()
    payments = defaultdict(list)
    for p in data.get("payments", {}).values():
        if p["date"] <= d:
            payments[p["loan"]].append(p)
    results = []
    for key, r in data.get("loans", {}).items():
        if member and member != r["member"]:
            continue
        person = data["people"][r["person"]]
        name = person["name"] + (" · " + person["alias"] if person["alias"] else "")
        if query.casefold() not in " ".join([name, r["note"], r["terms"]]).casefold():
            continue
        unknown = r["date"] > d
        if unknown and not r["opening"]:
            continue
        paid = sorted(payments[key], key=lambda p: (p["date"], p["seq"]))
        principal = sum(p["amount"] for p in paid)
        balance = None if unknown else r["amount"] - principal
        overdue = bool(balance and r["due"] and r["due"] < d)
        label = "期初前未知" if unknown else "已结清" if balance == 0 else "已逾期" if overdue else "未结清"
        if status and status != ("已结清" if balance == 0 else r["side"]):
            continue
        results.append(
            dict(
                r,
                name=name,
                balance=balance,
                paid=principal,
                interest=sum(p["interest"] for p in paid),
                payments=paid,
                status=label,
                confirmed=paid[-1]["date"] if paid else r["date"],
            )
        )
    return sorted(results, key=lambda r: (r["name"], r["date"], r["seq"]))


def inventory(state, d, seq=None):
    rows = []
    point = (d, seq if seq is not None else float("inf"))
    for p in state.get("finance", {}).get("products", {}).values():
        if point < (p["date"], p["open_seq"]) or (p["closed"] and (p["closed"], p["close_seq"]) <= point):
            continue
        r = record(p, *point) or {}
        row = {
            k: p[k]
            for k in (
                "id",
                "account_id",
                "member",
                "bank",
                "account",
                "tail",
                "name",
                "category",
                "side",
                "cost",
            )
        }
        rows.append(
            dict(row, amount=r.get("amount"), date=r.get("date", ""), source=r.get("source", "待确认"))
        )
    return rows


def _loan_rows(state, d):
    return [
        {
            "id": r["id"],
            "member": r["member"],
            "name": r["name"],
            "person": r["person"],
            "side": r["side"],
            "date": r["confirmed"] if r["balance"] is not None else "",
            "amount": r["balance"],
            "source": r["status"],
        }
        for r in loans(state, d)
        if r["balance"] != 0
    ]


def _sum(lines):
    values = [r["amount"] for r in lines]
    return None if None in values else sum(values)


def _summary(rows, notes):
    by_side = lambda side: [r for r in notes if r["side"] == side]
    assets = [r for r in rows if r["side"] == "资产"] + by_side("应收")
    debts = [r for r in rows if r["side"] == "负债"] + by_side("应付")
    a, b = _sum(assets), _sum(debts)
    return {
        "assets": a,
        "debts": b,
        "net": None if None in (a, b) else a - b,
        "receivable": _sum(by_side("应收")),
        "payable": _sum(by_side("应付")),
        "available": _sum(r for r in assets if r.get("category") in LIQUID),
        "known_assets": sum(r["amount"] or 0 for r in assets),
        "known_debts": sum(r["amount"] or 0 for r in debts),
    }


def totals(state):
    d = today()
    rows = inventory(state, d)
    notes = _loan_rows(state, d)
    dates = [r["date"] for r in rows + notes if r["date"]]
    summary = _summary([r for r in rows if r["amount"] is not None], notes)
    return dict(
        summary,
        first=min(dates, default=""),
        last=max(dates, default=""),
        unknown=sum(r["amount"] is None for r in rows),
        people=len({r["person"] for r in notes if r["side"] == "应收"}),
        overdue=sum(r["amount"] for r in notes if r["side"] == "应收" and r["source"] == "已逾期"),
    )


def snapshots(state):
    latest = {r["date"]: r for r in state.get("finance", {}).get("snapshots", [])}
    return [latest[d] for d in sorted(latest)]


def checklist(state, d):
    previous = next((s for s in snapshots(state) if s["date"] == d), None)
    return inventory(state, d, previous["seq"] if previous else None)


def stale(state, snapshot):
    """Review hint only. Never propagate a later correction into frozen data."""

    def signature(rows):
        return sorted(
            (r["id"], r["date"], r["amount"], r["side"], r["member"], r.get("person")) for r in rows
        )

    d = snapshot["date"]
    return signature(inventory(state, d, snapshot["seq"])) != signature(snapshot["rows"]) or signature(
        _loan_rows(state, d)
    ) != signature(snapshot["loans"])


def _snapshot(state, c, key, seq):
    data = state["finance"]
    d = day(c["date"])
    values = {k: amount(v) for k, v in c.get("values", {}).items() if v is not None}
    old = next((s for s in snapshots(state) if s["date"] == d), None)
    if old:
        seq = old["seq"]
    rows = inventory(state, d, seq)
    check(values.keys() <= {r["id"] for r in rows}, "存在失效项目，请刷新盘点清单")
    if c["op"] == "draft":
        data["drafts"][d] = {"values": values, "seq": len(data["log"]) + 1}
        return
    if old:
        required(c.get("reason"), "修订原因")
        for r in rows:
            if r["source"] == "盘点" and r["date"] == d:
                values.setdefault(r["id"], r["amount"])
        for p in data["products"].values():
            p["records"] = [r for r in p["records"] if r["seq"] != seq]
    loans_at_date = _loan_rows(state, d)
    check(rows or loans_at_date, "该日期没有可盘点的项目，请核对建档日或借款日")
    carry = 0
    for r in rows:
        pid = r["id"]
        p = data["products"][pid]
        previous = record(p, d, seq)
        r["previous"] = previous["amount"] if previous else None
        if pid in values:
            value = values[pid]
            p["records"].append(
                {"date": d, "seq": seq, "amount": value, "note": c.get("reason", ""), "source": "盘点"}
            )
            r.update(
                amount=value,
                date=d,
                source="盘点",
                status="确认未变" if r["previous"] == value else "已更新",
            )
        else:
            check(r["amount"] is not None, f"「{r['name']}」没有余额，请填写或核对建档日期")
            check(c.get("carry"), "请确认未填写项目沿用原余额及原确认日")
            carry += 1
            r.update(status="沿用")
    summary = _summary(rows, loans_at_date)
    check(summary["net"] is not None or c.get("partial"), "期初前未知，请明确选择部分盘点")
    check(not any(s["id"] == key for s in data["snapshots"]), "该盘点已提交")
    data["snapshots"].append(
        dict(
            id=key,
            seq=seq,
            date=d,
            version=old["version"] + 1 if old else 1,
            recorded=datetime.now().isoformat(timespec="seconds"),
            reason=c.get("reason", ""),
            rows=rows,
            loans=loans_at_date,
            carry=carry,
            **summary,
        )
    )
    data["drafts"].pop(d, None)


def compare(first, last):
    def indexed(s):
        return {(r["side"], r["id"]): r for r in s["rows"] + s["loans"]}

    a, b = indexed(first), indexed(last)
    result = []
    for k in dict.fromkeys((*a, *b)):
        left, right = a.get(k, {}), b.get(k, {})
        before, after = left.get("amount", 0), right.get("amount", 0)
        status = []
        if not left:
            status.append("新增")
        if not right:
            status.append("结清")
        if any(row.get("status") == "沿用" for row in (left, right)):
            status.append("沿用")
        if None in (before, after):
            status.append("缺失")
        result.append(
            dict(
                right or left,
                before=before,
                after=after,
                delta=None if None in (before, after) else after - before,
                status="、".join(status) or "可比",
            )
        )
    return result


def apply(state, command):
    """Validate against a working copy, then replace only the finance branch."""
    c = deepcopy(command)
    op = c["op"]
    data = deepcopy(state.get("finance", {}))
    for k in ("products", "accounts", "members", "banks", "people", "loans", "payments", "drafts"):
        data.setdefault(k, {})
    data.setdefault("snapshots", [])
    seq = len(data.setdefault("log", [])) + 1
    key = required(c.get("id", _uid()), "编号")
    if "book_id" in c:
        check(c["book_id"] == state["book_id"], "账本已切换，请重新打开")
    if "expected" in c:
        check(c["expected"] == seq - 1, "盘点资料已变化，请刷新核对")
    if "token" in c:
        check(all(r["command"].get("token") != c["token"] for r in data["log"]), "此次操作已经提交")
    old = None
    if op in ("product", "balance", "close", "edit_product"):
        if op == "edit_product":
            old = {k: v for k, v in _item(data["products"], key).items() if k != "records"}
        _product(data, c, key, seq)
    elif op in ("loan", "payment", "edit_loan", "edit_payment", "void_loan", "void_payment"):
        old = data["payments" if op.endswith("payment") else "loans"].get(key)
        _loan(data, c, key, seq)
    elif op in ("snapshot", "draft"):
        _snapshot(dict(state, finance=data), c, key, seq)
    else:
        raise ValueError("未识别的财务操作")
    data["log"].append(
        {"id": key, "at": datetime.now().isoformat(timespec="seconds"), "command": c, "before": old}
    )
    state["finance"] = data
    return key


def validate(state):
    """Check business invariants independently of the backup checksum."""
    data = state.get("finance", {})
    if not data:
        return
    try:
        _check_loans(data)
        for key, p in data["products"].items():
            account = _item(data["accounts"], p["account_id"])
            check(p["id"] == key and all(p[k] == v for k, v in account.items()), "账户资料不一致")
            start = day(p["date"])
            check(p["side"] in ("资产", "负债"), "产品类型错误")
            for r in p["records"]:
                amount(r["amount"])
                check(
                    (start, p["open_seq"]) <= (day(r["date"]), r["seq"])
                    and (not p["closed"] or (r["date"], r["seq"]) <= (p["closed"], p["close_seq"])),
                    "余额日期错误",
                )
            if p["closed"]:
                last = record(p, day(p["closed"]))
                check(last and last["amount"] == 0 and last["source"] == "结清", "已结清账户仍有余额")
        versions = defaultdict(int)
        for s in data["snapshots"]:
            d = day(s["date"])
            versions[d] += 1
            check(versions[d] == s["version"], "快照版本不连续")
            for r in s["rows"]:
                _item(data["products"], r["id"])
                amount(r["amount"])
                check(day(r["date"]) <= d, "确认日期晚于盘点日")
            for r in s["loans"]:
                if r["amount"] is not None:
                    amount(r["amount"])
            check(all(s[k] == v for k, v in _summary(s["rows"], s["loans"]).items()), "快照汇总与明细不符")
        for d, draft in data["drafts"].items():
            day(d)
            for k, v in draft["values"].items():
                _item(data["products"], k)
                amount(v)
        totals(state)
    except (KeyError, TypeError, AttributeError, IndexError) as e:
        raise ValueError("财务资料结构不完整，请检查备份") from e
