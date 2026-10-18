"""年年自主生活选择的校验与 AI 记忆组织。"""
from __future__ import annotations

import datetime
import hashlib
import random
import re
from typing import Any


LIFE_CATALOG: dict[str, dict[str, Any]] = {
    "grilled_saury": {"name": "一小袋鱼干", "category": "食物", "cost": 120},
    "dried_bonito_box": {"name": "鲣鱼干礼盒", "category": "食物", "cost": 180},
    "strawberry_cake": {"name": "草莓奶油小蛋糕", "category": "食物", "cost": 220},
    "warm_goat_milk": {"name": "一瓶温热羊奶", "category": "食物", "cost": 80},
    "star_hairpin": {"name": "星星发卡", "category": "衣物", "cost": 360, "durable": True},
    "moon_scarf": {"name": "月纹小围巾", "category": "衣物", "cost": 520, "durable": True},
    "paw_pajamas": {"name": "猫爪连帽睡衣", "category": "衣物", "cost": 880, "durable": True},
    "navy_cape": {"name": "深蓝色短斗篷", "category": "衣物", "cost": 1200, "durable": True},
    "adopt_tuanzi": {
        "name": "收养流浪猫“团子”", "category": "宠物", "cost": 1500, "durable": True,
        "metadata": {"pet_name": "团子", "species": "流浪猫"},
    },
    "adopt_turtle": {
        "name": "收养小乌龟“慢慢”", "category": "宠物", "cost": 900, "durable": True,
        "metadata": {"pet_name": "慢慢", "species": "小乌龟"},
    },
    "pet_food": {"name": "给宠物补充口粮", "category": "宠物日常", "cost": 160, "requires_pet": True},
    "pet_toy": {"name": "给宠物买新玩具", "category": "宠物日常", "cost": 240, "requires_pet": True},
    "pet_checkup": {"name": "带宠物做健康检查", "category": "宠物日常", "cost": 420, "requires_pet": True},
}

# 运行目录由数据库维护，此处定义模型提出新物品时的经济边界。
# 物品价格由服务端决定。

DISCOVERY_RULES: dict[str, dict[str, Any]] = {
    "食物": {"min": 60, "max": 320, "durable": False},
    "衣物": {"min": 300, "max": 1600, "durable": True},
    "宠物": {"min": 800, "max": 2000, "durable": True},
    "宠物日常": {"min": 100, "max": 520, "durable": False, "requires_pet": True},
}


