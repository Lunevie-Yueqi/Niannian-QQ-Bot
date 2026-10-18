from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, MessageEvent
from common.data_manager import db

# 复用商店的道具说明和估价逻辑。
from .shop import estimate_item_value, ITEM_DESCRIPTIONS

from common.config import MASTER_ID

audit_matcher = on_command("系统体检", priority=1, block=True)

@audit_matcher.handle()
async def _(bot: Bot, event: MessageEvent):
    if str(event.user_id) != str(MASTER_ID):
        return
        
    await audit_matcher.send("正在生成完整体检报告，绝不折叠，请稍候...")
    
    item_stats_table = db.table('item_stats')
    
    # 排除缺少名称和 UNKNOWN_RECORD 的统计记录。
    all_recorded_items = [
        doc.get('name') for doc in item_stats_table.all() 
        if doc.get('name') and doc.get('name') != 'UNKNOWN_RECORD'
    ]
    
    if not all_recorded_items:
        await audit_matcher.finish("数据库里没有任何物品记录。")
        return

    missing_desc = []
    missing_value = []
    suspicious_items = []
    error_items = [] 

    for item_name in all_recorded_items:
        if not isinstance(item_name, str):
            continue
            
        # 损坏道具由系统动态生成，不要求单独配置说明。
        
        if item_name.startswith("[损坏的]"):
            continue

        # 测试 A：缺乏文本说明
        if item_name not in ITEM_DESCRIPTIONS:
            missing_desc.append(item_name)
            
        # 测试 B：缺乏系统估价
        try:
            base_value = estimate_item_value(item_name)
            # 将未提供估价或估价为 0 的道具列入检查结果。
            if base_value is None or base_value == 0:
                missing_value.append(item_name)
        except Exception as e:
            error_items.append(f"{item_name}({type(e).__name__})")
            
        # 测试 C：真正的可疑乱码或异常名称
        if (len(item_name) > 15 or ("]" in item_name or "[" in item_name)) and not item_name.startswith("[损坏的]"):
            suspicious_items.append(item_name)

    # 输出完整检查结果。
    report = f"📊 全服道具防御性审计报告 (完整无折叠版) 📊\n"
    report += f"总计排查物品：{len(all_recorded_items)} 种\n"
    report += f"--------------------\n"
    
    if error_items:
        report += f"🔥 导致系统报错的剧毒数据 ({len(error_items)}个):\n"
        report += "、".join(error_items) + "\n\n"

    if missing_desc:
        report += f"❌ 缺乏/这是什么说明的道具 ({len(missing_desc)}个):\n"
        report += "、".join(missing_desc) + "\n\n"
        
    if missing_value:
        report += f"⚠️ 系统无法估价的灰度道具 ({len(missing_value)}个):\n"
        report += "、".join(missing_value) + "\n\n"
        
    if suspicious_items:
        report += f"🚨 疑似记账错误的异常名称 ({len(suspicious_items)}个):\n"
        report += "、".join(suspicious_items) + "\n\n"
        
    if not any([error_items, missing_desc, missing_value, suspicious_items]):
        report += "✨ 完美！所有流通中的道具都有完整的定义和定价，无脏数据！"
        
    # strip() 去掉末尾多余的空行
    await audit_matcher.finish(report.strip())