from .sqlite_documents import Query, SQLiteDocumentStore
import datetime
import asyncio
import time
import json
from .config import interaction_tracker, REAL_GROUPS_CONFIG, FAKE_GROUPS_CONFIG, DEFAULT_LEADERBOARD_REWARDS
from .config import RELATIONSHIP_TIERS
from .config import bot_state
from nonebot import get_bot
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment
from common.config import FAKE_GROUPS_CONFIG
import sqlite3
from .config import DateTimeEncoder
from .sqlite_store import ConcurrentBuffUpdate, SQLiteStore, VersionedBuffList
from .interaction_repository import InteractionRepository
from .memory_service import memory_policy
from .group_blessings import effect_value
from .player_data_policy import preserve_and_extend_titles

# 非用户文档数据也只写 SQLite；运行时不存在 JSON 数据源或双写。
db = SQLiteDocumentStore('userdata_v5.db')
User = Query() # 初始化一个查询对象，方便之后查找数据

# 阶段三 切读上位
# 把 SQLite 取出的文本重新解析成旧代码认识的列表和字典，防崩溃
JSON_COLUMNS = {'inventory', 'bank_savings', 'flower_pot', 'item_durability', 'unlocked_titles', 'memories', 'extra_data'}

def _row_to_dict(row):
    if not row: return None
    col_names = [desc[0] for desc in sql_cursor.description]
    user_dict = dict(zip(col_names, row))
    
    for col in JSON_COLUMNS:
        if col in user_dict and isinstance(user_dict[col], str):
            try:
                user_dict[col] = json.loads(user_dict[col])
            except:
                user_dict[col] = [] if col in {'inventory', 'unlocked_titles', 'memories'} else {}
                
    user_dict.pop('extra_data', None)
    # active_buffs 使用独立存储，同时保留列表形式的兼容接口。
    # 快照携带版本号，用于拒绝过期的整表覆盖。
    if user_dict.get('id') is not None and 'buff_store' in globals():
        user_dict.update(buff_store.get_attributes(str(user_dict['id'])))
        user_dict['active_buffs'] = buff_store.get_buffs(str(user_dict['id']))
        user_dict['inventory'] = buff_store.get_inventory(str(user_dict['id']))
    return user_dict

# 从 SQLite 查询玩家数据。
def get_all_users_data():
    """读取中转站：获取全服"""
    sql_cursor.execute("SELECT * FROM users")
    return [_row_to_dict(row) for row in sql_cursor.fetchall()]

def get_user_by_id(user_id: str):
    """单人读取中转站：通过ID获取单条数据"""
    sql_cursor.execute("SELECT * FROM users WHERE id = ?", (str(user_id),))
    return _row_to_dict(sql_cursor.fetchone())

def find_users_by_field(field_name: str, target_value):
    """搜索中转站：条件搜索"""
    if field_name in VALID_COLUMNS:
        sql_cursor.execute(f"SELECT * FROM users WHERE {field_name} = ?", (target_value,))
    else:
        encoded = json.dumps(target_value, ensure_ascii=False, separators=(',', ':'), cls=DateTimeEncoder)
        sql_cursor.execute(
            "SELECT users.* FROM users JOIN user_attributes "
            "ON user_attributes.user_id = users.id "
            "WHERE user_attributes.attribute_key = ? AND user_attributes.value = ?",
            (field_name, encoded),
        )
    return [_row_to_dict(row) for row in sql_cursor.fetchall()]

def insert_new_user(user_data: dict):
    """通过事务化玩家服务创建用户。"""
    update_user_assets_hybrid(str(user_data.get('id')), user_data)

# 【安全初始化 SQLite】
sql_conn = sqlite3.connect('userdata_v5.db', check_same_thread=False)
# 启用 WAL，减少读写互相阻塞。
sql_conn.execute('PRAGMA journal_mode=WAL;') 
sql_cursor = sql_conn.cursor()

# 包含你目前所有暴露业务的完整表结构
sql_cursor.execute('''
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        
        -- 核心资产
        fish_count INTEGER DEFAULT 0,
        favorability INTEGER DEFAULT 0,
        inventory TEXT DEFAULT '[]',          -- 背包列表 (JSON)
        
        -- 银行与经济系统
        bank_savings TEXT DEFAULT '{}',       -- 银行存款对象 (JSON)
        weekly_fish_gain INTEGER DEFAULT 0,   -- 本周收益
        weekly_fish_loss INTEGER DEFAULT 0,   -- 本周消费
        
        -- 种植与耐久度系统 (来自 gardening 和 data_manager)
        flower_pot TEXT DEFAULT '{}',         -- 花盆状态 (JSON)
        item_durability TEXT DEFAULT '{}',    -- 装备耐久度字典 (JSON)
        
        -- 互动与成就系统 (来自 qq_bot_main)
        poke_count INTEGER DEFAULT 0,         -- 被戳次数
        unlocked_titles TEXT DEFAULT '[]',    -- 已解锁称号 (JSON)
        custom_title TEXT DEFAULT '',         -- 当前佩戴称号
        last_ai_action_time REAL DEFAULT 0.0, -- AI冷却时间戳 (浮点数)
        
        -- 剧情与人格记忆系统
        user_profile TEXT DEFAULT '',         -- 玩家核心档案小作文
        memories TEXT DEFAULT '[]',           -- 事件记忆片段 (JSON)
        
        -- 【终极兜底字段】如果你以后非要新增奇奇怪怪的字段，全塞这里！
        extra_data TEXT DEFAULT '{}'
    )
''')
sql_conn.commit()

# 先建立旧 users 表，再初始化带版本控制的仓储。
# 迁移 1 需要从 extra_data.active_buffs 回填数据。
buff_store = SQLiteStore('userdata_v5.db')
interaction_repository = InteractionRepository(buff_store)

# 【安全白名单】获取表中所有的列名，用于后续的自动SQL校验
sql_cursor.execute("PRAGMA table_info(users)")
VALID_COLUMNS = {row[1] for row in sql_cursor.fetchall()}

# 裂隙牧场复用玩家事务服务的同一条连接与锁。这样收容、投喂、离线
# 产出和暴动扣款不会与旧背包/银行结算互相覆盖。
from .rift_ranch import RiftRanchService
rift_ranch_service = RiftRanchService(buff_store, VALID_COLUMNS)


def get_weather_preparation(user_id: str) -> dict | None:
    return buff_store.get_weather_preparation(str(user_id))


def settle_expired_weather_preparation(user_id: str, today: str) -> dict | None:
    return buff_store.settle_expired_weather_preparation(str(user_id), str(today))


def prepare_weather_preparation(user_id: str, **options) -> dict:
    return buff_store.prepare_weather_preparation(str(user_id), **options)


def cancel_weather_preparation(user_id: str) -> dict | None:
    return buff_store.cancel_weather_preparation(str(user_id))


def activate_weather_preparation(user_id: str, **options) -> dict | None:
    return buff_store.activate_weather_preparation(str(user_id), **options)


def get_weather_forecast(user_id: str, observed_date: str) -> dict | None:
    return buff_store.get_weather_forecast(str(user_id), str(observed_date))


def observe_weather(user_id: str, **options) -> dict:
    return buff_store.observe_weather(str(user_id), **options)


def record_rift_capture_opportunity(
    user_id: str, monster_id: str, floor: int, *, now: float | None = None
) -> dict:
    """记录一次裂隙胜利留下的短时收容气息，不改变原战斗奖励。"""
    return rift_ranch_service.record_capture_opportunity(
        str(user_id), str(monster_id), int(floor), now=now
    )


def greenhouse_ranch_co_care(
    user_id: str,
    *,
    ranch_creature_id: int,
    greenhouse_output: str,
    mood: str,
    now: float | None = None,
) -> dict:
    return rift_ranch_service.greenhouse_co_care(
        str(user_id),
        int(ranch_creature_id),
        str(greenhouse_output),
        str(mood),
        now=now,
    )


def update_user_assets_hybrid(user_id: str, update_payload: dict):
    """通过玩家事务服务提供兼容入口。"""
    buff_store.update_player(str(user_id), update_payload, VALID_COLUMNS)


def commit_progression_operation(
    user_id: str,
    *,
    consume_items: dict | None = None,
    grant_items: dict | None = None,
    fish_delta: int = 0,
    rift_fragments_delta: int = 0,
    updates: dict | None = None,
    expected_attributes: dict | None = None,
    reason: str = "progression_operation",
) -> dict:
    """在同一事务中结算一次长期养成操作。"""
    return buff_store.commit_progression_operation(
        str(user_id),
        VALID_COLUMNS,
        consume_items=consume_items,
        grant_items=grant_items,
        fish_delta=fish_delta,
        rift_fragments_delta=rift_fragments_delta,
        updates=updates,
        expected_attributes=expected_attributes,
        reason=reason,
    )


def get_prayer_exchange_energy(
    user_id: str,
    *,
    capacity: int,
    recovery_seconds: int,
    now: float | None = None,
) -> dict:
    return buff_store.get_prayer_exchange_energy(
        str(user_id),
        capacity=capacity,
        recovery_seconds=recovery_seconds,
        now=now,
    )


def commit_prayer_exchange(
    user_id: str,
    *,
    consume_item: str,
    consume_quantity: int,
    reward_item: str,
    reward_quantity: int,
    energy_cost: int,
    energy_capacity: int,
    recovery_seconds: int,
    now: float | None = None,
    reason: str = "prayer_slip_exchange",
) -> dict:
    return buff_store.commit_prayer_exchange(
        str(user_id),
        VALID_COLUMNS,
        consume_item=consume_item,
        consume_quantity=consume_quantity,
        reward_item=reward_item,
        reward_quantity=reward_quantity,
        energy_cost=energy_cost,
        energy_capacity=energy_capacity,
        recovery_seconds=recovery_seconds,
        now=now,
        reason=reason,
    )


def upgrade_tactical_analyzer(user_id: str, **kwargs) -> dict:
    return buff_store.upgrade_tactical_analyzer(
        str(user_id), VALID_COLUMNS, **kwargs
    )


def settle_scratch_card_operation(user_id: str, **kwargs) -> dict:
    return buff_store.settle_scratch_card_operation(str(user_id), **kwargs)


