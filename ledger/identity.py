"""账单归属、可信转账标识和逐账户的导出时段。"""

import re
from collections import defaultdict
from datetime import datetime, timedelta

from .model import Bill, stamp, uid


def _accounts(config, platform=None):
    for m in config["成员"]:
        for a in m.get("账户", []):
            if not platform or a["平台"] == platform:
                yield m["姓名"], a


def _full(text):
    return bool(text) and not re.search(r"[＊*•…]|\.{3}", text)


def _check_alipay(bill, accounts):
    if not _full(bill.account):
        return
    hits = [(m, a) for m, a in accounts if a.get("账号") == bill.account]
    if len(hits) > 1 or any((a.get("实名") or m) != bill.label for m, a in hits):
        raise ValueError("支付宝完整账号与实名或历史绑定冲突，请核实原件和配置中的账户")


def suggest(bill: Bill, config, bills=()) -> tuple[str, str, str]:
    """返回成员名、账户编号、识别依据。空成员须逐份确认。"""
    accounts = list(_accounts(config, bill.platform))
    if bill.platform == "支付宝":
        _check_alipay(bill, accounts)
    saved = config["文件归属"].get(bill.digest)
    if saved:
        if not saved.get("所属成员") or not saved.get("账户编号"):
            raise ValueError("已归档文件缺少归属，请检查配置中的文件归属")
        return saved["所属成员"], saved["账户编号"], "已导入，自动跳过"
    if bill.platform == "支付宝":
        for other in bills:
            if other.platform != bill.platform or other.digest == bill.digest:
                continue
            if _full(bill.account) and bill.account == other.account and bill.label != other.label:
                raise ValueError("同一支付宝完整账号出现不同实名，请核实来源")
            if not _full(bill.account) and bill.account == other.account:
                return "", "", "同批脱敏账号重复，请逐份选择账户"
            if bill.label == other.label and bill.account != other.account:
                return "", "", "同名不同账号，请确认"
        matches = [(m, a) for m, a in accounts if a.get("账号") == bill.account]
        if matches and _full(bill.account):
            name, account = matches[0]
            reason = "已绑定账号"
        elif matches or any(bill.label in (m, a.get("实名")) for m, a in accounts):
            return "", "", "同名或脱敏账号，请确认"
        else:
            name, account, reason = bill.label, {}, "账单实名"
    else:
        if not bill.label:
            return "", "", "空昵称，仅绑定本文件"
        matches = [(m, a) for m, a in accounts if bill.label in [x.strip() for x in a.get("昵称", [])]]
        if not matches:
            return "", "", "首次出现"
        if len(matches) != 1:
            return "", "", "昵称重名，请逐份确认"
        name, account = matches[0]
        if any(
            b.platform == "微信" and b.label == bill.label and b.member and b.member != name for b in bills
        ):
            return "", "", "同批昵称归属冲突，请逐份确认"
        reason = "历史映射"
    if any(m["姓名"] != name and m["姓名"] in bill.path.stem for m in config["成员"]):
        return "", "", "文件名与归属冲突，请确认"
    return name, account.get("编号", ""), reason


