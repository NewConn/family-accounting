"""Verified statement intervals. No inference from latest purchase or historical rows."""

from calendar import monthrange
from datetime import datetime, timedelta

from .identity import _SECOND, _accounts, _intervals
from .ui import previous_bills


def accounts(state, bills=None):
    groups = {(name, a["平台"], a["编号"]): [] for name, a in _accounts(state["config"])}
    for b in previous_bills(state) if bills is None else bills:
        groups.setdefault((b.member, b.platform, b.account_id), []).append(b)
    return groups


def gap_count(state, now=None):
    cutoff = (now or datetime.now()).replace(day=1, hour=0, minute=0, second=0, microsecond=0) - _SECOND
    count = 0
    for group in accounts(state).values():
        spans, _ = _intervals(group)
        verified = [(a, b) for a, b in spans if a <= cutoff]
        if verified and (len(verified) > 1 or verified[-1][1] < cutoff):
            count += 1
    return count


def assess(bills, year, month, start=None, now=None):
    """start is an optional date. Unknown dates and current month never count as missing."""
    now = (now or datetime.now()).replace(microsecond=0)
    left = datetime(year, month, 1)
    right = datetime(year, month, monthrange(year, month)[1], 23, 59, 59)

    def status(name, detail, missing=0, complete=False):
        return {"label": name, "detail": detail, "missing": missing, "complete": complete}

    if left > now:
        return status("—", "尚未到这个月份。")
    spans, _ = _intervals(bills)
    if (year, month) == (now.year, now.month):
        covered = "、".join(f"{max(left, a)} 至 {min(now, b)}" for a, b in spans if a <= now and b >= left)
        text = f"本月完整账单已覆盖 {covered}。月末后再检查。" if covered else "本月进行中，月末后再检查。"
        return status("进行中", text)
    overlap = False
    prior = None
    raw = sorted(
        (datetime.fromisoformat(b.start), datetime.fromisoformat(b.end))
        for b in bills
        if b.complete and b.start and b.end
    )
    for a, b in raw:
        if b < left or a > right:
            continue
        if prior and a <= prior:
            overlap = True
        prior = max(prior or b, b)
    since = datetime.combine(start, datetime.min.time()) if start else spans[0][0] if spans else None
    if since is None or since > right:
        return status("未验证", "尚无可验证的完整时段。可设置检查起点或补导完整账单。")
    cursor = max(left, since)
    gaps = []
    for a, b in spans + [(right + _SECOND, right + _SECOND)]:
        if cursor > right:
            break
        if cursor < a:
            gaps.append((cursor, min(right, a - _SECOND)))
        cursor = max(cursor, b + _SECOND)
    earlier = f"{since} 之前未验证。" if since > left else ""
    if not gaps:
        if earlier:
            return status("部分覆盖", earlier + "其余时段完整。")
        return status(
            "重叠已覆盖" if overlap else "完整",
            "完整账单已覆盖全月。" + ("重叠部分按订单去重。" if overlap else ""),
            complete=True,
        )
    days = set()
    for a, b in gaps:
        for i in range((b.date() - a.date()).days + 1):
            days.add(a.date() + timedelta(days=i))
    size = len(days)
    name = (
        "未导入"
        if gaps == [(left, right)]
        and not any(b.start and b.end and b.start[:7] <= left.strftime("%Y-%m") <= b.end[:7] for b in bills)
        else f"缺 {size} 天"
    )
    detail = "、".join(f"{a} 至 {b}" for a, b in gaps)
    return status(
        name, f"{earlier}未覆盖 {detail}。建议补导 {left.date()} 至 {right.date()} 全部交易。", size
    )