def create_bond_deposit(user_id: str, **kwargs) -> dict:
    return buff_store.create_bond_deposit(str(user_id), **kwargs)


def settle_matured_bond_deposits(user_id: str, **kwargs) -> dict:
    return buff_store.settle_matured_bond_deposits(str(user_id), **kwargs)


def settle_home_visitor(
    user_id: str,
    *,
    expected_date: str,
    expected_visitor_id: str,
    consume_items: dict | None = None,
    grant_items: dict | None = None,
    fish_cost: int = 0,
    recipe_pages: int = 0,
) -> dict:
    return buff_store.settle_home_visitor(
        str(user_id),
        expected_date=expected_date,
        expected_visitor_id=expected_visitor_id,
        consume_items=consume_items,
        grant_items=grant_items,
        fish_cost=fish_cost,
        recipe_pages=recipe_pages,
    )


def equip_user_item(
    user_id: str, item_name: str, equipment_type: str
) -> dict:
    return buff_store.equip_item(
        str(user_id), str(item_name), str(equipment_type)
    )


def settle_farm_pet_feed(user_id: str, **kwargs) -> dict:
    return buff_store.settle_farm_pet_feed(str(user_id), **kwargs)


def settle_acheron_summon(user_id: str, **kwargs) -> dict:
    return buff_store.settle_acheron_summon(str(user_id), **kwargs)


def settle_acheron_attack(user_id: str, **kwargs) -> dict:
    return buff_store.settle_acheron_attack(str(user_id), **kwargs)


def settle_acheron_claim(user_id: str, **kwargs) -> dict:
    return buff_store.settle_acheron_claim(str(user_id), **kwargs)


def expire_acheron(**kwargs) -> dict:
    return buff_store.expire_acheron(**kwargs)


def commit_niannian_farm_action(
    user_id: str, farm_state: dict, *, seed_cost: int, crop: str
) -> int:
    """使用年年的小金库支付种植费用，与玩家状态一起提交。"""
    return buff_store.commit_niannian_farm_action(
        str(user_id), farm_state, VALID_COLUMNS,
        seed_cost=int(seed_cost), crop=str(crop),
    )

def get_user_buffs(user_id: str) -> VersionedBuffList:
    """返回兼容列表接口且携带版本号的增益快照。"""
    return buff_store.get_buffs(str(user_id))


def mutate_user_buffs(user_id: str, mutation) -> VersionedBuffList:
    """在事务中修改增益，避免整列覆盖。"""
    return buff_store.mutate_buffs(str(user_id), mutation)


def transfer_user_fish(sender_id: str, recipient_id: str, amount: int, received: int,
                       sender_attributes: dict, vault_profit: int = 0,
                       vault_source: str = "转账手续费"):
    """事务化转账：双方余额、属性、税款和流水作为一个操作提交。"""
    buff_store.transfer_fish(sender_id, recipient_id, amount, received,
                             sender_attributes, vault_profit, vault_source)


def adjust_user_fish(user_id: str, delta: int, reason: str, metadata: dict | None = None) -> int:
    """原子增减小鱼干；检查、写入和流水处于同一 SQLite 事务。"""
    return buff_store.adjust_fish(str(user_id), int(delta), reason, metadata)


def update_user_and_vault(user_id: str, payload: dict, vault_delta: int, vault_source) -> None:
    """原子提交玩家资产和年年小金库的对应变化。"""
    buff_store.update_player_and_vault(
        str(user_id), payload, VALID_COLUMNS, int(vault_delta), vault_source
    )


def settle_ai_fish_action(user_id: str, action_type: str, requested_amount: int) -> dict:
    return buff_store.settle_ai_fish_action(user_id, action_type, requested_amount)


def settle_ai_action_batch(group_id: str, event_key: str, source: str,
                           actions, **kwargs) -> dict:
    return buff_store.settle_ai_action_batch(
        group_id, event_key, source, actions, **kwargs
    )


def settle_secret_shop_discount_bribe(user_id: str, cost: int, chosen_bait: str) -> dict:
    return buff_store.settle_secret_shop_discount_bribe(user_id, cost, chosen_bait)


def refresh_secret_shop(today: str, new_stock: dict, **kwargs) -> dict:
    return buff_store.refresh_secret_shop(today, new_stock, **kwargs)


def settle_secret_shop_restock_bribe(user_id: str, fish_cost: int, rift_cost: int,
                                     used_items, today: str, new_stock: dict) -> dict:
    return buff_store.settle_secret_shop_restock_bribe(
        user_id, fish_cost, rift_cost, used_items, today, new_stock
    )


def purchase_secret_bait(user_id: str, bait_name: str, base_costs: dict) -> dict:
    return buff_store.purchase_secret_bait(user_id, bait_name, base_costs)


def create_market_listing(user_id: str, item_name: str, quantity: int,
                          listing_fee: int, vault_profit: int, listing: dict) -> int:
    return buff_store.create_market_listing(
        user_id, item_name, quantity, listing_fee, vault_profit, listing
    )


def delist_market_listing(user_id: str, listing_id: int) -> dict:
    return buff_store.delist_market_listing(user_id, listing_id)


def purchase_market_listing(user_id: str, listing_id: int, tax_rate: float,
                            *, seller_id: str | None = None, bargain: bool = False,
                            unique_items=()) -> dict:
    return buff_store.purchase_market_listing(
        user_id, listing_id, tax_rate, seller_id=seller_id,
        bargain=bargain, unique_items=unique_items,
    )


def purchase_shop_item(user_id: str, item_name: str, quantity: int,
                       base_price: int, discount_rate: float,
                       unique_item: bool) -> dict:
    return buff_store.purchase_shop_item(
        user_id, item_name, quantity, base_price, discount_rate, unique_item
    )


def gift_item(sender_id: str, recipient_id: str, item_name: str,
              favor_gain: int) -> dict:
    return buff_store.gift_item(sender_id, recipient_id, item_name, favor_gain)


def settle_inventory_interaction(attacker_id: str, target_id: str, **kwargs) -> dict:
    return buff_store.settle_inventory_interaction(attacker_id, target_id, **kwargs)


def settle_yami_cleanup(user_ids, **kwargs) -> dict:
    return buff_store.settle_yami_cleanup(user_ids, **kwargs)


def settle_npc_raid(user_id: str, npc_key: str, **kwargs) -> dict:
    return buff_store.settle_npc_raid(user_id, npc_key, **kwargs)


def settle_lottery_punishment(user_id: str, **kwargs) -> dict:
    return buff_store.settle_lottery_punishment(user_id, **kwargs)


def settle_duel(winner_id: str, loser_id: str, wager: int, *, count_win: bool,
                consume_lucky_charm: bool, charm_protected: bool) -> dict:
    return buff_store.settle_duel(
        winner_id, loser_id, wager, count_win=count_win,
        consume_lucky_charm=consume_lucky_charm,
        charm_protected=charm_protected,
    )


def settle_revenge(attacker_id: str, victim_id: str, now: float, *,
                   stolen_amount: int, kept_amount: int,
                   minimum_reserve: int) -> dict:
    return buff_store.settle_revenge(
        attacker_id, victim_id, now, stolen_amount=stolen_amount,
        kept_amount=kept_amount, minimum_reserve=minimum_reserve,
    )


def settle_bank_rob(attacker_id: str, victim_id: str, now: float, **kwargs) -> dict:
    return buff_store.settle_bank_rob(attacker_id, victim_id, now, **kwargs)


def settle_pocket_raid(attacker_id: str, victim_id: str, now: float, **kwargs) -> dict:
    return buff_store.settle_pocket_raid(attacker_id, victim_id, now, **kwargs)


def commit_scout(user_id: str, cost: int, scout_buff: dict | None) -> dict:
    return buff_store.commit_scout(user_id, cost, scout_buff)


def commit_photograph(user_id: str, filename: str | None, *,
                      total_photo_count: int, completion_reward: int) -> dict:
    return buff_store.commit_photograph(
        user_id, filename, total_photo_count=total_photo_count,
        completion_reward=completion_reward,
    )


def contribute_guardian_rune(user_id: str, rune_key: str, amount: int,
                             upgrade_costs) -> dict:
    return buff_store.contribute_guardian_rune(
        user_id, rune_key, amount, upgrade_costs
    )


def consume_item_and_update_runtime(user_id: str, item_name: str, updates: dict,
                                    *, expected: dict | None = None,
                                    favorability_delta: int = 0) -> dict:
    return buff_store.consume_item_and_update_runtime(
        user_id, item_name, updates, expected=expected,
        favorability_delta=favorability_delta,
    )


def settle_wake_up(user_id: str, item_name: str, *, break_item: bool) -> dict:
    return buff_store.settle_wake_up(
        user_id, item_name, break_item=break_item,
    )


def settle_runtime_stock_trade(user_id: str, state_key: str, stock_side: str,
                               stock_item_key: str, **kwargs) -> dict:
    return buff_store.settle_runtime_stock_trade(
        user_id, state_key, stock_side, stock_item_key, **kwargs
    )


def get_runtime_state_field(key: str, default=None):
    return buff_store.get_runtime_state_field(key, default)


def get_item_supply_snapshot(item_names=None):
    return buff_store.get_item_supply_snapshot(item_names)


def get_recent_item_flow_snapshot(item_names=None, *, window_days=7, as_of=None):
    return buff_store.get_recent_item_flow_snapshot(
        item_names,
        window_days=window_days,
        as_of=as_of,
    )


def get_recent_trader_acquisition_snapshot(item_names=None, *, window_days=7, as_of=None):
    return buff_store.get_recent_trader_acquisition_snapshot(
        item_names,
        window_days=window_days,
        as_of=as_of,
    )


def start_vault_defense(runtime_updates: dict, *, user_id: str | None = None,
                        trigger_item: str | None = None) -> bool:
    return buff_store.start_vault_defense(
        runtime_updates, user_id=user_id, trigger_item=trigger_item
    )


def plant_item(user_id: str, item_name: str, flower_pot: dict,
               discovery: dict | None = None) -> dict:
    return buff_store.plant_item(user_id, item_name, flower_pot, discovery)


def commit_gardening_operation(user_id: str, flower_pot: dict, **kwargs) -> dict:
    return buff_store.commit_gardening_operation(user_id, flower_pot, **kwargs)