def bind(bill: Bill, config, member: str, account="", remember=False) -> str:
    """指定账户编号，+ 独立新增，= 明确将同成员同实名的相同脱敏账号归为一户。"""
    member = member.strip()
    if not member or member in ("未标明", "全家"):
        raise ValueError("请选择有效成员")
    accounts = list(_accounts(config, bill.platform))
    owned = [a for m, a in accounts if m == member]
    default_wechat = bill.platform == "微信" and not account and not owned
    shared_id = ""
    if account == "=" and (bill.platform != "支付宝" or _full(bill.account)):
        raise ValueError("仅支付宝脱敏账号可手动指定为同一账户")
    saved = config["文件归属"].get(bill.digest)
    if saved:
        if saved.get("所属成员") != member or (account and saved.get("账户编号") != account):
            raise ValueError("文件与已归档归属冲突")
        account = saved.get("账户编号")
        if not account:
            raise ValueError("已归档文件缺少账户编号")
    if bill.platform == "支付宝":
        _check_alipay(bill, accounts)
        hits = [(m, a) for m, a in accounts if a.get("账号") == bill.account]
        if hits and _full(bill.account):
            owner, bound = hits[0]
            if member != owner or (account and account != bound["编号"]):
                raise ValueError("支付宝完整账号已绑定，不能改给其他成员或账户")
            account = bound["编号"]
        elif account == "=":
            shared_id = "A" + uid("脱敏账号", member, bill.label, bill.account)
            account = shared_id if any(a["编号"] == shared_id for a in owned) else "+"
        elif hits and not account:
            raise ValueError("脱敏账号重复，请选择已有账户或新增账户")
        elif not account:
            account = "+"
    elif not account:
        if len(owned) > 1:
            raise ValueError("该成员有多个微信账户，请指定账户或新增账户")
        account = owned[0]["编号"] if owned else "+"

    if account == "+":
        person = next((m for m in config["成员"] if m["姓名"] == member), None)
        if not person:
            person = {"编号": "M" + uid(member), "姓名": member, "账户": []}
            config["成员"].append(person)
        key = bill.account if _full(bill.account) else bill.digest
        if default_wechat:
            # 首个默认微信账户应与同一批账单的拖入顺序无关。
            key = "微信默认账户"
        account = shared_id or ("W" if bill.platform == "微信" else "A") + uid(person["编号"], key)
        if any(a["编号"] == account for _, a in accounts):
            raise ValueError("账户已存在，请选择已有账户")
        target = {"编号": account, "平台": bill.platform, "昵称": [], "可信转账别名": []}
        if bill.platform == "支付宝":
            target.update(实名=bill.label, 账号=bill.account)
        person.setdefault("账户", []).append(target)
    else:
        target = next((a for a in owned if a["编号"] == account), None)
        if not target:
            raise ValueError("账户不存在或不属于所选成员与平台")
        if bill.platform == "支付宝":
            prior = target.get("账号", "")
            if (_full(prior) and _full(bill.account) and prior != bill.account) or (
                target.get("实名", bill.label) != bill.label
            ):
                raise ValueError("支付宝账户与账单不匹配，请检查账号和实名")
            if not prior or _full(bill.account):
                target["账号"] = bill.account
            target["实名"] = bill.label

    if remember and bill.label and bill.platform == "微信":
        if remember == "replace":
            for _, a in accounts:
                a["昵称"] = [s for s in a.get("昵称", []) if s.strip() != bill.label]
        names = target.setdefault("昵称", [])
        if bill.label not in map(str.strip, names):
            names.append(bill.label)
    bill.member, bill.account_id = member, account
    for row in bill.rows:
        row.member, row.account = member, account
    return account


def aliases(config) -> dict[tuple[str, str], set[str]]:
    result = defaultdict(set)
    for name, account in _accounts(config):
        for alias in [account.get("账号", ""), *account.get("可信转账别名", [])]:
            alias = alias.strip()
            if _full(alias) and alias != "/":
                result[account["平台"], alias].add(name)
    return dict(result)


_SECOND = timedelta(seconds=1)


def _intervals(bills):
    windows = sorted(
        (datetime.fromisoformat(b.start), datetime.fromisoformat(b.end))
        for b in bills
        if b.complete and b.start and b.end
    )
    merged = []
    overlap = False
    for start, end in windows:
        if merged and start <= merged[-1][1] + _SECOND:
            overlap |= start <= merged[-1][1]
            merged[-1] = merged[-1][0], max(end, merged[-1][1])
        else:
            merged.append((start, end))
    return merged, overlap


def coverage(bills, config, until="", start="") -> list[str]:
    """按账户合并闭区间。默认检查到上一自然月最后一秒。"""
    cutoff = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0) - _SECOND
    if until:
        cutoff = datetime.fromisoformat(stamp(until))
        if len(str(until)) == 10:
            cutoff = cutoff.replace(hour=23, minute=59, second=59)
    groups = {(m, a["平台"], a["编号"]): [] for m, a in _accounts(config)}
    for bill in bills:
        groups.setdefault((bill.member, bill.platform, bill.account_id), []).append(bill)
    messages = []
    for (member, platform, key), group in sorted(groups.items()):
        prefix = f"{member} · {platform} · {key[:8]} "
        merged, overlap = _intervals(group)
        if not merged:
            messages.append(prefix + ("范围未知" if group else "尚未导入") + "，可能影响代付和转账核对")
            continue
        if any(not b.complete for b in group):
            messages.append(prefix + "部分文件范围未知或只含部分交易")
        first, last = merged[0][0], merged[-1][1]
        status = "有重叠，将按订单去重" if overlap else "已覆盖"
        messages.append(prefix + status + " " + "、".join(f"{a} 至 {b}" for a, b in merged))
        if last > cutoff:
            messages.append(prefix + f"截至 {last}")
        cursor = datetime.fromisoformat(stamp(start)) if start else first
        if not start:
            messages.append(prefix + f"{first} 前未验证")
        for left, right in [*merged, (cutoff + _SECOND, cutoff + _SECOND)]:
            end = min(cutoff, left - _SECOND)
            if cursor <= end:
                messages.append(
                    prefix
                    + f"缺口 {cursor} 至 {end}，建议补导 {cursor.date()} 至 {end.date()}，可能影响代付和转账核对"
                )
            cursor = max(cursor, right + _SECOND)
            if cursor > cutoff:
                break
    return messages
