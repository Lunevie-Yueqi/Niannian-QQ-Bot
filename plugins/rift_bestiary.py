"""裂隙讨伐录，只展示 rift_bestiary_victories 中有胜场记录的怪物。"""

from __future__ import annotations

from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Message

from common.data_manager import get_or_create_user
from .rift_bestiary_data import (
    RIFT_BESTIARY_ENTRIES,
    RIFT_BESTIARY_REWARDS,
    bestiary_story_stage,
)
from .rift_data import MONSTERS


BESTIARY_PAGE_SIZE = 25
BESTIARY_NODE_SIZE = 8


def _safe_victory_count(value: object) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def visible_bestiary_records(user: dict) -> list[tuple[str, int]]:
    """保持怪物配置顺序，隐藏尚未发现的条目。"""
    victories = dict(user.get("rift_bestiary_victories", {}) or {})
    return [
        (monster_id, count)
        for monster_id in MONSTERS
        if (count := _safe_victory_count(victories.get(monster_id, 0))) > 0
        and monster_id in RIFT_BESTIARY_ENTRIES
    ]


def _directory_pages(records: list[tuple[str, int]]) -> list[list[tuple[str, int]]]:
    return [
        records[index:index + BESTIARY_PAGE_SIZE]
        for index in range(0, len(records), BESTIARY_PAGE_SIZE)
    ]


def _node(bot: Bot, content: str) -> dict:
    return {
        "type": "node",
        "data": {"name": "年年的裂隙讨伐录", "uin": bot.self_id, "content": content},
    }


def _find_visible_monster(
    query: str, records: list[tuple[str, int]],
) -> tuple[str, int] | list[tuple[str, int]] | None:
    query = str(query).strip().lower()
    if not query:
        return None
    exact = [
        record for record in records
        if query == record[0].lower()
        or query == str(MONSTERS[record[0]]["name"]).lower()
    ]
    if exact:
        return exact[0]
    partial = [
        record for record in records
        if query in record[0].lower()
        or query in str(MONSTERS[record[0]]["name"]).lower()
    ]
    if len(partial) == 1:
        return partial[0]
    return partial or None


def _detail_text(monster_id: str, count: int) -> str:
    monster = MONSTERS[monster_id]
    entry = RIFT_BESTIARY_ENTRIES[monster_id]
    reward = RIFT_BESTIARY_REWARDS[monster_id]
    sections = [
        f"📕【{monster['name']}】\n讨伐：{count} 次｜辛德的首次拓印酬劳：🐟 {reward}",
        f"🔎【留下的习性】\n{entry['habit']}",
    ]
    stage = bestiary_story_stage(count)
    if stage >= 2:
        sections.append(f"📖【拓片背后的故事】\n{entry['story']}")
    else:
        sections.append("📖【拓片背后的故事】\n纸页上还有一段墨没有显出来。")
    if stage >= 3:
        sections.append(f"🐾【年年写在页角的话】\n{entry['nian_note']}")
    else:
        sections.append("🐾【页角】\n年年压着纸角，不肯让你现在翻开。")
    return "\n\n".join(sections)


rift_bestiary_matcher = on_command(
    "裂隙图鉴",
    aliases={"怪物图鉴", "裂隙讨伐录"},
    priority=5,
    block=True,
)


@rift_bestiary_matcher.handle()
async def _(
    bot: Bot,
    event: GroupMessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    user = get_or_create_user(str(event.user_id))
    records = visible_bestiary_records(user)
    query = args.extract_plain_text().strip()

    if query:
        found = _find_visible_monster(query, records)
        if isinstance(found, tuple):
            await matcher.finish(_detail_text(*found))
        if isinstance(found, list):
            names = "、".join(str(MONSTERS[monster_id]["name"]) for monster_id, _ in found)
            await matcher.finish(
                "年年用爪尖按住了好几张一起翘起来的纸页：\n"
                f"“你找的是 {names} 里的哪一只？把名字写完整一点。”"
            )
        await matcher.finish(
            "年年把讨伐录从头翻到尾，又警惕地合了起来：\n"
            "“这名字没有留在我们打赢过的纸页上。没见过的东西，本小姐才不会先写给你看。”"
        )

    if not records:
        await matcher.finish(
            "年年抱着一本崭新的厚册子，尾巴把封面上的灰扫得干干净净。\n\n"
            "“现在还没有能贴进去的拓片。等我们亲手打赢第一只，再一起写。”"
        )

    pages = _directory_pages(records)
    total_pages = len(pages)
    for page_number, page in enumerate(pages, start=1):
        header = (
            "📕【裂隙讨伐录】\n"
            f"已经留下 {len(records)} 种怪物的拓片。\n"
            f"第 {page_number}/{total_pages} 册"
        )
        lines = [
            f"• {MONSTERS[monster_id]['name']}｜讨伐 {count} 次｜故事 {bestiary_story_stage(count)}/3"
            for monster_id, count in page
        ]
        nodes = [_node(bot, header)]
        nodes.extend(
            _node(bot, "\n".join(lines[index:index + BESTIARY_NODE_SIZE]))
            for index in range(0, len(lines), BESTIARY_NODE_SIZE)
        )
        nodes.append(_node(
            bot,
            "想翻哪一页，就输入【/裂隙图鉴 怪物名】。\n"
            "没亲手打赢过的那些，本小姐先替你把名字藏好。",
        ))
        try:
            await bot.send_group_forward_msg(
                group_id=event.group_id,
                messages=nodes,
            )
        except Exception as error:
            print(
                f"[裂隙图鉴] 第 {page_number}/{total_pages} 册合并转发失败，"
                f"降级为单条短目录: {error}"
            )
            await matcher.send("\n".join([header, *lines]))

    await matcher.finish()