def npc_purchase_market_listing(listing_id: int, buyer_name: str, earnings: int) -> bool:
    return buff_store.npc_purchase_market_listing(listing_id, buyer_name, earnings)


def settle_weekly_leaderboard_rewards(settlement_key: str, awards: dict[str, int]) -> bool:
    return buff_store.settle_weekly_rewards(settlement_key, awards)


def prepare_weekly_stats(period_key: str) -> bool:
    return buff_store.prepare_weekly_stats(period_key)


def finalize_weekly_stats(period_key: str) -> bool:
    return buff_store.finalize_weekly_stats(period_key)


def settle_rift_overflow_damage(event_key: str, repair_costs: dict[str, int],
                                danger_level: int) -> bool:
    return buff_store.settle_rift_overflow_damage(
        event_key, repair_costs, danger_level
    )


def purchase_rift_shop_item(user_id: str, item_name: str, quantity: int,
                            today: str, **kwargs) -> dict:
    return buff_store.purchase_rift_shop_item(
        user_id, item_name, quantity, today, **kwargs
    )


def settle_rift_purification(user_id: str, **kwargs) -> dict:
    return buff_store.settle_rift_purification(user_id, **kwargs)


def record_rift_bestiary_victory(user_id: str, **kwargs) -> dict:
    return buff_store.record_rift_bestiary_victory(str(user_id), **kwargs)


def settle_rift_timeout(**kwargs) -> dict | None:
    return buff_store.settle_rift_timeout(**kwargs)


def refresh_rift_stamina(user_id: str, **kwargs) -> dict:
    return buff_store.refresh_rift_stamina(str(user_id), **kwargs)


def apply_rift_relaunch_v1(*, operational_date: str) -> dict:
    return buff_store.apply_rift_relaunch_v1(
        operational_date=str(operational_date)
    )


def claim_daily_rift_prospect(user_id: str, **kwargs) -> dict:
    return buff_store.claim_daily_rift_prospect(str(user_id), **kwargs)


def refund_daily_rift_prospect(user_id: str, **kwargs) -> bool:
    return buff_store.refund_daily_rift_prospect(str(user_id), **kwargs)


def record_rift_prospect_success(user_id: str, **kwargs) -> dict:
    return buff_store.record_rift_prospect_success(str(user_id), **kwargs)


def discover_home_furniture_recipe(user_id: str, **kwargs) -> dict:
    return buff_store.discover_home_furniture_recipe(str(user_id), **kwargs)


def get_rift_discovery_snapshot(user_id: str) -> dict:
    return buff_store.get_rift_discovery_snapshot(str(user_id))


def record_rift_monster_encounter(user_id: str, **kwargs) -> dict:
    return buff_store.record_rift_monster_encounter(str(user_id), **kwargs)


def record_rift_item_discoveries(user_id: str, **kwargs) -> dict:
    return buff_store.record_rift_item_discoveries(str(user_id), **kwargs)


def begin_rift_exploration(user_id: str, **kwargs) -> dict:
    return buff_store.begin_rift_exploration(str(user_id), **kwargs)


def settle_rift_exploration_combat(user_id: str, **kwargs) -> dict:
    return buff_store.settle_rift_exploration_combat(user_id, **kwargs)


def settle_rift_exploration_loss(user_id: str, payload: dict, **kwargs) -> dict:
    return buff_store.settle_rift_exploration_loss(
        user_id, payload, VALID_COLUMNS, **kwargs
    )


def recover_collector_item(user_id: str, theft_id: str, **kwargs) -> dict:
    return buff_store.recover_collector_item(
        user_id, theft_id, VALID_COLUMNS, **kwargs
    )


def refund_rift_exploration_stamina(user_id: str, **kwargs) -> dict:
    return buff_store.refund_rift_exploration_stamina(user_id, **kwargs)


def attack_world_boss(user_id: str, user_name: str, damage: int, attack_time: float,
                      cooldown: float, expected_spawn_time: float, consumed_items=()) -> dict:
    return buff_store.attack_world_boss(
        user_id, user_name, damage, attack_time, cooldown,
        expected_spawn_time, consumed_items,
    )


def expire_world_boss(expected_spawn_time: float) -> dict | None:
    return buff_store.expire_world_boss(expected_spawn_time)


def merge_world_boss_rewards(rewards: dict, expected_spawn_time: float | None = None,
                             danger_level: int | None = None) -> bool:
    return buff_store.merge_world_boss_rewards(
        rewards, expected_spawn_time, danger_level
    )


def claim_world_boss_reward(user_id: str) -> dict:
    return buff_store.claim_world_boss_reward(user_id)


def contribute_vault_defense(user_id: str, **kwargs) -> dict:
    return buff_store.contribute_vault_defense(user_id, **kwargs)


def settle_vault_defense(success: bool, expected_end_time: float,
                         reward_rate: float, loss_rate: float) -> dict | None:
    return buff_store.settle_vault_defense(
        success, expected_end_time, reward_rate, loss_rate
    )


def settle_black_market_auction(user_id: str, winning_bid: int,
                                inventory_items: dict[str, int], earned_fish: int,
                                auction_id: str) -> dict:
    return buff_store.settle_black_market_auction(
        user_id, winning_bid, inventory_items, earned_fish, auction_id
    )


def place_cat_race_bet(race_id: str, group_id: str, user_id: str,
                       cat_id: int, amount: int, created_ts: float) -> None:
    buff_store.place_cat_race_bet(
        race_id, group_id, user_id, cat_id, amount, created_ts
    )


def get_open_cat_race_bets(race_id: str) -> dict[str, dict[str, int]]:
    return buff_store.get_open_cat_race_bets(race_id)


def settle_cat_race(race_id: str, payouts: dict[str, int]) -> bool:
    return buff_store.settle_cat_race(race_id, payouts)


def refund_abandoned_cat_races(older_than_ts: float) -> dict[str, int]:
    return buff_store.refund_abandoned_cat_races(older_than_ts)


def commit_gacha_operation(user_id: str, payload: dict,
                           commission: int, gacha_state: dict,
                           base_fish: int, base_inventory,
                           *, expected_prediction=None) -> str | None:
    return buff_store.commit_gacha_operation(
        user_id, payload, VALID_COLUMNS, commission, gacha_state,
        base_fish, base_inventory,
        expected_prediction=expected_prediction,
    )


def discover_artisan_clue(user_id: str, **options) -> dict:
    return buff_store.discover_artisan_clue(user_id, **options)


def complete_artisan_commission(user_id: str, **options) -> dict:
    return buff_store.complete_artisan_commission(user_id, **options)


def advance_rift_lens_commission(user_id: str, **options) -> dict:
    return buff_store.advance_rift_lens_commission(user_id, **options)


def charge_rift_lens(user_id: str, **options) -> dict:
    return buff_store.charge_rift_lens(user_id, **options)


def grant_omen_mirror_charge(user_id: str, **options) -> dict:
    return buff_store.grant_omen_mirror_charge(user_id, **options)


def consume_omen_mirror_charge(user_id: str, **options) -> dict:
    return buff_store.consume_omen_mirror_charge(user_id, **options)


def settle_omen_talisman(user_id: str, **options) -> dict:
    return buff_store.settle_omen_talisman(user_id, **options)


def purchase_artisan_blueprint(user_id: str, **options) -> dict:
    return buff_store.purchase_artisan_blueprint(user_id, **options)


def learn_artisan_blueprint(user_id: str, **options) -> dict:
    return buff_store.learn_artisan_blueprint(user_id, **options)


def forge_artisan_recipe(user_id: str, **options) -> dict:
    return buff_store.forge_artisan_recipe(user_id, **options)


def set_gacha_target(user_id: str, cost: int, target: dict) -> dict:
    return buff_store.set_gacha_target(user_id, cost, target)


def exchange_gacha_shards(user_id: str, cost: int, item_name: str, **kwargs) -> dict:
    return buff_store.exchange_gacha_shards(
        user_id, cost, item_name, **kwargs
    )


def settle_bribe(user_id: str, amount: int, **kwargs) -> dict:
    return buff_store.settle_bribe(user_id, amount, **kwargs)


def settle_gambler_hook(user_id: str, cost: int, expected_pending: dict,
                        grant_items, **kwargs) -> dict:
    return buff_store.settle_gambler_hook(
        user_id, cost, expected_pending, grant_items, **kwargs
    )


def settle_bank_withdrawal(user_id: str, requested_amount: int,
                           today: str, **kwargs) -> dict:
    return buff_store.settle_bank_withdrawal(
        user_id, requested_amount, today, **kwargs
    )


def grant_achievement_with_rewards(user_id: str, achievement_name: str,
                                   reward_tiers: dict) -> dict:
    return buff_store.grant_achievement_with_rewards(
        user_id, achievement_name, reward_tiers
    )


def claim_daily_task_reward(user_id: str, today: str,
                            required_count: int, reward: int) -> int:
    return buff_store.claim_daily_task_reward(
        user_id, today, required_count, reward
    )


def claim_global_flag(flag_name: str) -> bool:
    return buff_store.claim_global_flag(flag_name)


def claim_rift_observation_first_rewards(
    user_id: str, reward_candidates: dict[str, int]
) -> dict:
    return buff_store.claim_rift_observation_first_rewards(
        user_id, reward_candidates
    )


def update_player_and_rescue_home_stray(user_id: str, payload: dict, mood: str) -> dict:
    return buff_store.update_player_and_rescue_home_stray(
        user_id, payload, VALID_COLUMNS, mood
    )


def invest_user_fish(user_id: str, group_id: str, amount: int, phase: int,
                     project_name: str, target: int, tier_rules: dict | None = None) -> dict:
    """原子提交投资扣款、群进度和玩家终身投资额。"""
    return buff_store.invest_in_group(
        user_id, group_id, amount, phase, project_name, target, tier_rules
    )


def complete_group_investment(group_id: str, phase: int, project_name: str,
                              target: int, blessing: dict) -> bool:
    """仅允许一个并发请求完成并推进指定群的投资阶段。"""
    return buff_store.complete_group_investment(group_id, phase, project_name, target, blessing)


def settle_group_investment_dividends(group_id: str, phase: int, project_name: str,
                                      settlement_key: str, dividend_rate: float,
                                      tier_rules: dict) -> dict | None:
    """同一群、同一周的分红只结算一次，所有玩家入账和结算标记同事务提交。"""
    return buff_store.settle_group_investment_dividends(
        group_id, phase, project_name, settlement_key, dividend_rate, tier_rules
    )


