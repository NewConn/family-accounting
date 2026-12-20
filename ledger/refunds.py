"""仅在同一平台账户内归集退款，快照已经包含的金额只作佐证。"""

import re
from collections import defaultdict

from .model import money


def is_refund(r):
    return (
        r.status == "退款成功" or r.kind == "退款" or r.kind.endswith("-退款") or r.kind.endswith("－退款")
    )


def cumulative(r):
    if r.status in ("已全额退款", "对方已退还", "已全额退还", "已退还"):
        return r.cents
    if r.status.startswith("已退款"):
        match = re.fullmatch(r"已退款\s*[(（](.+)[)）]", r.status) or re.fullmatch(
            r"已退款\s*([¥￥].+)", r.status
        )
        if match:
            try:
                return money(match[1])
            except ValueError:
                pass
        return -1
    return None


def _support(r, o):
    if r.time < o.time or o.direction != "支出":
        return False
    party = r.party.removesuffix("-退款")
    return bool(
        party
        and party == o.party
        or r.product
        and r.product == o.product
        and r.product not in ("转账", "付款", "商品", "购物", "退款")
    )


def reconcile_refunds(events):
    originals = defaultdict(list)
    by_order = {}
    for e in events.values():
        if e.role == "退款" or e.parent:
            continue
        r = e.row
        originals[r.platform, r.account].append(e)
        if r.order:
            by_order[r.platform, r.account, r.order] = e
    for e in events.values():
        if e.role != "退款" or e.skip:
            continue
        r = e.row
        pool = originals[r.platform, r.account]
        if r.status in ("已取消", "已撤销", "退款失败", "交易关闭", "失败"):
            e.skip = "退款未生效"
            continue
        target = None
        candidates = []
        manual = e.actions.get("关联退款")
        if manual:
            target = events.get(str(manual.get("目标编号", "")))
            if target not in pool:
                e.hold("核对决定关联退款目标无效或账户不符", "关联退款")
                continue
        elif r.platform == "支付宝":
            prefix = re.split(r"[_*]", r.order, maxsplit=1)[0]
            target = by_order.get((r.platform, r.account, prefix))
        else:
            target = by_order.get((r.platform, r.account, r.merchant))
            if not target and r.merchant:
                candidates = [x for x in pool if x.row.merchant == r.merchant]
                if len(candidates) == 1:
                    target = candidates[0]
            if not target and not candidates:
                possible = [x for x in pool if _support(r, x.row) and x.row.cents >= r.cents]
                candidates = [x for x in possible if cumulative(x.row) == r.cents]
                if len(candidates) == 1 and not (
                    candidates[0].row.exported and r.time > candidates[0].row.exported
                ):
                    target = candidates[0]
                if not candidates:
                    candidates = [x for x in possible if cumulative(x.row) is not None] or possible
        if not target:
            certain = bool(candidates) and all((cumulative(x.row) or 0) > 0 for x in candidates)
            msg = "退款佐证未能唯一对应，不另扣款" if certain else "退款缺少唯一原单，请补齐账单或指定原单"
            e.hold(msg, "关联退款", candidates)
            if not certain:
                for x in candidates:
                    x.hold("可能有未核实退款 " + e.key, "关联退款")
            continue
        o = target.row
        mismatch = (
            not manual
            and r.platform == "支付宝"
            and any(
                a and b and a != b
                for a, b in [(r.merchant, o.merchant), (r.party, o.party), (r.counter, o.counter)]
            )
        )
        if (
            e.problem
            or mismatch
            or r.time < o.time
            or r.cents <= 0
            or r.cents > o.cents
            or not (r.status in ("退款成功", "已退款") or cumulative(r) == r.cents)
        ):
            target.hold("退款时间、金额、状态或商户与原单冲突 " + e.key, "关联退款")
            e.hold("退款关联证据冲突", "关联退款", [target])
            continue
        target.refunds.append(e)
    for group in originals.values():
        for x in group:
            r = x.row
            state = cumulative(r)
            total = sum(e.row.cents for e in x.refunds)
            if state is None:
                x.amount = total
            else:
                after = sum(e.row.cents for e in x.refunds if r.exported and e.row.time > r.exported)
                x.amount = state + after
                if state < 0 or total - after > state:
                    x.hold("退款明细与原单累计状态冲突")
                elif total - after < state:
                    x.notes.append("按原单累计退款，佐证不全")
            if x.amount > r.cents:
                x.hold("累计退款超过原金额")
