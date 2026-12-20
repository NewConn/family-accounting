"""全量重算平台流水。先识别账户内版本，再处理跨账户的家庭事件。"""

import itertools
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime

from .categories import classify, describe
from .identity import aliases
from .model import Result, Row, detail, issue, stamp, uid
from .reconcile import merge
from .refunds import cumulative, is_refund, reconcile_refunds


def _role(r):
    if is_refund(r):
        return "退款"
    if r.kind == "亲属卡交易" or r.kind == "亲友代付" and "亲情卡" in r.product:
        return "代付"
    if "亲属卡" in r.method or "亲情卡" in r.method:
        return "消费"
    if r.kind == "亲友代付":
        return "代付待核"
    return "原单"


def _identity(r):
    return [r.cents, r.time, r.direction, _role(r), r.party, r.merchant, r.counter]


def _version(r):
    return "V" + uid(
        r.platform, r.account, r.order, _identity(r), r.method, r.status, r.kind, r.product, r.note, r.error
    )


def _key(r):
    fallback = [r.merchant, r.time, r.cents, r.party, _role(r)]
    if not r.merchant:
        fallback.extend((r.source, r.sheet, r.line))
    return "P" + uid(r.platform, r.account, r.order or fallback)


@dataclass(eq=False)
class Event:
    key: str
    row: Row
    versions: list
    fp: str
    role: str
    problem: dict = field(default_factory=dict)
    actions: dict = field(default_factory=dict)
    custom: list = field(default_factory=list)
    refunds: list = field(default_factory=list)
    mirrors: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    skip: str = ""
    parent: str = ""
    ledger_key: str = ""
    amount: int = 0
    external: bool = False
    member: str = ""
    direction: str = ""
    date: str = ""

    def hold(self, reason, action="确认独立收支", candidates=(), preview=""):
        if self.problem:
            return
        if not preview:
            preview = "、".join(
                f"{x.key} {x.row.time} {x.row.cents / 100:.2f} {x.row.source[:10]} 第{x.row.line}行"
                for x in candidates
            )
        target = candidates[0].key if len(candidates) == 1 else ""
        self.problem = issue(self.row, self.key, reason, action, self.fp, target, preview)
        sample = json.loads(self.problem["JSON 示例"])
        if action == "确认独立收支":
            sample.update(成员编号="", 方向=self.direction, 日期=self.date)
        if action == "指定成员":
            sample["成员编号"] = ""
        if action == "指定代付对应的消费单":
            sample["目标编号"] = target
        self.problem["JSON 示例"] = json.dumps(sample, ensure_ascii=False)
        if self.role == "退款":
            self.problem.update(方向="", 疑似退款额=self.row.cents, 涉及金额=None)
        elif self.row.error:
            self.problem.update(涉及金额=None)
        else:
            self.problem.update(方向=self.direction, 疑似退款额=self.amount or None)


def _versions(rows, config, result):
    groups = defaultdict(list)
    choices = defaultdict(list)
    for i, c in enumerate(config.get("核对决定", [])):
        if c.get("启用", True) and str(c.get("对象编号", "")).startswith("P"):
            choices[str(c["对象编号"])].append((i, c))
    for r in rows:
        groups[_key(r)].append(r)
    events = {}
    for k, versions in sorted(groups.items()):
        versions.sort(key=lambda x: (x.exported, _version(x), x.source, x.sheet, x.line))
        latest = versions[-1]
        ids = sorted({_version(r) for r in versions})
        conflict = len(ids) > 1 and (
            len({uid(_identity(r)) for r in versions}) != 1
            or any(not r.exported for r in versions)
            or any(
                (a.exported == b.exported and _version(a) != _version(b))
                or (cumulative(a) or 0) > (cumulative(b) or 0)
                for a, b in itertools.pairwise(versions)
            )
        )
        fp = uid(k, ids if conflict else _version(latest))
        options = choices.pop(k, [])
        accept = [c for i, c in options if c.get("动作") == "采信指定版本"]
        if len(accept) == 1 and accept[0].get("证据指纹") == fp:
            selected = next((r for r in versions if _version(r) == accept[0].get("目标编号")), None)
            if selected:
                latest = selected
                conflict = False
        e = events[k] = Event(
            k, latest, versions, fp, _role(latest), member=latest.member, date=latest.time
        )
        e.direction = "支出" if e.role in ("消费", "代付") else latest.direction
        if (
            conflict
            or accept
            and (
                len(accept) != 1 or accept[0].get("证据指纹") != fp or accept[0].get("目标编号") not in ids
            )
        ):
            preview = "、".join(
                f"{_version(r)} {r.source[:10]} 第{r.line}行 {r.exported} {r.cents / 100:.2f} {r.direction} {r.status}"
                for r in versions
            )
            e.hold("同单版本冲突或采信决定已失效", "采信指定版本", preview=preview)
        if latest.error or latest.cents < 0 or not latest.time:
            e.hold(latest.error or "时间或金额无效", "补齐原件")
        for i, c in options:
            action = str(c.get("动作", ""))
            if action == "单笔改分类":
                if str(c.get("证据指纹")) in {fp, *(uid(k, _version(r)) for r in versions)}:
                    e.custom.append(c)
                else:
                    result.issues.append(issue(latest, k, f"核对决定[{i}] 分类指纹失效", "单笔改分类", fp))
                continue
            if action in (
                "关联已有流水",
                "确认是另一笔",
                "指定合并主记录",
                "解除关联",
                "补全历史成员",
                "关联整组订单",
                "采信指定版本",
            ):
                continue
            if not isinstance(c.get("目标编号", ""), str) or c.get("证据指纹") != fp or action in e.actions:
                e.hold(f"核对决定[{i}] 重复或证据已变化", action)
            e.actions[action] = c
        if not latest.order and len({r.source for r in versions}) < len(versions):
            e.hold("缺号且疑似重复，请核实原件", "补齐原件")
    for k, options in choices.items():
        for i, c in options:
            msg = f"核对决定[{i}] 对象已不存在"
            result.issues.append(
                issue(Row("", "", 0, "", "", "", "", "", 0, "", "", "", ""), k, msg, "停用决定")
            )
    return events