def cast_group_investment_vote(group_id: str, user_id: str, phase: int,
                               vote_id: str) -> tuple[bool, str | None]:
    """事务化记录群祝福投票，避免同时投票互相覆盖。"""
    return buff_store.cast_group_investment_vote(group_id, user_id, phase, vote_id)


def get_group_blessing_effect(group_id: str, effect: str, default=None):
    """读取当前群仍生效的永久祝福与限时共同增益。"""
    group = db.table('groups').get(Query().id == str(group_id))
    return effect_value(dict(group) if group else None, effect, default)

# 装备耐久度系统核心设定
ITEM_MAX_DURABILITY = {
    "专业钓鱼竿": 40,
    "寻宝鱼线": 50,
    "战术分析仪": 20,
    "万象透镜": 30,
    "防风炉心": 4,
}


# 全局物品名称修复映射表
ITEM_RENAMING_MAP = {
    # 已知问题
    "猫神的“胡作非为”许可证": "神罚豁免券",
    "一根从年年头上偷偷掉下来的、闪着神圣光芒的呆毛。这绝对是无价之宝，拥有它的人，仿佛拥有了整个猫咪宇宙的宠爱！": "年年的金色呆毛",
    "被年年祝福过的鱼饵": "普通鱼饵",
    "一部老式相机": "老式相机",
    "残破的星象图碎片(壹)": "星象图碎片壹",
    "残破的星象图碎片(贰)": "星象图碎片贰",
    "残破的星象图碎片(叁)": "星象图碎片叁",
    "残破的星象图碎片(肆)": "星象图碎片肆",
    "残破的星象图碎片(伍)": "星象图碎片伍",
    "残破的星象图碎片(陆)": "星象图碎片陆",
    "残破的星象图碎片(柒)": "星象图碎片柒",
    "残破的星象图碎片(捌)": "星象图碎片捌",
    
}


