"""平台用途分类和简述。分类冲突仅提示，不改变金额。"""

import re

from .model import CATEGORIES, CURRENT_BOOK

_RULES = {
    "支出": {
        "子女": "儿童|母婴|亲子|托育|幼儿园|子女|宝宝|童装",
        "医疗": "医疗|挂号|医院|药房|药品|体检|就医|诊所|药店",
        "财税": "税费|个税|手续费|金融服务费|银行服务费|缴税",
        "旅游": "旅游|酒店|旅行团|景点门票|民宿|机票",
        "学习办公": "书籍|图书|书店|文具|办公|课程|培训",
        "交通": "交通|打车|公交|停车|地铁|通勤|汽车充电|加油|养车|高速费|充电桩|出租车",
        "家用": "家用|水电|电费|水费|燃气|物业|通信费|话费|宽带|洗衣液|清洁用品|生鲜|家居|家装|买菜|菜场|水果",
        "餐饮": "餐饮|美食|外卖|奶茶|堂食|聚餐|早餐|午餐|晚餐|饭店|咖啡|烧烤|面馆|火锅|小吃",
        "娱乐": "娱乐|电影|游戏|文化休闲|影音会员|视频会员",
        "购物": "购物|服饰|美妆|日用百货|数码|电器|美容美发|化妆品",
        "人情": "礼金|红包|赠礼|份子钱",
    },
    "收入": {
        "工作收入": "工资|奖金|劳务报酬|薪资",
        "其他收入": "红包|礼金|奖励|返现|补贴",
        "理财收入": "利息|分红|投资收益|理财收益|余额宝收益",
    },
}
_FIELDS = {
    "商品": "product",
    "说明": "product",
    "商品说明": "product",
    "对方": "party",
    "商户": "party",
    "交易对方": "party",
    "备注": "note",
    "类型": "kind",
    "交易类型": "kind",
    "交易分类": "kind",
    "支付方式": "method",
}


def classify(row, direction, rules, custom, external=False):
    if custom:
        if (
            len(custom) == 1
            and custom[0].get("方向", direction) == direction
            and custom[0].get("分类") in CATEGORIES[direction]
        ):
            return custom[0]["分类"], "单笔改分类", ""
        return "其他", "", "单笔分类决定重复或分类无效"
    book = CURRENT_BOOK.get()
    if book is not None:
        from .rules import evaluate

        hit = evaluate(
            book,
            {
                "平台": row.platform,
                "对方": row.party,
                "说明": row.product,
                "备注": row.note,
                "类型": row.kind,
                "支付方式": row.method,
                "角色": "家外代付" if external else "",
            },
            direction,
        )
        return (
            book["registry"]["categories"][hit["id"]]["name"],
            "、".join(hit["rules"]) or "分类待完善",
            "",
        )
    matches = []
    warnings = []
    for i, rule in enumerate(rules):
        if not rule.get("启用", True) or rule.get("平台") not in (None, "", "全部", row.platform):
            continue
        if str(rule.get("方向")) in CATEGORIES and rule["方向"] != direction:
            continue
        field = _FIELDS.get(str(rule.get("字段", "")))
        mode = rule.get("方式")
        value = rule.get("值")
        priority = rule.get("优先级", 100)
        if (
            not field
            or mode not in ("精确", "包含")
            or not isinstance(value, str)
            or not value
            or not isinstance(priority, int)
            or rule.get("方向") != direction
            or rule.get("分类") not in CATEGORIES[direction]
        ):
            warnings.append(f"分类规则[{i}] 无效")
            continue
        text = getattr(row, field)
        if value == text or mode == "包含" and value in text:
            matches.append((priority, rule["分类"], str(rule.get("编号", i))))
    if matches:
        best = min(matches)[0]
        hits = [(c, k) for p, c, k in matches if p == best]
        ids = "、".join(k for _, k in hits)
        if len({c for c, _ in hits}) > 1:
            warnings.append(f"同优先级分类冲突 {ids}")
            return "其他", ids, "，".join(warnings)
        return hits[0][0], ids, "，".join(warnings)
    warning = "，".join(warnings)
    if external and direction == "支出":
        return "人情", "家庭代付", warning
    for text in (row.note + " " + row.product, row.party, row.kind):
        for name, pattern in _RULES[direction].items():
            if re.search(pattern, text):
                return name, "内置-" + name, warning
    return "其他", "分类待完善", warning


def describe(row):
    def clean(s):
        s = re.sub(
            r"(?:转账说明|转账备注)[：:]?|(?:订单号[：:]?)?\d{12,}|(?:系统优惠|优惠提示|已优惠).*", "", s
        )
        s = " ".join(s.split()).strip(" ·-/")
        return "" if s in ("无", "商品", "付款", "支付", "微信支付", "商户消费", "转账备注") else s

    party = clean(row.party)
    product = clean(row.product)
    note = clean(row.note)
    if not product or product in ("转账", "群收款", "微信转账"):
        product = note or product
    if not product and row.kind in ("转账", "群收款"):
        product = row.kind
    if product and party in product:
        return product[:60]
    if product in party:
        return (party or row.kind or "交易")[:60]
    return (party + "·" + product)[:60]