def _missing_ids(events):
    """缺号行不能按金额和时间吞掉另一笔有号交易。"""
    similar = defaultdict(list)
    for e in events.values():
        r = e.row
        if e.skip or e.role == "独立":
            continue
        similar[r.platform, r.account, r.time, r.cents, r.party, e.role].append(e)
    for group in similar.values():
        for e in group:
            if e.row.order:
                continue
            candidates = [
                x for x in group if x is not e and (not e.row.merchant or x.row.merchant == e.row.merchant)
            ]
            if candidates and not any(x in e.mirrors for x in candidates):
                e.hold("缺号且疑似重复", "指定重复行的主单", candidates)


def _decisions(events, config):
    names = {m["编号"]: m["姓名"] for m in config.get("成员", [])}
    for e in events.values():
        ops = e.actions
        if not ops:
            continue
        if len(ops.keys() - {"指定成员"}) > 1:
            e.hold("核对决定动作冲突")
        for action, c in ops.items():
            t = events.get(str(c.get("目标编号", "")))
            member = names.get(str(c.get("成员编号", "")))
            if e.problem:
                if t:
                    t.hold("关联决定冲突 " + e.key)
                continue
            if action == "排除" and c.get("说明"):
                e.skip = "人工排除，" + str(c["说明"])
            elif action == "指定成员" and member:
                e.member = member
                e.notes.append("人工指定成员")
            elif (
                action == "确认独立收支" and member and c.get("方向") in ("支出", "收入") and c.get("日期")
            ):
                try:
                    e.date = stamp(c["日期"])
                except ValueError:
                    e.hold("核对决定日期无效")
                    continue
                e.member = member
                e.direction = c["方向"]
                e.role = "独立"
            elif action == "关联退款" and e.role == "退款":
                continue
            elif action == "确认家里替外人付" and e.role in ("代付", "代付待核"):
                e.external = True
                e.role = "家外代付"
                e.direction = "支出"
            elif action == "确认外人替家里付" and e.role == "消费":
                e.skip = action
            elif (
                action == "指定代付对应的消费单"
                and e.role in ("代付", "代付待核")
                and t
                and t.role == "消费"
            ):
                continue
            elif (
                action == "指定重复行的主单"
                and t
                and t != e
                and not t.problem
                and not t.actions.get(action)
                and t.role == e.role
                and t.row.cents == e.row.cents
                and t.direction == e.direction
            ):
                t.mirrors.append(e)
                e.parent = t.key
                e.skip = "指定重复行"
            else:
                e.hold("核对决定缺少必要信息、角色不符或目标无效", action)
                if t:
                    t.hold("关联决定无效 " + e.key)
    for e in events.values():
        if e.problem:
            for action, c in [
                (c.get("动作"), c)
                for c in config.get("核对决定", [])
                if c.get("启用", True) and c.get("对象编号") == e.key
            ]:
                t = events.get(str(c.get("目标编号", "")))
                if action == "关联退款" and t:
                    t.hold("关联退款决定冲突 " + e.key)