def get_or_create_user(user_id: str):
    """
    获取或创建用户，补齐并保存缺失字段。
    """
    user_id = str(user_id)
    user_data = get_user_by_id(user_id)
    
    # 默认用户数据结构
    default_data = {
        'id': user_id,
        'favorability': 5,
        'last_heart_to_heart_date': '1970-01-01', 
        'last_contract_date': '1970-01-01', # 记录上次订立契约的日期
        'contract_hint_given': False, # 记录是否给过明确的契约提示
        'user_profile': "", # 用于存放AI提炼的核心人物档案（300字以内）
        'fish_count': 10,
        'last_signin': '1970-01-01', 
        'inventory': [],
        'birthday_settings': {'birthday': None, 'groups': []},      # 生日 (格式: 'MM-DD')
        'command_usage': {},        # 命令使用次数统计
        'last_fortune_date': '1970-01-01', # 上次占卜日期
        'daily_fortune': None,      # 当日运势缓存
        'last_feed_date': '1970-01-01', # 上次投喂的日期
        'daily_feed_count': 0,          # 当日已投喂次数
        'duel_wins': 0,         # 决斗胜利次数
        'roulette_losses': 0,   # 轮盘中奖（输）的次数
        'last_tile_draw_date': '1970-01-01', # 上次摸牌日期
        'daily_tile_draw': None,            # 当日摸牌结果
        'total_lottery_count': 0,
        'consecutive_zero_lottery': 0,
        'daily_shop_purchases': {}, # 用于记录每日限购商品的购买日期
        'last_yaku_date': '1970-01-01',      # 上次幸运役日期
        'daily_yaku': None,                 # 当日幸运役结果
        'achievements': [],                 # 存储已获得的成就名称
        'consecutive_signin_days': 0,       # 连续签到天数
        'total_signin_days': 0,
        'gacha_timestamps': [],   # 用于扭蛋惩罚系统
        'nian_equipment': {      # 年年的信物栏，用于对抗暗影
            'weapon': None,      # 武器信物，如：净化的猫爪
            'armor': None,       # 防具信物，如：守护之心围巾
            'charm': None        # 守护符信物，如：破邪猫铃
        },
        'gifts_sent': 0,                    # 赠送成功次数
        'unlocked_memories': [],
        'active_buffs': [],                 
        'memories': [], 
        'last_ai_action_time': 0.0, # AI上次对你进行资源操作的时间戳
        'daily_ai_reward_count': 0, # 当日已获得AI正向奖励（鱼干/好感）的次数
        'last_ai_reward_date': '1970-01-01', # 上次获得AI正向奖励的日期（用于跨天判定）
        'custom_nickname': None, # 确保改名卡等功能依赖的字段存在
        'custom_title': None,    # 用于存放钓鱼大赛等活动获得的称号
        'unlocked_titles': [],   # 用于存放所有已解锁的称号
        'lottery_timestamps': [], # 确保祈愿插件依赖的字段存在
        'last_lottery_date': '1970-01-01',    # 上次祈愿的日期
        'consecutive_lottery_days': 0,        # 连续祈愿天数
        'daily_lottery_count': 0,             # 每日祈愿次数，用于新的神罚系统
        'lottery_ban_until': 0.0,             # 祈愿神罚冷静期，专治空钱包小号
        'weekly_lottery_gain': 0, # 确保排行榜依赖的字段存在
        'weekly_lottery_loss': 0, # 确保排行榜依赖的字段存在
        'last_week_fish_count': 0,  # 上周一结算时的小鱼干数量快照
        'weekly_fish_gain': 0,      # 上周总共赚取的小鱼干
        'weekly_fish_loss': 0,      # 上周总共亏掉的小鱼干
        'last_dragon_resonate_date': '1970-01-01', # 上次与龙共鸣的日期
        'last_dragon_feed_date': '1970-01-01', # 上次喂龙的日期
        'dragon_rare_fish_count': 0,           # 龙的进化进度 (满100进化)
        'dragon_shield_count': 0,              # 龙抵挡灾难的次数 (满3次变蛋)
        'dragon_state': 'active',              # 龙的状态: active(活跃), sleeping(沉睡)
        'last_fishing_date': '1970-01-01', # 上次钓鱼的日期
        'daily_fishing_count': 0,           # 每日钓鱼次数，用于神罚系统
        'last_trash_king_trigger_date': '1970-01-01',
        'investment_title': "无", # 用于存放投资贡献头衔
        'bank_frozen_until': 0.0, # 用于记录银行冻结截止时间戳
        'daily_transfers': {'date': '1970-01-01', 'targets': {}},
        'collected_photos': [], # 补上写真功能的字段
        'daily_cooking_count': 0,           # 每日烹饪次数
        'last_cooking_date': '1970-01-01',  # 上次烹饪的日期
        'race_wins': 0, # 赛猫冠军次数
        'weekly_duel_wins': 0,              # 每周决斗胜利次数
        'weekly_race_wins': 0,              # 每周赛马冠军次数
        'last_attack_time': 0.0,      # 上次发起奇袭的时间戳
        'last_bank_rob_time': 0.0,    # 上次尝试突袭金库的时间戳
        'under_protection_until': 0.0, # 被保护（无法被奇袭）的截止时间戳
        'rob_success_count': 0,       # 奇袭成功次数
        'rob_fail_count': 0,          # 奇袭失败次数
        'times_robbed_count': 0,      # 被奇袭成功次数
        'weekly_attack_success_count': 0, # 每周奇袭成功次数
        'fishing_timestamps': [],           # 用于记录短时间内钓鱼的频率，以应对刷屏行为
        'cooking_skill': 0,                 # 烹饪熟练度，影响成功率和解锁菜谱
        'unlocked_recipes': ["猫的报恩（烤鱼）"], # 玩家已解锁的菜谱列表，初始自带一道菜
        'claimed_cooking_milestones': [], # 记录已领取的厨艺里程碑
        'claimed_achievement_rewards': [], # 记录已领取的成就里程碑奖励
        'claimed_trash_milestones': [], # 记录已领取的垃圾清理里程碑奖励
        'daily_plead_count': 0, # 补上恳求功能的字段
        'daily_cookie_consumed_count': 0,           # 用于记录今天已经吃了多少个猫爪饼干。
        'last_cookie_consumption_date': '1970-01-01', # 记录上一次吃饼干的日期，用于每日重置计数。
        'fed_item_history': [],              # 美食家成就依赖
        'fed_item_counts': {},              # 用于记录每种物品的投喂次数
        'last_plead_date': '1970-01-01', # 补上恳求功能的字段
        'daily_adventure_count': 0, # 补上探险次数的字段
        'last_adventure_date': '1970-01-01', # 补上探险日期的字段
        'last_stamina_reset_date': '1970-01-01', # 上次重置体力的日期
        'current_stamina': 100,                 # 当前体力值
        'last_rift_health_reset_date': '1970-01-01', # 裂隙生命与体力同日恢复，但分别留痕，兼容当天上线的旧存档
        'rift_health': 150,                     # 裂隙战斗剩余生命，胜利后跨场保留
        'max_rift_health': 150,                 # 每日裂隙生命上限
        'last_rift_injury_reset_date': '1970-01-01', # 伤势以每日 05:00 为换日边界独立清零
        'rift_injury': 0,                       # 裂隙伤势：0~100，达到 100 时停止继续战斗
        'rift_tutorial_version': 0,             # 已亲历的新裂隙教学层数；重启方案后从第一层重新学习
        'rift_floor': 0,                        # 已成功挑战的裂隙最高层数
        'rift_fragments': 0,                    # 用于升级和兑换的特殊货币“裂隙碎片”
        'rift_bestiary_victories': {},          # 图鉴胜场独立计数，不读取旧讨伐记录
        'rift_bestiary_rewarded_monsters': [],  # 已结算过首次图鉴奖励的怪物
        'rift_bestiary_claimed_milestones': [], # 已自动结算的图鉴物种里程碑
        'equipment_levels': {},                 # 记录信物的强化等级，格式: {"信物名": 等级}
        'equipment_refinements': {},            # 记录信物的精炼阶数，格式: {"信物名": 阶级}
        'daily_stamina': 100,
        'debt_info': {
            "principal": 0,      # 本金
            "interest": 0,       # 利息
            "due_date": 0.0,     # 还款截止日 (时间戳)
            "is_defaulted": False # 是否已违约
        },
        'poke_count': 0, 
        'total_fishing_count': 0,           # 累计钓鱼次数 (用于“钓鱼大师”)
        'consecutive_fishing_days': 0,      # 连续钓鱼天数 (用于“钓鱼大师”)
        'trash_cleaned_count': 0,           # 清理垃圾总数 (用于“鱼塘清洁工”)
        'bank_savings': {
            "balance": 0,                   # 银行存款余额
            "last_interest_date": '1970-01-01' # 上次计算利息的日期
        },
        'soul_linked_to': None,             # 灵魂锁链：绑定的吸血大号
        'soul_link_expire_time': 0.0,       # 灵魂锁链：过期时间戳
        'last_bank_event_date': '1970-01-01', 
        'daily_bank_transactions': 0, # 记录每日银行操作（存/取款）的次数
        'last_bank_transaction_date': '1970-01-01', # 记录上次银行操作的日期，用于每日重置
        'bond_deposits': [],
        'scratch_card_stats': {},
        'gacha_junk_count': 0,      # 垃圾王成就计数
        'salvage_count': 0,         # R之炼金术士成就计数
        'gacha_miss_streak': 0,     # 非酋之王成就计数
        'gacha_prediction': None,   # 用于存放命运探测针的结果
        'has_emotional_resonance': False, # 用于标记是否解锁“情感共鸣”被动技能
        'answered_nian_gift_question': False, # 记录是否回答过“我这个礼物你喜欢吗”的问题
        'comforted_nian_after_photo': False, # 用于记录是否触发过“相片后拥抱”的高好感度事件
        'discovered_lab_photo': False,       # 用于记录是否触发过“发现实验室合影”事件，防止重复刷好感
        'comforted_nian_at_warehouse': False, # 用于记录是否触发过“仓库安慰年年”事件
        'asset_log': [],         
        'total_gacha_pulls': 0,     # 一发入魂成就计数
        'secret_chant_revealed': False, # 秘密
        'home_memories': [],            # 存放家园中的特殊回忆
        'housing': {
            'type': None,                   # 房产类型, e.g., "纸箱小屋"
            'purchase_date': None,          # 购买日期 'YYYY-MM-DD'
            'last_work_time': 0.0,          # 上次家园工作的时间戳
            'last_event_time': 0.0,         # 上次触发家园事件的时间戳
            'furniture': [],                # 存放已购买的家具名称
            'comfort_level': 0,             # 家园舒适度
            'last_furniture_income_date': '1970-01-01', # 上次计算家具收益的日期
            'cleanliness': 100,             # 家园清洁度 (100为满)
            'last_clean_time': 0.0,         # 上次打扫房间的时间戳
            'renovation_level': 0,                     
            'max_furniture_slots': 3,       
            'unlocked_functions': [],      
            'invested_in_renovation': {"fish": 0, "materials": {}}, 
            'mailbox': [],   
            'under_review': False,          # 房屋是否处于审查状态
            'home_vigor': 100,              # 家园活力，用于家园工作
            'last_vigor_recovery_date': '1970-01-01', # 上次恢复活力的日期
            'is_damaged': False,    
            'is_seized': False,        # 标记房屋是否被裂隙怪物损坏
            'repair_cost': 0,               # 房屋的维修费用
            'last_world_boss_attack_time': 0.0, # 上次挑战终焉巨兽的时间戳
        },
        'daily_gacha_count': 0,             # 每日扭蛋次数
        'last_gacha_date': '1970-01-01',    # 上次扭蛋的日期
        'gacha_ban_until': 0.0,             # 扭蛋冷静期截止时间戳
        'gacha_debuff': {"active": False},  # 扭蛋恶作剧状态
        'gacha_punishment_tier': 0,         # 当前情绪阶段
        'fish_dex': {}, # 鱼类图鉴, 格式: {"鱼名": {"heaviest": 0.0, "count": 0}}
        'claimed_dex_rewards': [], # 已领取的图鉴收集奖励
        'claimed_investment_rewards': {}, 
        'item_durability': {}, 
        'claimed_signin_milestones': [], 
        'lifetime_investment': 0, 
        'dream_greenhouse': {
            'unlocked': False,              # 是否已解锁温室
            'ecosystems': [],               # 已建造的生态区列表, e.g., ["林地", "溪流"]
            'ecosystem_levels': {},         # 已建生态区的扩建等级，旧数据默认从1级继续
            'creatures': [],                  # 养育中的生物列表, e.g., [{"name": "月光蝌蚪", "mood": 100, "ecosystem": "溪流"}]
            'next_creature_id': 1,          # 稳定个体编号，避免同名伙伴照料错位
            'last_feed_date': '1970-01-01', # 记录上次喂养日期
            'daily_feed_count': 0,         # 每日喂养次数
            'harvest_bin': [],             # 收获箱，用于存放每日产出
            'notices': [],                 # 不进入背包的出生、来客与生活便笺
            'habitat_bond': {},            # 三处居所各自的手记进度
            'pending_invitations': {},     # 真实跨玩法邂逅留下的限时邀请
            'source_progress': {},         # 各条来客路径的连续寻访记录
            'external_invites': {},        # 每个新物种最多两次外部邀请
            'discovered_species': [],      # 仅记录真正见过的物种
            'weekly_links': {},            # 堆肥、溪流投喂、共照与同行周记
            'home_displays': [],           # 最多三处，只影响来访叙事的小景
        },
        'learned_skills': [],               # 保存智慧果实解锁的技能。
        'flower_pot': {
            'item_name': None,      # 当前种植的物品名称
            'plant_time': 0.0,      # 种植时的时间戳
            'water_count': 0,       # 浇水次数
            'fertilizer_effect': 1.0 # 肥料效果，1.0为无效果
        },
        'last_work_time': 0, # 打工冷却时间戳
        'work_proficiency': {}, # 用于记录各项工作的熟练度
        'daily_tasks': {
            'last_reset_date': '1970-01-01', # 上次重置任务的日期
            'completed_tasks': [],          # 已完成的任务ID列表
            'reward_claimed': False         # 今日奖励是否已领取
        },
        # 次元保险箱数据结构
        'dimensional_safe': {
            'level': 0,         # 保险箱等级，0代表未拥有
            'slots': 0,         # 当前总槽位
            'items': [],         # 储存的物品列表
            'balance': 0        # 储存的小鱼干余额
        },
        'thievery_proficiency': 0,          # 妙手空空熟练度
        'artisan_upgrades': {},             # 记录由工匠·辛德进行的锻造等级
        'last_thievery_practice_date': '1970-01-01', # 上次练习妙手空空的日期
        'daily_thievery_practice_count': 0, # 每日练习次数
        'last_sleight_of_hand_time': 0.0,   # 上次使用【妙手空空】的时间戳，用于冷却
    }


    if not user_data:
        insert_new_user(default_data)
        return default_data
    

    # 1. 深拷贝一份原始数据，用于后续比较差异
    import copy
    original_data_before_merge = copy.deepcopy(user_data)

    # 2. 定义一个只负责合并数据的简单递归函数
    def merge_dicts(default, user):
        for key, default_value in default.items():
            if key not in user:
                user[key] = default_value
            elif isinstance(default_value, dict) and isinstance(user.get(key), dict):
                merge_dicts(default_value, user[key])

    # 3. 在 user_data 上直接执行合并操作
    merge_dicts(default_data, user_data)

    # 4. 读取路径只补齐缺省值，不删除或转换玩家已有数据。
    update_payload = {}
    for key, value in user_data.items():
        if key not in original_data_before_merge or original_data_before_merge[key] != value:
            update_payload[key] = value

    if update_payload:
        update_user_assets_hybrid(user_id, update_payload)
        print(f"[数据自动修复] 已为用户 {user_id} 补充了缺失的字段，并成功写入数据库。变动内容: {list(update_payload.keys())}")

    # 称号追溯与补齐
    # 每次都执行，确保数据同步，使用集合操作保证高效和准确
    reconstructed_titles = set() # 使用集合来自动去重

    # 1. 从鱼类图鉴追溯称号
    # 在此维护称号数据，避免循环导入。
    DEX_REWARD_TIERS_DATA = { 
        5: {"title": "见习投喂官"}, 10: {"title": "有点用处的两脚兽"}, 20: {"title": "鱼塘承包者"}, 
        25: {"title": "海鲜御厨"}, 30: {"title": "海之征服者"}, 35: {"title": "深海的知己"}, 
        40: {"title": "神钓侠侣"}, 45: {"title": "海洋的低语者"}, 50: {"title": "灵魂渔者"}, 
        55: {"title": "深海垂钓客"}, 60: {"title": "传说观测者"}, 65: {"title": "汐语者"},
        # 图鉴总数按 79 计算。
        79: {"title": "年年的专属海王"} 
    }
    collected_fish_count = len(user_data.get('fish_dex', {}))
    for required_count, data in DEX_REWARD_TIERS_DATA.items():
        if collected_fish_count >= required_count and data.get("title"):
            reconstructed_titles.add(data["title"])
    
    # 2. 从厨艺里程碑追溯称号
    COOKING_MILESTONES_DATA = { 
        50: {"title": "厨房新秀"}, 100: {"title": "美食家"}, 200: {"title": "特级厨师"}
    }
    cooking_skill = user_data.get('cooking_skill', 0)
    for required_skill, data in COOKING_MILESTONES_DATA.items():
        if cooking_skill >= required_skill and data.get("title"):
            reconstructed_titles.add(data["title"])

    # 3. 将当前佩戴的称号也加入追溯列表，以防万一它不在任何获取途径里（比如活动限定）
    current_title = user_data.get('custom_title')
    if current_title:
        reconstructed_titles.add(current_title)
    
    # 对比并更新
    existing_titles = list(user_data.get('unlocked_titles', []))
    final_title_list = preserve_and_extend_titles(existing_titles, reconstructed_titles)
    if final_title_list != existing_titles:
        update_user_assets_hybrid(user_id, {'unlocked_titles': final_title_list})
        user_data['unlocked_titles'] = final_title_list # 同步更新内存
        print(f"[称号同步系统] 已为玩家 {user_id} 同步称号列表，现有 {len(final_title_list)} 个称号。")


    return user_data

