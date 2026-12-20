"""按稳定事件关联历史和手工流水，不按日期截断记录。"""

import re
from collections import Counter, defaultdict

from .model import Row, detail, fingerprint, issue


def _text(s):
    return re.sub(r"[\W_]+", "", s or "").lower()


def _descriptor(row, desc):
    left = _text(desc)
    for part in [row.party, row.product]:
        right = _text(part)
        if (
            len(right) >= 2
            and right
            not in (
                "交易",
                "付款",
                "商户",
                "商品",
                "购物",
                "转账",
                "扫码付款",
                "微信支付",
                "微信红包",
                "转账备注",
            )
            and (right in left or len(left) >= 3 and left in right)
        ):
            return True
    return False


def _value(r):
    return [r.product, r.time, r.direction, r.kind, r.cents, r.member]


def _components(graph):
    """冻结全部候选后再修改入账状态，避免一条边消失后漏掉组内其他行。"""
    visited = set()
    for first in graph:
        if first in visited:
            continue
        component = set()
        todo = [first]
        while todo:
            k = todo.pop()
            if k in component:
                continue
            component.add(k)
            todo.extend(graph[k] - component)
        visited.update(component)
        yield component


def merge(result, other_rows, config, previous):
    """Merge in-place. Aliases are revalidated against the current evidence every run."""
    entries = result.entries
    old = previous.get("entries", {})
    oldlinks = previous.get("links", {})
    deleted = set(previous.get("deleted", []))
    history = {}
    manual = {}
    data = {}
    originals = {}
    evidence = defaultdict(list)
    excluded = set()
    for d in result.details:
        k = d["事件编号"]
        evidence[k].append(d)
        if d.get("入账净额") is not None or d["处理结果"] == "全额对冲主行":
            originals[k] = d
        elif d["处理结果"] == "排除" and k in oldlinks and d["原因"].startswith("人工排除"):
            originals[k] = d
            excluded.add(k)
    for key, d in originals.items():
        data[key] = Row(
            d["平台"],
            d["文件摘要"],
            d["行号"],
            d.get("有效时间") or d["原始时间"],
            d["类型"],
            d["对方"],
            d["说明"],
            d.get("有效方向") or d["原方向"],
            d["原金额"],
            "",
            d["状态"],
            d["订单标识"],
            "",
            member=d.get("所属成员", ""),
        )
    for r in other_rows:
        k = r.order
        if k in entries:
            raise ValueError(f"流水编号重复：{k}")
        data[k] = r
        entries[k] = _value(r)
        (history if r.platform == "历史" else manual)[k] = r
        d = detail(r, k, "已有历史" if r.platform == "历史" else "手工录入", "入账主行", r.cents)
        result.details.append(d)
        originals[k] = d
        evidence[k].append(d)
    choices = defaultdict(list)
    for c in config.get("核对决定", []):
        if c.get("启用", True) and c.get("动作") in (
            "关联已有流水",
            "关联整组订单",
            "确认是另一笔",
            "补全历史成员",
            "指定合并主记录",
            "解除关联",
            "单笔改分类",
            "排除",
        ):
            choices[str(c.get("对象编号"))].append(c)
    members = {m["编号"]: m["姓名"] for m in config.get("成员", [])}

    def suspend(k, reason, candidates=(), target="", action="关联已有流水"):
        if k in result.held or k not in data:
            return
        r = data[k]
        result.held.add(k)
        preview = "、".join(
            f"{s} {data[s].time[:16]} {data[s].product[:28]} {data[s].cents / 100:.2f}"
            for s in candidates
            if s in data
        )
        result.issues.append(issue(r, k, reason, action, target=target, candidates=preview))
        if k in old or k in history and k in entries:
            entries[k] = list(old.get(k, entries.get(k)))
            originals[k].update(原因="暂保留上次值，" + reason, 入账净额=entries[k][4])
        else:
            entries.pop(k, None)
            originals[k].update(处理结果="待核对", 原因=reason, 入账净额=None)

    def combine(main, others, values, why):
        if values and values[4]:
            entries[main] = values
            originals[main].update(原因=why, 入账净额=values[4], 处理结果="入账主行")
        else:
            entries.pop(main, None)
            if any(i in excluded for i in others):
                originals[main].update(原因="已关联平台原单经人工排除", 处理结果="排除", 入账净额=None)
            else:
                originals[main].update(原因=why, 处理结果="全额对冲主行", 入账净额=None)
        for k in others:
            entries.pop(k, None)
            result.links[k] = main
            for d in evidence[k]:
                d.update(事件编号=main, 主记录=main)
                if d is originals[k] and k not in excluded:
                    d.update(原因=why, 处理结果="历史或手工关联证据", 入账净额=None)
            evidence[main].extend(evidence[k])

    # 一组关联只能由一个决定建立，多单合并须在同一条「关联整组订单」里列出。
    claims = Counter()
    graph = defaultdict(set)
    for k, items in choices.items():
        for c in items:
            action = c["动作"]
            if action in ("单笔改分类", "排除"):
                continue
            claims[k] += 1
            graph.setdefault(k, set())
            if action in ("确认是另一笔", "解除关联"):
                continue
            target = c.get("目标编号", "")
            for t in target if isinstance(target, list) else [target]:
                if not isinstance(t, str) or not t:
                    continue
                claims[t] += 1
                graph[k].add(t)
                graph[t].add(k)
    for group in _components(graph):
        if any(claims[k] > 1 for k in group):
            for k in sorted(group):
                suspend(k, "关联决定重复占用同一记录，请核实整组", sorted(group - {k}))

    # 人工关联优先。每一个决定以当前来源的业务指纹为依据。
    independent = set()
    for k in sorted(choices):
        if k not in data or k in result.held:
            continue
        actions = [
            c
            for c in choices[k]
            if c.get("动作") not in ("单笔改分类", "排除") or k in manual or k in history
        ]
        if not actions:
            continue
        row = data[k]
        for c in actions:
            what = c["动作"]
            if (
                c.get("证据指纹") not in (fingerprint(row, k), originals[k]["证据指纹"])
                or k in result.links
            ):
                suspend(k, "决定已失效，请核实变动")
                break

            if what in ("确认是另一笔", "解除关联"):
                independent.add(k)
                continue
            if what == "排除":
                entries.pop(k, None)
                originals[k].update(处理结果="排除", 原因=c.get("说明") or "人工排除", 入账净额=None)
                continue
            if what == "单笔改分类":
                from .model import CATEGORIES

                if k in entries and c.get("分类") in CATEGORIES[row.direction]:
                    entries[k][3] = c["分类"]
                continue
            target = c.get("目标编号", "")
            targets = target if isinstance(target, list) else [target]
            if (
                not targets
                or any(not isinstance(t, str) for t in targets)
                or len(set(targets)) != len(targets)
                or any(
                    t == k
                    or t not in data
                    or t in result.held
                    or t in result.links
                    or data[t].direction != row.direction
                    for t in targets
                )
            ):
                suspend(k, "关联目标不存在、冲突或已使用")
                break
            involved = [k, *targets]
            platform = [i for i in involved if i not in manual and i not in history]
            hist = [i for i in involved if i in history]
            hands = [i for i in involved if i in manual]
            main = c.get("主记录") or (target if what == "指定合并主记录" else "")
            if not main:
                existed = [i for i in involved if i in old]
                if len(existed) > 1:
                    suspend(k, "请指定保留的主记录", targets, targets[0], "指定合并主记录")
                    break
                main = (existed or hist or hands or involved)[0]
            if main not in involved or main not in entries and main not in platform:
                suspend(k, "主记录无效")
                break
            if what == "关联整组订单":
                if (
                    k not in history
                    or len(platform) != len(targets)
                    or (
                        sum(data[t].cents for t in targets) != row.cents
                        and sum(entries.get(t, [0] * 5)[4] for t in targets) != row.cents
                        and not all(oldlinks.get(t) == k for t in targets)
                    )
                ):
                    suspend(k, "组合金额与原历史不符")
                    break
            elif len(targets) != 1:
                suspend(k, "请指定一笔关联目标")
                break
            vals = list(entries.get(main, _value(data[main])))
            if main in platform and main not in entries:
                vals[4] = 0
            selected = c.get("主记录") or what == "指定合并主记录"
            if hist and not selected:
                vals = list(entries.get(hist[0], _value(data[hist[0]])))
            elif hands and not selected:
                vals = list(entries.get(hands[0], _value(data[hands[0]])))
                if platform and not c.get("保留手工日期"):
                    vals[1] = data[platform[0]].time
            if platform and (hist or hands):
                vals[4] = sum(entries.get(t, [0] * 5)[4] for t in platform)
                if vals[5] == "未标明" and len({data[t].member for t in platform}) == 1:
                    vals[5] = data[platform[0]].member
            if (
                what == "补全历史成员"
                and c.get("成员编号") in members
                and vals[5] != members[c["成员编号"]]
            ):
                suspend(k, "成员与关联凭据不符")
                break
            combine(main, [s for s in involved if s != main], vals, "已按人工决定关联")
            # 手工账关联到历史行只补充证据，历史主记录仍须匹配平台原单并跟进退款。
            if not (main in history and hands and not platform):
                independent.add(main)
    # 上次合并过的证据属于同一笔。主行或别名待核实时不得重新追加另一侧。
    previous_groups = defaultdict(set)
    for alias, main in oldlinks.items():
        if alias in independent or main in independent:
            continue
        previous_groups[main].add(alias)
        previous_groups[alias].add(main)
    for group in _components(previous_groups):
        if group & result.held:
            for k in sorted(group):
                suspend(k, "上次关联的证据发生变更，整组待核对", sorted(group - {k}))
    for k in list(result.held):
        main = oldlinks.get(k)
        if main in entries and main in old:
            entries[main] = old[main]
            originals[main].update(入账净额=old[main][4])
            result.held.add(main)
    active = lambda k: k in entries and k not in result.held and k not in independent
    # 历史和平台先匹配，使用分钟 + 方向 + 姓名 + 金额 + 商户，检查双向唯一。
    hist_index = defaultdict(list)
    bounds = defaultdict(list)
    for k, r in history.items():
        if active(k):
            hist_index[(r.direction, r.time[:10])].append(k)
            bounds[r.direction].append(r.time[:10])
    spans = {key: (min(days), max(days)) for key, days in bounds.items()}
    strong = defaultdict(list)
    reverse = defaultdict(list)
    possible = defaultdict(list)
    for k, d in originals.items():
        if k in history or k in manual or k in independent or k in result.links or k in result.held:
            continue
        r = data[k]
        if not active(k) and oldlinks.get(k) not in history:
            continue
        v = entries.get(k, _value(r))
        for h in hist_index.get((v[2], v[1][:10]), []):
            if k in excluded and oldlinks.get(k) != h:
                continue
            hr = history[h]
            if hr.member not in (v[5], "未标明"):
                continue
            minute = hr.time[:16] == r.time[:16]
            text_match = minute and _descriptor(r, hr.product)
            if hr.cents in (v[4], r.cents) or text_match:
                possible[k].append(h)
            if (
                hr.member == v[5]
                and text_match
                and (hr.cents == v[4] or oldlinks.get(k) == h)
                and (hr.time.endswith(":00") or r.time.endswith(":00") or hr.time == r.time)
            ):
                strong[k].append(h)
                reverse[h].append(k)
    for k in sorted(possible):
        matches = strong[k]
        if len(matches) == 1 and len(reverse[matches[0]]) == 1:
            h = matches[0]
            v = entries[h].copy()
            v[4] = entries.get(k, [0] * 5)[4]
            combine(h, [k], v, "历史账与平台原单唯一匹配")
    for k in list(entries):
        if not active(k) or k in history or k in manual:
            continue
        v = entries[k]
        if v[2] in spans and spans[v[2]][0] <= v[1][:10] <= spans[v[2]][1]:
            cand = possible[k]
            suspend(
                k,
                "历史区间内请核实是否漏记",
                cand,
                cand[0] if len(cand) == 1 else "",
                "关联已有流水" if cand else "确认是另一笔",
            )

    # 手工行与历史、平台及其他手工行复核。只保留已确认的一侧。
    by_day = defaultdict(list)
    for k, v in entries.items():
        if active(k) and k not in deleted:
            by_day[(v[1][:10], v[2])].append(k)
    candidates = defaultdict(set)
    for k in manual:
        if not active(k) or k in deleted:
            continue
        v = entries[k]
        for t in by_day[(v[1][:10], v[2])]:
            if t == k or not active(t):
                continue
            other = entries[t]
            if other[5] not in (v[5], "未标明"):
                continue
            if v[4] != other[4] and not (
                t in data and _descriptor(data[t], v[0]) and other[1][:16] == v[1][:16]
            ):
                continue
            candidates[k].add(t)
            candidates[t].add(k)
    for group in _components(candidates):
        for k in sorted(group, key=lambda x: (x not in manual, x)):
            if k in history or k in old and not any(t in old or t in history for t in candidates[k]):
                continue
            options = sorted(candidates[k])
            suspend(k, "手工账疑似重复，请确认关联或独立", options, options[0] if len(options) == 1 else "")
    # Keep the last confirmed amount while its replacement awaits review.
    for k in sorted(result.held):
        main = oldlinks.get(k, k)
        if main not in old or main in result.links:
            continue
        row = originals.get(main) or next((d for d in evidence[main] if d["处理结果"] == "待核对"), None)
        if row:
            result.held.add(main)
            entries[main] = list(old[main])
            row.update(处理结果="入账主行", 原因="暂保留上次确认金额，变更待核对", 入账净额=old[main][4])
            if k != main:
                result.links[k] = main