def _cards(events, previous):
    # 来源编号仍用于退款和核对决定。已入账的代付单补齐消费侧后沿用原账本编号。
    counted = set(previous.get("seen", ()))
    for name in ("entries", "archived", "links"):
        counted.update(previous.get(name, {}))
    for saved in previous.get("locked", {}).values():
        counted.update(saved)
    consumers = [e for e in events.values() if e.role == "消费" and not e.skip]
    payers = [e for e in events.values() if e.role in ("代付", "代付待核") and not e.skip]
    pairs = defaultdict(list)
    for p in payers:
        r = p.row
        manual = p.actions.get("指定代付对应的消费单")
        key = r.merchant if r.platform == "支付宝" else r.order
        for e in consumers:
            if r.platform != e.row.platform or r.account == e.row.account:
                continue
            if (
                manual.get("目标编号") == e.key
                if manual
                else p.role == "代付" and key and key == e.row.order
            ):
                pairs[p].append(e)
                pairs[e].append(p)
    for p in payers:
        r = p.row
        matches = pairs[p]
        if len(matches) == 1 and len(pairs[matches[0]]) == 1:
            e = matches[0]
            if e.row.cents != r.cents or p.problem or e.problem:
                p.hold("代付与消费金额或证据冲突", "指定代付对应的消费单", matches)
                e.hold("代付关联证据冲突")
                continue
            p.parent = e.key
            e.mirrors.append(p)
            if p.key in counted and e.key not in counted:
                e.ledger_key = p.key
            if p.amount and e.amount and p.amount != e.amount:
                high, low = sorted([p, e], key=lambda x: x.amount, reverse=True)
                extra = sum(
                    x.row.cents for x in high.refunds if low.row.exported and x.row.time > low.row.exported
                )
                if high.amount - low.amount != extra:
                    e.hold("双侧退款金额不一致")
            if p.amount > e.amount:
                e.amount = p.amount
                e.notes.append("采用代付侧退款")
            e.notes.append("家庭代付")
        elif not matches and "指定成员" in p.actions and not p.actions.get("指定代付对应的消费单"):
            p.notes.append("仅有代付记录")
        else:
            near = [
                e
                for e in consumers
                if e.row.platform == r.platform
                and r.cents == e.row.cents
                and e.row.time
                and r.time
                and abs(
                    (datetime.fromisoformat(e.row.time) - datetime.fromisoformat(r.time)).total_seconds()
                )
                < 300
            ]
            p.hold("代付未找到唯一消费单，需确认家庭关系", "指定代付对应的消费单", matches or near)
            for e in matches:
                e.hold("代付配对不唯一")
    for e in consumers:
        if not e.mirrors:
            if "指定成员" in e.actions and not pairs[e]:
                e.notes.append("缺少代付流水")
            else:
                e.hold("亲情卡缺少代付证据，需确认家庭关系", "指定成员")


def _transfers(events, config):
    trusted = aliases({"成员": config.get("成员", [])})
    names = defaultdict(set)
    transfers = []
    for e in events.values():
        r = e.row
        for label in (r.label, r.member):
            if label:
                names[r.platform, label].add(r.member)
        if (
            not e.parent
            and not e.skip
            and not e.problem
            and e.role not in ("退款", "独立")
            and re.search("转账|红包|群收款|群付款", r.kind)
            and e.direction in ("收入", "支出")
        ):
            transfers.append(e)
    labels = defaultdict(set)
    for m in config.get("成员", []):
        for a in m.get("账户", []):
            for nick in a.get("昵称", []):
                labels[a["平台"], nick].add(m["姓名"])
    for key, owners in labels.items():
        names.setdefault(key, owners)
    pairs = defaultdict(list)
    incoming = defaultdict(list)
    suspects = set()
    for e in transfers:
        r = e.row
        owners = set().union(*(trusted.get((r.platform, s), set()) for s in (r.counter, r.party)))
        if len(owners) == 1:
            e.skip = "家庭账户或可信转账别名"
        elif len(owners) > 1:
            e.hold("转账别名冲突")
        if names.get((r.platform, r.party)):
            suspects.add(e)
        if e.direction == "收入":
            incoming[r.platform, r.cents].append(e)
    for e in suspects:
        if e.direction != "支出":
            continue
        r = e.row
        for x in incoming[r.platform, r.cents]:
            s = x.row
            if (
                r.account != s.account
                and names[r.platform, r.party] == {s.member}
                and names.get((r.platform, s.party)) == {r.member}
                and 0
                <= (datetime.fromisoformat(s.time) - datetime.fromisoformat(r.time)).total_seconds()
                <= 86400
            ):
                pairs[e].append(x)
                pairs[x].append(e)
    for e in suspects:
        if e.skip:
            continue
        if len(pairs[e]) == 1 and len(pairs[pairs[e][0]]) == 1:
            e.skip = "双方昵称互指的家庭转账"
        else:
            e.hold("家庭转账线索不足或多候选", candidates=pairs[e])