# 指令调用记录
def record_command_usage(user_id: str, command_name: str):
    """
    记录用户使用指令的次数，并更新到数据库。
    """
    user_data = get_or_create_user(user_id)
    usage = user_data.get('command_usage', {})
    usage[command_name] = usage.get(command_name, 0) + 1
    update_user_assets_hybrid(user_id, {'command_usage': usage})

def update_last_interaction(user_id: str, user_name: str, interaction_type: str,
                            group_id: str | None = None):
    """更新最近一次的互动者信息"""
    interaction_tracker['user_id'] = user_id
    interaction_tracker['user_name'] = user_name
    interaction_tracker['timestamp'] = time.time()
    interaction_tracker['type'] = interaction_type # 更新互动类型
    if group_id is not None:
        interaction_repository.record_interaction(
            str(group_id), str(user_id), str(user_name), str(interaction_type)
        )
    print(f"[互动追踪] 已更新最近互动者: {user_name} ({user_id}), 类型: {interaction_type}")

# 新的记忆
def add_user_memory(user_id: str, memory_type: str, content: str,
                    duration_days: int | None = None, group_id: str = ""):
    """
    为用户添加一个记忆片段。
    :param user_id: 用户ID
    :param memory_type: 记忆类型 (e.g., 'gift', 'achievement')
    :param content: 记忆的具体内容 (e.g., '猫薄荷', '常胜将军')
    :param duration_days: 记忆的有效天数
    """
    policy = memory_policy(memory_type)
    current_time = time.time()
    permanent = bool(policy["permanent"])
    days = policy["days"] if duration_days is None else max(1, int(duration_days))
    expires_ts = None if permanent or days is None else current_time + days * 86400
    interaction_repository.add_memory(
        str(user_id), str(group_id), str(policy["kind"]), str(content),
        source=f"game_event:{memory_type}",
        source_event_id=f"{memory_type}:{time.time_ns()}",
        importance=int(policy["importance"]), expires_ts=expires_ts,
        permanent=permanent, created_ts=current_time,
    )

def get_relationship_tier(favor_score: int) -> dict:
    """根据好感度分数，返回对应的关系等级信息。"""
    for tier_name, tier_data in RELATIONSHIP_TIERS.items():
        if tier_data["min"] <= favor_score <= tier_data["max"]:
            return {"name": tier_name, "title": tier_data["title"]}
    # 如果分数超出范围，返回一个默认值
    return {"name": "普通", "title": "普通的二脚兽"}

def get_or_create_group(group_id: str):
    """
    获取或创建群组数据，并储存在 'groups' 表中。
    """
    group_id = str(group_id)
    # 1. 获取 'groups' 表的实例
    groups_table = db.table('groups')
    Group = Query()
    
    result = groups_table.get(Group.id == group_id)
    if result:
        return result
    
    # 如果群组数据不存在，则创建默认结构
    default_group_data = {
        'id': group_id,
        'investments': {}, # 用于存放各项目的投资进度
        'active_buffs': [] # 用于存放已激活的群组增益效果
    }
    # 2. 向 'groups' 表中插入新群组
    groups_table.insert(default_group_data)
    return default_group_data


# 定义人气里程碑
POPULARITY_MILESTONES = {
    10: "🎉 年年播报：今天的群里好热闹呀！人气已经达到10点了！谢谢大家陪我玩，年年很开心！",
    25: "🎉 年年特别播报：哇！今天的人气超旺，已经突破25点了！感觉浑身充满了力量！你们都是最棒的！",
    50: "🎊【里程碑达成】🎊 天哪！今天的人气达到了史无前例的50点！年年决定了，你们就是我最好的朋友！为了感谢大家，今晚可能会有好事发生哦...（比如日记和自语的概率UP UP！）",
    100: "🎊 重大发表！本群人气指数突破【100】大关！感谢每一位活跃的群友！",
    200: "🎊 见证历史！本群人气度达到了【200】！这一定是年年最喜欢的群之一！"
}


# 【2. 广播里程碑的辅助函数】
async def _broadcast_milestone_message(message: str, group_id: str):
    """异步发送里程碑广播消息"""
    try:
        bot = get_bot()
        await bot.send_group_msg(group_id=int(group_id), message=message)
    except Exception as e:
        print(f"[里程碑广播] 向群 {group_id} 发送消息失败: {e}")


# 获取指定群组的持久化人气数据
def _get_group_popularity_data(group_id: str) -> dict:
    """从数据库读取或创建指定群当天的人气记录。"""
    group_id = str(group_id)
    today_str = str(datetime.date.today())
    
    group_stats_table = db.table('group_stats')
    GroupStat = Query()
    
    # 在 'group_stats' 表中查找今天、本群的记录
    result = group_stats_table.get((GroupStat.group_id == group_id) & (GroupStat.date == today_str))
    
    if result:
        return result
        
    # 如果今天还没有记录，则为本群创建新的条目
    default_data = {
        'group_id': group_id,
        'date': today_str,
        'popularity': 0,
        'interacted_users': [],       # 使用列表保存数据，以便序列化。
        'announced_milestones': []
    }
    group_stats_table.insert(default_data)
    return default_data


# 增加每日人气的函数
def increase_daily_popularity(user_id: str, group_id: str):
    """增加用户在指定群的每日人气，并持久化。"""
    user_id, group_id = str(user_id), str(group_id)
    today_str = str(datetime.date.today())

    # 1. 获取特定于此群组的今日持久化数据
    group_pop_data = _get_group_popularity_data(group_id)
    
    # 2. 检查用户今天是否已为本群贡献过人气
    if user_id not in group_pop_data['interacted_users']:
        old_popularity = group_pop_data['popularity']
        new_popularity = old_popularity + 1

        # 在本地字典中更新数据
        group_pop_data['popularity'] = new_popularity
        group_pop_data['interacted_users'].append(user_id)

        print(f"[人气系统] 群 {group_id} | 用户 {user_id} 增加了今日人气，从 {old_popularity} -> {new_popularity}")

        # 3. 检查里程碑
        for milestone, message in POPULARITY_MILESTONES.items():
            if old_popularity < milestone <= new_popularity and milestone not in group_pop_data['announced_milestones']:
                print(f"[人气系统] 群 {group_id} 触发了新的里程碑：{milestone}点！")
                asyncio.create_task(_broadcast_milestone_message(message, group_id))
                group_pop_data['announced_milestones'].append(milestone)
                break 

        # 保存更新后的数据
        group_stats_table = db.table('group_stats')
        GroupStat = Query()
        group_stats_table.update({
            'popularity': group_pop_data['popularity'],
            'interacted_users': group_pop_data['interacted_users'],
            'announced_milestones': group_pop_data['announced_milestones']
        }, (GroupStat.group_id == group_id) & (GroupStat.date == today_str))


METAPHYSICS_CHANT = "年年最可爱了，给我出货！"

async def check_and_reveal_secret_chant(bot: Bot, event: GroupMessageEvent, user_id: str):
    """
    检查用户好感度是否达标，如果达标且从未被告知过秘密，就私聊发送玄学咒语。
    """
    # 设置触发私聊的好感度门槛
    FAVORABILITY_THRESHOLD = 200 

    user_data = get_or_create_user(user_id)

    # 核心判断：好感度达标，且“秘密已揭示”标记为False
    if (user_data.get('favorability', 0) >= FAVORABILITY_THRESHOLD and
            not user_data.get('secret_chant_revealed', False)):

        # 准备私聊的秘密消息，文案完全符合年年的傲娇性格
        secret_message = (
            f"（你注意到年年把你拉到一边，红着脸，用只有你们俩能听到的声音小声说：）\n\n"
            f"“喂...看在你对我这么好的份上，本小姐就偷偷告诉你一个秘密好了！\n"
            f"下次去玩那个闪光的大箱子（扭蛋机）时，你就大声喊出来：\n\n"
            f"「{METAPHYSICS_CHANT}」\n\n"
            f"说、说不定会有意想不到的好事发生哦！这可是我专门为你准备的，不许告诉别人，听到了没！”"
        )

        try:
            # 【主要流程】尝试发送私聊消息
            await bot.send_private_msg(user_id=int(user_id), message=secret_message)
            
            # 发送成功后，更新数据库并发送公开提示
            update_user_assets_hybrid(user_id, {'secret_chant_revealed': True})
            print(f"[秘密揭示] 已成功向用户 {user_id} 发送私聊。")
            
            await asyncio.sleep(1)
            user_nickname = event.sender.card or event.sender.nickname
            public_hint = f"（年年好像把 @{user_nickname} 拉到一边，红着脸悄悄说了些什么。）"
            await bot.send_group_msg(group_id=event.group_id, message=public_hint)

        except Exception as e:
            # 【备用流程】如果私聊失败，则切换为在群内@用户
            print(f"[秘密揭示] 尝试私聊用户 {user_id} 失败: {e}。切换至备用方案...")
            
            # 准备一条符合角色设定的、在群里公开说的备用消息
            public_fallback_message = (
                f"{MessageSegment.at(user_id)}\n"
                "（年年本来想悄悄把你拉到一边说话，但发现你好像不让陌生的猫娘给你发消息...）\n\n"
                "“哼，真是个警惕的家伙！那我就在这里小声说好了，你听好哦...”\n"
                "“...下次去玩那个闪光的大箱子（扭蛋机）时，你就大声喊出来：”\n\n"
                f"「{METAPHYSICS_CHANT}」\n\n"
                "“...说、说不定会有好事发生！这可是我们之间新的秘密了，不许让太多人听到哦！”"
            )
            
            try:
                # 尝试在群里发送备用消息
                await bot.send_group_msg(group_id=event.group_id, message=public_fallback_message)
                
                # 发送成功后，同样更新数据库标记，确保不再重复发送
                update_user_assets_hybrid(user_id, {'secret_chant_revealed': True})
                print(f"[秘密揭示|备用方案] 已通过群聊@成功向用户 {user_id} 发送玄学咒语。")

            except Exception as e2:
                # 如果连群消息都发送失败（极罕见情况），则记录最终的错误
                print(f"[秘密揭示|备用方案] 致命错误！尝试在群聊 {event.group_id} 发送@消息也失败了: {e2}")