def price_discovered_item(category: str, item_name: str) -> int:
    """对模型提出的相同物品生成一致的服务端价格。"""
    rule = DISCOVERY_RULES.get(str(category))
    if not rule:
        raise ValueError("unsupported autonomous-life category")
    low, high = int(rule["min"]), int(rule["max"])
    steps = ((high - low) // 10) + 1
    digest = hashlib.sha256(f"{category}:{item_name}".encode("utf-8")).digest()
    return low + (int.from_bytes(digest[:4], "big") % steps) * 10


def discovered_item_key(category: str, item_name: str) -> str:
    digest = hashlib.sha256(f"{category}:{item_name}".encode("utf-8")).hexdigest()[:16]
    return f"ai_{digest}"


def parse_open_life_decision(
    reply: str, choices: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """校验 BUY、SAVE、DISCOVER，价格由服务端决定。"""
    text = str(reply or "").strip().replace("\n", " ")
    parts = [part.strip() for part in text.split("|", 3)]
    action = parts[0].upper() if parts else ""
    if action == "SAVE":
        return {"action": "save", "reason": (parts[1] if len(parts) > 1 else "今天想存钱。")[:100]}
    if action == "BUY" and len(parts) >= 2 and parts[1] in choices:
        return {
            "action": "buy", "item_key": parts[1],
            "reason": (parts[2] if len(parts) > 2 else "现在很想要它。")[:100],
        }
    if action != "DISCOVER" or len(parts) < 4:
        return None
    category, item_name, reason = parts[1], parts[2], parts[3]
    if category not in DISCOVERY_RULES:
        return None
    if not (2 <= len(item_name) <= 30) or not re.fullmatch(
        r"[\w\u4e00-\u9fff‘’“”·（）()《》、\- ]+", item_name
    ):
        return None
    rule = DISCOVERY_RULES[category]
    return {
        "action": "discover", "item_key": discovered_item_key(category, item_name),
        "item_name": item_name, "category": category,
        "cost": price_discovered_item(category, item_name),
        "durable": bool(rule.get("durable")),
        "requires_pet": bool(rule.get("requires_pet")),
        "reason": reason[:100],
    }


def eligible_life_choices(
    balance: int, summary: dict[str, Any], catalog: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """筛选当前买得起且适合购买的商品。"""
    balance = int(balance)
    if balance < 180:
        return {}
    possessions = list(summary.get("possessions") or [])
    owned_keys = {str(item.get("item_key")) for item in possessions}
    # 宠物栏位只由当前仍在身边的宠物占用。历史收养记录会保留在
    # possessions 中，但离世或离开的宠物不能永久堵住后续收养。
    living_pet_count = len(summary.get("living_pets") or [])
    reserve = max(300, int(balance * 0.30))
    spendable = max(0, min(2000, balance - reserve))
    choices: dict[str, dict[str, Any]] = {}
    catalog_entries = catalog if catalog is not None else [
        {"item_key": key, **value} for key, value in LIFE_CATALOG.items()
    ]
    for raw in catalog_entries:
        item = dict(raw)
        key = str(item.pop("item_key"))
        if not item.get("active", True):
            continue
        if int(item["cost"]) > spendable:
            continue
        if item.get("durable") and key in owned_keys:
            continue
        if item.get("requires_pet") and living_pet_count == 0:
            continue
        if item.get("category") == "宠物" and living_pet_count >= 2:
            continue
        choices[key] = item
    return choices


def parse_life_decision(reply: str, choices: dict[str, dict[str, Any]]) -> tuple[str | None, str]:
    """解析模型限定的 BUY/SAVE 回复，不接受模型提供的价格。"""
    text = str(reply or "").strip().replace("\n", " ")
    parts = [part.strip() for part in text.split("|", 2)]
    if parts and parts[0].upper() == "SAVE":
        reason = parts[1] if len(parts) > 1 else "今天更想把钱存起来。"
        return None, reason[:100]
    if len(parts) >= 2 and parts[0].upper() == "BUY" and parts[1] in choices:
        reason = parts[2] if len(parts) > 2 else "今天就是很想要它。"
        return parts[1], reason[:100]
    return None, "这次没有作出可靠的购买决定，还是先存起来吧。"


def fallback_life_decision(
    choices: dict[str, dict[str, Any]], mood: str, summary: dict[str, Any] | None = None,
) -> tuple[str | None, str]:
    """AI 请求失败时，按性格配置选择备用行动。"""
    if not choices or random.random() < 0.25:
        return None, "今天没有特别想买的东西，先把小鱼干好好存着。"
    preferred = {
        "困倦": ["食物", "衣物"], "伤感": ["宠物", "食物"],
        "不安": ["宠物", "衣物"], "嫉妒": ["衣物"],
        "开心": ["食物", "宠物日常", "衣物"], "期待": ["宠物", "衣物"],
    }.get(str(mood), ["食物", "衣物", "宠物日常", "宠物"])
    pet_needs_care = any(
        int(pet.get("health", 100)) < 55 or int(pet.get("happiness", 100)) < 55
        for pet in (summary or {}).get("living_pets", [])
    )
    if pet_needs_care:
        preferred = ["宠物日常"]
    weighted = [
        key for key, item in choices.items()
        for _ in range((6 if pet_needs_care else 3) if item["category"] in preferred else 1)
    ]
    key = random.choice(weighted)
    return key, f"今天心情是「{mood}」，忽然很想给自己的生活添一点小小的快乐。"


def format_life_memory_context(balance: int, summary: dict[str, Any]) -> str:
    """为聊天提示词整理事实背景，不直接发送给玩家。"""
    possessions = list(summary.get("possessions") or [])
    recent = list(summary.get("recent_events") or [])[:6]
    clothes = [item["item_name"] for item in possessions if item.get("category") == "衣物"]
    living_pets = list(summary.get("living_pets") or [])
    departed_pets = list(summary.get("departed_pets") or [])
    pets = [pet["pet_name"] for pet in living_pets] or [
        item.get("metadata", {}).get("pet_name") or item["item_name"]
        for item in possessions if item.get("category") == "宠物"
    ]
    lines = [
        "- **生活事实的固定主语**: 以下“你”与全部生活记录的主语是年年本人，"
        "不是当前玩家，也不是群里任何其他 UID。玩家问“你养了几只宠物”时，"
        "是在问年年养的宠物。",
        f"- **你真实的小金库余额**: {int(balance)} 条小鱼干。",
    ]
    lines.append("- **你真正拥有的衣物**: " + ("、".join(clothes) if clothes else "目前没有新增衣物"))
    lines.append("- **你真正养着的宠物**: " + ("、".join(pets) if pets else "目前没有养宠物"))
    for pet in living_pets:
        species = str(pet.get("species") or "宠物")
        lines.append(
            f"  - {pet['pet_name']}（{species}）：健康 {pet['health']}/100，"
            f"心情 {pet['happiness']}/100。"
        )
    if departed_pets:
        lines.append(
            "- **你不会忘记、但已经离世的宠物**: "
            + "、".join(pet["pet_name"] for pet in departed_pets)
        )
    if recent:
        lines.append("- **你最近真实发生的生活消费**:")
        for event in recent:
            date = str(event.get("created_at", ""))[:10] or "不久前"
            if event.get("category") == "宠物离世":
                lines.append(f"  - {date}：{event['decision_reason']}这是一段真实且悲伤的记忆。")
            elif event.get("category") == "宠物救助":
                lines.append(f"  - {date}：{event['decision_reason']}这是一次真实的救助和收养。")
            else:
                lines.append(
                    f"  - {date}：花 {event['cost']} 条买了/支付了「{event['item_name']}」；"
                    f"当时的理由是：{event['decision_reason']}"
                )
    else:
        lines.append("- **生活消费记录**: 还没有用小金库给自己买过东西。")
    today = datetime.date.today().isoformat()
    saved = [
        decision for decision in summary.get("recent_decisions", [])
        if decision.get("decision_date") == today and decision.get("decision_type") == "save"
    ]
    if saved:
        period_names = {"morning": "早晨", "noon": "中午", "bedtime": "睡前"}
        lines.append("- **你今天主动选择存钱的时刻**: " + "；".join(
            f"{period_names.get(item['period'], item['period'])}：{item['reason']}" for item in saved
        ))
    lines.append(
        "- **事实约束**: 只能把以上数据库记录说成年年自己的真实经历；"
        "不得捏造没有购买过的衣物、食物或宠物，也不得把它们说成当前玩家拥有。"
    )
    return "\n".join(lines)


def life_decision_prompt(
    balance: int, mood: str, summary: dict[str, Any], choices: dict[str, dict[str, Any]],
    period: str = "any",
) -> str:
    possessions = "、".join(item["item_name"] for item in summary.get("possessions", [])) or "暂无"
    pet_state = "；".join(
        f"{pet['pet_name']}健康{pet['health']}/100、心情{pet['happiness']}/100"
        for pet in summary.get("living_pets", [])
    ) or "目前没有宠物"
    menu = "\n".join(
        f"- {key}: {item['name']}，分类={item['category']}，价格={item['cost']}"
        for key, item in choices.items()
    )
    today = datetime.date.today().isoformat()
    period_names = {"morning": "刚起床的早晨", "noon": "中午", "bedtime": "睡觉前"}
    return f"""你是年年，正在{period_names.get(period, '今天')}独自决定要不要用自己的小金库改善生活。这不是玩家命令，你有权购买，也有权存钱。
日期：{today}；当前心情：{mood}；余额：{int(balance)}；已经拥有：{possessions}；宠物状态：{pet_state}。
代码已经替你过滤了重复物品和超预算选项，你只能从下列清单选择：
{menu}

你也可以想到清单里没有、但适合真实日常生活的新东西。新东西只允许属于食物、衣物、宠物、宠物日常，价格由系统决定，不能由你填写。
只输出一种格式，不要解释价格，不要输出其他文字：
BUY|选项key|第一人称的简短真实理由
或
SAVE|第一人称的简短存钱理由
或
DISCOVER|分类|具体物品名称|第一人称的简短真实理由"""