def _effective(e):
    r = e.row
    if r.cents == 0:
        return "实付为零"
    if e.role == "独立":
        return ""
    if r.status == "还款成功" or (
        "还款" in r.kind + r.product and "信用卡" in r.kind + r.product and "手续费" not in r.product
    ):
        return "信用卡还款"
    if r.kind in ("提现", "充值", "余额充值", "零钱充值", "零钱提现") or re.search(
        "余额提现|零钱提现|提现到银行卡|充值到零钱|充值到余额|支付宝余额充值", r.product
    ):
        return "本人资金搬移"
    if r.kind == "投资理财" and not (
        r.direction == "收入" and re.search("利息|分红|收益", r.product + r.note)
    ):
        return "理财本金"
    if e.direction in ("不计收支", "不计收入", "不计支出"):
        return "平台不计收支"
    if r.status in (
        "交易失败",
        "支付失败",
        "失败",
        "未支付",
        "已取消",
        "交易取消",
        "已撤销",
        "等待付款",
        "未付款",
    ):
        return "未支付或失败"
    if e.direction not in ("支出", "收入"):
        e.hold("方向不明")
    if r.status in ("交易关闭", "已关闭"):
        if not (r.method or e.mirrors or e.amount):
            return "交易关闭，无付款证据"
        if e.amount != r.cents:
            e.hold("交易关闭但有付款证据，退款尚未核实")
    elif (
        cumulative(r) is None
        and r.status
        not in (
            "交易成功",
            "支付成功",
            "已支付",
            "付款成功",
            "对方已收钱",
            "已转账",
            "已到账",
            "已存入零钱",
            "已收钱",
            "已收款",
            "收款成功",
            "转账成功",
            "已领取",
            "已发放",
            "已存入余额",
            "已存入零钱通",
        )
        and not (r.status == "等待确认收货" and e.direction == "支出" and r.method)
    ):
        e.hold("交易状态需要核实")
    return ""


def _record(e, result, key, action, reason, net=None, rule=""):
    emitted = False
    for r in e.versions:
        primary = r is e.row and not emitted
        emitted |= primary
        d = detail(
            r,
            key,
            reason if primary else "同单其他版本",
            action if primary else "重复版本",
            net if primary else None,
            e.amount if primary and e.role != "退款" else None,
        )
        d.update(
            角色=e.role,
            有效方向=e.direction,
            有效时间=e.date,
            证据指纹=e.fp,
            版本编号=_version(r),
            规则编号=rule if primary else "",
            所属成员=e.member,
            对象编号=e.key,
        )
        result.details.append(d)
    for x in e.refunds:
        _record(x, result, key, "退款证据", "关联原单，退款不另入账")
    for x in e.mirrors:
        _record(x, result, key, "重复版本" if x.skip else "代付镜像", x.skip or "家庭代付，只计消费侧")


def calculate(rows: list[Row], config: dict, previous: dict) -> Result:
    result = Result()
    other = [r for r in rows if r.platform in ("历史", "手工")]
    platform = []
    for r in rows:
        if r.platform not in ("微信", "支付宝"):
            continue
        fields = {
            name: getattr(r, name).strip()
            for name in ("order", "merchant", "counter", "party", "method", "product")
        }
        platform.append(replace(r, **{name: "" if s == "/" else s for name, s in fields.items()}))
    events = _versions(platform, config, result)
    _decisions(events, config)
    _missing_ids(events)
    reconcile_refunds(events)
    _cards(events, previous)
    _transfers(events, config)
    for e in events.values():
        if e.parent:
            continue
        if e.role == "退款" and not e.problem and not e.skip:
            continue
        k = e.ledger_key or e.key
        r = e.row
        if not e.problem and not e.skip:
            e.skip = _effective(e)
        if e.problem:
            result.held.add(e.key)
            result.held.update(x.key for x in e.mirrors)
            result.issues.append(e.problem)
            _record(e, result, k, "待核对", e.problem["原因"])
        elif e.skip:
            _record(e, result, k, "排除", e.skip)
        elif e.amount == r.cents:
            _record(e, result, k, "全额对冲主行", "全额退款")
        else:
            category, rule, warning = classify(
                r, e.direction, config.get("分类规则", []), e.custom, e.external
            )
            if warning:
                result.issues.append(issue(r, e.key, warning, "单笔改分类", e.fp))
            if rule == "分类待完善":
                e.notes.append(rule)
            net = r.cents - e.amount
            result.entries[k] = [describe(r), e.date, e.direction, category, net, e.member]
            _record(e, result, k, "入账主行", "，".join(e.notes or ["有效交易"]), net, rule)
    merge(result, other, config, previous)
    return result