def get_all_interacted_users_in_group(group_id: str) -> set:
    """
    获取指定群组中，有史以来所有互动过的用户ID集合。
    这通过查询 group_stats 表中所有与该 group_id 相关的记录来完成。

    :param group_id: 群组ID
    :return: 一个包含所有互动过的用户ID的集合(set)，确保无重复。
    """
    group_id = str(group_id)
    group_stats_table = db.table('group_stats')
    GroupStat = Query()

    # 查找所有与该群组相关的历史记录
    all_group_records = group_stats_table.search(GroupStat.group_id == group_id)

    # 使用集合来自动处理重复的用户ID
    all_users_in_group = set()

    # 遍历所有记录，将 interacted_users 合并到集合中
    for record in all_group_records:
        # record.get('interacted_users', []) 确保即使字段不存在也不会报错
        all_users_in_group.update(record.get('interacted_users', []))
    
    print(f"[数据查询] 在群 {group_id} 中找到了 {len(all_users_in_group)} 位历史互动成员。")
    return all_users_in_group


# 设家园回忆系统辅助函数
def add_home_memory(user_id: str, memory_text: str):
    """
    为用户添加一条家园回忆。
    回忆会自动加上日期，并只保留最近的30条。
    """
    user_id = str(user_id)
    user = get_or_create_user(user_id)
    memories = user.get('home_memories', [])
    
    today_str = str(datetime.date.today())
    new_memory = {"date": today_str, "memory": memory_text}
    
    memories.append(new_memory)
    
    # 为了防止日记无限膨胀，只保留最近的30条回忆
    if len(memories) > 30:
        memories = memories[-30:]
        
    update_user_assets_hybrid(user_id, {'home_memories': memories})
    print(f"[家园回忆系统] 已为用户 {user_id} 添加新回忆: {memory_text}")

# ---
# 使用上下文变量汇总当前指令的物品流通。
# ---
import functools
from contextvars import ContextVar
from nonebot.exception import FinishedException

# 使用上下文变量记录当前指令的经济变动。
# default=[] 确保即使没有设置上下文，调用get()也不会报错
item_log_var = ContextVar('item_log_context', default={"produced": [], "consumed": []})

def produce_item(item_name: str, quantity: int = 1, *, track_recent_flow: bool = True):
    """
    在“隐形账本”上记录一笔【产出】。
    可以在任何被装饰器包裹的函数内部直接调用。
    """
    log = item_log_var.get()
    log["produced"].append((item_name, quantity, bool(track_recent_flow)))

def consume_item(item_name: str, quantity: int = 1, *, track_recent_flow: bool = True):
    """
    在“隐形账本”上记录一笔【消耗】。
    """
    log = item_log_var.get()
    log["consumed"].append((item_name, quantity, bool(track_recent_flow)))

def log_item_stats(func):
    """在 finally 中写入经济日志，覆盖 matcher.finish() 中断处理器的情况。"""
    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        # 1. 设置上下文，这是“隐形账本”的开始
        token = item_log_var.set({"produced": [], "consumed": []})
        result = None # 初始化 result 变量
        operation_succeeded = False
        try:
            # 2. 正常执行原始函数（如/合成, /卖给商人 等）
            # 如果函数内部调用 matcher.finish()，会在此处抛出异常并中断
            result = await func(*args, **kwargs)
            operation_succeeded = True
        except FinishedException:
            # matcher.finish 表示玩法已按预期结束，不是事务失败。
            operation_succeeded = True
            raise
        finally:
            # 正常返回或抛出异常时，都记录本次统计。
            
            # 4. 从上下文中获取本次操作的“隐形账本”
            log = item_log_var.get()
            
            # 5. 聚合所有变更，将零散记录汇总
            item_changes = {}

            # 聚合产出
            for item_name, quantity, *flow_flags in log['produced']:
                if not isinstance(item_name, str) or not item_name: continue
                if item_name not in item_changes:
                    item_changes[item_name] = {
                        'produced': 0, 'consumed': 0,
                        'recent_produced': 0, 'recent_consumed': 0,
                    }
                item_changes[item_name]['produced'] += quantity
                if not flow_flags or flow_flags[0]:
                    item_changes[item_name]['recent_produced'] += quantity
                
            # 聚合消耗
            for item_name, quantity, *flow_flags in log['consumed']:
                if not isinstance(item_name, str) or not item_name: continue
                if item_name not in item_changes:
                    item_changes[item_name] = {
                        'produced': 0, 'consumed': 0,
                        'recent_produced': 0, 'recent_consumed': 0,
                    }
                item_changes[item_name]['consumed'] += quantity
                if not flow_flags or flow_flags[0]:
                    item_changes[item_name]['recent_consumed'] += quantity

            # 6. 如果有变更，则一次性、原子化地写入数据库
            if operation_succeeded and item_changes:
                db.increment_item_stats(item_changes)
                for item_name, changes in item_changes.items():
                    if changes['produced'] > 0:
                        print(f"[物品统计|写入成功] 产出: 【{item_name}】x {changes['produced']}")
                    if changes['consumed'] > 0:
                        print(f"[物品统计|写入成功] 消耗: 【{item_name}】x {changes['consumed']}")

            # 7. 重置上下文变量，为下一次指令做准备
            item_log_var.reset(token)
        
        # 返回原始函数的结果（虽然在 finish 的情况下这不会被执行，但保持函数签名完整性是好习惯）
        return result
        
    return wrapper

def get_total_bank_savings_for_group(group_id: str) -> int:
    """
    根据群号，计算该群所有历史互动成员的存款总和。
    这是多群排行榜系统的基石。
    """
    group_id = str(group_id)
    # 获取当前群的成员 ID。
    all_user_ids_in_group = get_all_interacted_users_in_group(group_id)
    
    if not all_user_ids_in_group:
        print(f"[银行系统] 群 {group_id} 没有任何历史互动成员，金库总额为 0。")
        return 0

    total_savings = 0
    # 遍历该群的每一个成员
    for user_id in all_user_ids_in_group:
        user_doc = get_user_by_id(str(user_id))
        if user_doc:
            bank_savings = user_doc.get('bank_savings', {})
            balance = bank_savings.get('balance', 0)
            total_savings += balance
            
    print(f"[银行系统] 已为群 {group_id} 计算出金库总资产为: {total_savings}")
    return total_savings


def get_or_set_leaderboard_data():
    """读取或创建全服金库排行，并同步配置中的群组。"""
    server_stats_table = db.table('server_stats')
    LeaderboardQuery = Query()
    
    data = server_stats_table.get(LeaderboardQuery.id == 'vault_leaderboard')
    
    # 数据初始化
    if not data:
        data = {
            "id": "vault_leaderboard",
            "manual_rank_setting": 3,
            "last_settlement_date": str(datetime.date.today() - datetime.timedelta(days=7)),
            "rewards": DEFAULT_LEADERBOARD_REWARDS,
            "fake_groups_data": {}
        }
        server_stats_table.insert(data)

    # 核心同步逻辑
    # 1. 以 config.py 中的 FAKE_GROUPS_CONFIG 为唯一标准
    config_codenames = {group['codename'] for group in FAKE_GROUPS_CONFIG}
    
    # 2. 获取数据库中已有的数据
    db_fake_groups = data.get('fake_groups_data', {})
    
    # 3. 创建一个新的、干净的数据字典
    synced_fake_groups = {}
    
    # 4. 遍历标准配置，从旧数据中迁移或初始化
    for codename in config_codenames:
        if codename in db_fake_groups:
            # 如果数据库里有，就继承它的数据
            synced_fake_groups[codename] = db_fake_groups[codename]
        else:
            # 初始化尚不存在的群组。
            synced_fake_groups[codename] = {"savings": 0, "last_change": 0}

    # 检查群组配置是否发生变化。
    if synced_fake_groups != db_fake_groups:
        data['fake_groups_data'] = synced_fake_groups
        server_stats_table.update(
            {'fake_groups_data': synced_fake_groups},
            LeaderboardQuery.id == 'vault_leaderboard'
        )
        print(f"[金库排行系统] 已自动将数据库中的虚拟世界列表与代码配置同步。")

    # 兼容性检查：确保rewards字段存在
    if 'rewards' not in data:
        data['rewards'] = DEFAULT_LEADERBOARD_REWARDS
        server_stats_table.update({'rewards': DEFAULT_LEADERBOARD_REWARDS}, LeaderboardQuery.id == 'vault_leaderboard')

    return data

async def apply_leaderboard_rewards(group_id: str, rank: int, bot: Bot):
    """
    增为指定群组的所有成员发放排行榜奖励。
    """
    leaderboard_data = get_or_set_leaderboard_data()
    rewards_config = leaderboard_data.get('rewards', {})
    
    if rank not in rewards_config:
        return None # 该排名没有奖励

    reward_info = rewards_config[rank]
    reward_type = reward_info.get("type")
    reward_content = reward_info.get("content")
    
    all_user_ids = get_all_interacted_users_in_group(group_id)
    if not all_user_ids:
        print(f"[金库排行系统] 群 {group_id} 没有任何互动用户，无法发放奖励。")
        return None

    awarded_count = 0
    if reward_type == 'fish':
        amount = int(reward_content)
        today = datetime.date.today()
        iso_year, iso_week, _ = today.isocalendar()
        settlement_key = f"vault_leaderboard:{group_id}:{iso_year}-W{iso_week:02d}:rank{rank}"
        awards = {str(user_id): amount for user_id in all_user_ids}
        if not settle_weekly_leaderboard_rewards(settlement_key, awards):
            print(f"[金库排行系统] 群 {group_id} 本周奖励已经结算，跳过重复执行。")
            return None
        awarded_count = len(awards)
    elif reward_type == 'item':
        # 道具排行奖励尚未启用，不能伪装成已经发放。
        return None
            
    print(f"[金库排行系统] 已为群 {group_id} 的 {awarded_count} 名成员发放了排名 {rank} 的奖励。")
    return reward_info

# ---
# 守护符文系统 - 全服数据管理
# ---

# 符文配置：定义了每个符文的名称、描述和升级成本
# 升级成本是一个列表，索引对应等级，值对应升到下一级所需的总充能。
RUNE_CONFIG = {
    "坚韧": {
        "name": "坚韧符文",
        "description": "（一块古朴的石质符文，刻着猫猫盾牌的图案，触摸时能感到一丝温暖。）\n“这是守护的符文，能在我们最危险的时候，保护大家最重要的宝藏！”",
        "upgrade_costs": [10000, 50000, 150000, 400000, 1000000] # 从1级升到6级的成本
    },
    "丰饶": {
        "name": "丰饶符文",
        "description": "（一枚闪烁着金色光芒的水晶符文，内部仿佛有小鱼干在游动。）\n“嘻嘻，这个我知道！是能让小鱼干变得更多、更美味的符文！胜利之后一定会有惊喜的！”",
        "upgrade_costs": [15000, 75000, 225000, 600000, 1500000]
    },
    "警示": {
        "name": "警示符文",
        "description": "（一片半透明的羽毛状符文，能敏锐地感知到时空的微小波动。）\n“这个符文很特别...是爷爷留下的。他说，当它足够明亮时，甚至能提前发现危险，让我们避开战斗...”",
        "upgrade_costs": [50000, 200000, 600000, 1500000, 4000000]
    }
}

def get_or_create_rune_data():
    """
    增获取或创建全服共享的符文数据。
    这些数据储存在一个独立的 'server_stats' 表中。
    """
    server_stats_table = db.table('server_stats')
    RuneQuery = Query()
    
    # 尝试获取名为 'guardian_runes' 的文档
    rune_data = server_stats_table.get(RuneQuery.id == 'guardian_runes')
    
    if rune_data:
        return rune_data

    # 如果不存在，则创建默认结构
    default_rune_data = {
        "id": "guardian_runes",
        "runes": {
            "坚韧": {"level": 0, "charge": 0},
            "丰饶": {"level": 0, "charge": 0},
            "警示": {"level": 0, "charge": 0}
        }
    }
    server_stats_table.insert(default_rune_data)
    return default_rune_data



# ---
# 裂隙溢出系统 - 全服数据管理
# ---
def get_or_set_rift_danger_data():
    """
    增获取或创建全服共享的裂隙危险等级数据。
    这些数据同样储存在 'server_stats' 表中，用于追踪世界状态。
    """
    # 获取用于存储全服数据的 'server_stats' 表。
    server_stats_table = db.table('server_stats')
    ServerQuery = Query()
    
    # 读取裂隙溢出状态文档。
    rift_danger_data = server_stats_table.get(ServerQuery.id == 'rift_overflow_status')
    
    # 如果找到了，就直接返回这份数据。
    if rift_danger_data:
        return rift_danger_data

    # 如果没找到（比如机器人第一次运行这个功能），就创建一个默认的、安全的数据结构。
    default_danger_data = {
        "id": "rift_overflow_status",  # 使用固定文档 ID 保存裂隙溢出状态。
        "danger_level": 0,             # 危险等级，从0开始，代表世界很和平。
        "last_increase_date": "1970-01-01", # 上次危险度增长的日期，用于每日任务判断。
        "last_explorer_id": None       # 记录上一位进入裂隙探索的英雄，说不定以后会有用！
    }
    # 将这份初始数据插入数据库，确保下次能直接获取。
    server_stats_table.insert(default_danger_data)
    print("[裂隙溢出系统] 已成功初始化全服危险等级数据库。")
    return default_danger_data

def get_or_set_world_boss_data():
    """
    增获取或创建全服共享的终焉巨兽数据。
    这些数据将储存在 'server_stats' 表中，用于追踪世界Boss的实时状态。
    """
    server_stats_table = db.table('server_stats')
    ServerQuery = Query()
    
    # 读取世界首领状态文档。
    boss_data = server_stats_table.get(ServerQuery.id == 'doomsday_beast_status')
    
    if boss_data:
        return boss_data

    # 如果不存在（比如首次运行此功能），则创建默认的“休眠”结构
    default_boss_data = {
        "id": "doomsday_beast_status",      # 唯一ID，便于查找
        "is_active": False,                 # 当前是否处于活动状态
        "name": "",                         # 巨兽的尊名
        "max_hp": 0,                        # 最大生命值
        "current_hp": 0,                    # 当前生命值
        "spawn_time": 0.0,                  # 降临时间戳
        "despawn_time": 0.0,                # 消失时间戳
        "participants": {},                 # 记录所有参与者 {user_id: {"name": "xxx", "damage": yyy}}
        "last_announcement_hp_milestone": 1.0, # 用于记录上次血量播报的百分比，避免刷屏
    }
    server_stats_table.insert(default_boss_data)
    print("[世界Boss系统] 已成功初始化终焉巨兽数据库。")
    return default_boss_data

def get_or_set_reward_claim_data():
    """
    增获取或创建全服共享的世界Boss奖励待领取数据。
    """
    server_stats_table = db.table('server_stats')
    ServerQuery = Query()
    
    claim_data = server_stats_table.get(ServerQuery.id == 'world_boss_rewards_to_claim')
    
    if claim_data:
        return claim_data

    # 如果不存在，则创建默认结构
    default_claim_data = {
        "id": "world_boss_rewards_to_claim",
        "is_active": False, # 当前是否有奖励可以领取
        "boss_name": "",    # 本次奖励对应的Boss名
        # 奖励库存，结构为: { "用户ID": {"package": [奖励包], "summary_text": "奖励文本", "claimed": False} }
        "rewards": {}, 
    }
    server_stats_table.insert(default_claim_data)
    print("[世界Boss系统] 已成功初始化奖励待领取数据库。")
    return default_claim_data


def get_or_set_global_flags():
    """
    增获取或创建全服共享的全局标记文档。
    该文档用于存储一次性的、全服范围的状态，例如“第一个契约奖励是否已被领取”。
    """
    server_stats_table = db.table('server_stats')
    ServerQuery = Query()
    
    # 尝试获取 'global_flags' 文档
    flags_data = server_stats_table.get(ServerQuery.id == 'global_flags')
    
    if flags_data:
        # 确保旧的文档也包含新字段
        if 'first_contract_claimed' not in flags_data:
            flags_data['first_contract_claimed'] = False
            server_stats_table.update({'first_contract_claimed': False}, ServerQuery.id == 'global_flags')
        return flags_data

    # 如果不存在，则创建默认结构
    default_flags_data = {
        "id": "global_flags",
        "first_contract_claimed": False, # 第一个契约奖励是否已被领取
    }
    server_stats_table.insert(default_flags_data)
    print("[全局标记系统] 已成功初始化全服状态标记数据库。")
    return default_flags_data

def claim_first_contract_bonus_status() -> bool:
    """
    增检查并声明“首位契约者”奖励资格。
    这是一个原子操作：如果奖励从未被领取，此函数会将其标记为“已领取”并返回 True。
    如果已被领取，则直接返回 False。
    :return: bool, True 代表调用者是第一位，且状态已被更新；False 代表不是第一位。
    """
    if claim_global_flag('first_contract_claimed'):
        print("[全局标记系统] “首位契约者”奖励已被玩家领取！该奖励将不再触发。")
        return True
    return False


def claim_insight_special_first_blood() -> bool:
    """增声明全服首个触发看破隐藏机制的奖励"""
    if claim_global_flag('first_insight_special_claimed'):
        print("[全局标记系统] “首位看破特殊机制”奖励已被领取！")
        return True
    return False

def claim_mimic_coin_first_blood() -> bool:
    """增声明全服首个看破宝箱怪夺取金币的奖励"""
    if claim_global_flag('first_mimic_coin_claimed'):
        print("[全局标记系统] “首位看破宝箱怪”奖励已被领取！")
        return True
    return False

def claim_collector_insight_first_blood() -> bool:
    """增声明全服首个看破收藏家机制的奖励"""
    if claim_global_flag('first_collector_insight_claimed'):
        print("[全局标记系统] “首位反将收藏家一军”奖励已被领取！")
        return True
    return False

def claim_doppelganger_insight_first_blood() -> bool:
    """增声明全服首个看破二重身机制的奖励"""
    if claim_global_flag('first_doppelganger_insight_claimed'):
        print("[全局标记系统] “首位击碎虚妄镜像”奖励已被领取！")
        return True
    return False


def consume_item_durability(user_data: dict, item_name: str) -> (dict, str):
    """处理永久道具的耐久消耗与损坏，返回更新后的玩家数据和通知文本；未损坏时通知为空。"""
    if item_name not in ITEM_MAX_DURABILITY:
        return user_data, ""

    durability_data = user_data.get('item_durability', {})
    max_durability = ITEM_MAX_DURABILITY[item_name]

    # 如果是第一次使用，初始化其耐久度
    current_durability = durability_data.get(item_name, max_durability)
    
    # 消耗1点耐久度
    current_durability -= 1
    durability_data[item_name] = current_durability

    message = ""
    if current_durability <= 0:
        # 道具损坏！
        broken_item_name = f"[损坏的]{item_name}"
        inventory = user_data.get('inventory', [])
        
        # 从背包移除原道具并添加损坏版本
        if item_name in inventory:
            inventory.remove(item_name)
            inventory.append(broken_item_name)
            user_data['inventory'] = inventory

        # 从耐久度记录中移除
        durability_data.pop(item_name, None)
        
        message = f"“啪嚓！”一声脆响，你手中的【{item_name}】出现了无法修复的裂痕...它已经损坏，失去了原有的效果！"
        print(f"[耐久度系统] 玩家 {user_data['id']} 的 {item_name} 已损坏。")

    user_data['item_durability'] = durability_data
    return user_data, message


# 梦境温室天气系统 - 全服数据管理
# ---
def get_or_set_greenhouse_weather_data():
    """
    增获取或创建全服共享的梦境温室天气数据。
    """
    server_stats_table = db.table('server_stats')
    ServerQuery = Query()
    
    weather_data = server_stats_table.get(ServerQuery.id == 'greenhouse_weather')
    
    if weather_data:
        return weather_data

    # 如果不存在，则创建默认结构
    default_weather_data = {
        "id": "greenhouse_weather",
        "current_weather": "晴朗",       # 当前天气
        "last_update_date": "1970-01-01" # 上次更新日期
    }
    server_stats_table.insert(default_weather_data)
    print("[梦境温室天气系统] 已成功初始化全服天气数据库。")
    return default_weather_data



import asyncio
from collections import defaultdict

# 玩家级全局锁字典
player_locks = defaultdict(asyncio.Lock)
