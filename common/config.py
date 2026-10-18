from common.local_settings import get_setting, get_json_setting
import datetime  
import nonebot 
import json
import time 
import threading
import re
from .server_state import ServerStateRepository
from .mood_policy import active_mood_lock, mood_change_allowed

# 主人的QQ号，必须是字符串
MASTER_ID = get_setting("NIANNIAN_MASTER_ID")
# 主人的昵称，用于AI识别
MASTER_NAMES = get_json_setting("NIANNIAN_MASTER_NAMES", [])

# 交易所核心设定
MARKET_TAX_RATE = 0.05  # 5%的交易税
CONSIGNMENT_TAX_RATE = 0.15 # 宝物寄售税率15%

# 机器人全局状态
DEFAULT_BOT_STATE = {
    "current_mood": "平静",
    "reply_frequency": "low",
    "is_sleeping": False,
    "sleep_end_time": None,
    "is_in_temp_mood": False,
    "temp_mood_end_time": 0.0,
    "mood_lock_value": "",
    "mood_lock_until": 0.0,
    "mood_lock_reason": "",
    "niannian_piggy_bank": 0,
    "fishing_contests": {},
    "daily_bounty": {
        "fish_name": None,
        "reward": 0,
        "winner_id": None,
        "announced": False
    },
    "mysterious_trader": {
        "is_active": False,
        "end_time": None, # 未设置时间时使用 None，便于序列化。
        "wants": {},
        "trader_spawn_pity_counter": 0,
        "treasury_balance": 200000,
        "treasury_last_refill_at": 0.0,
    },
    "astral_traveler": {
        "is_active": False,
        "end_time": None, # 尚未设置。
        "sells": {},
        "spawn_pity_counter": 0,
        "sells_snapshot": {},
    },
    "yami_klepto_cat": {
        "is_active": False,
        "end_time": None, # 尚未设置。
        "pity_counter": 0
    },
    "wanted_list": {},
    "active_global_event": {
        "event_id": None,
        "trigger_time": 0.0,
        "responder_id": None,
        "is_rigged": False  # 用于标记当前事件是否为暗箱操作
    },
    "user_feedback": {},
    "active_work_buff_event": None,
    "daily_fatigue": 0
}

REPLY_FREQUENCY_PROFILES = {
    # low 完整保留改动前的线上参数。
    "low": {
        "at_reply_bonus": 0.0,
        "engaged_message_count": 10,
        "engaged_chance": 0.20,
        "idle_message_count": 18,
        "idle_chance": 0.10,
        "sniff_cooldown": 600,
        "engagement_seconds": 180,
    },
    "medium": {
        "at_reply_bonus": 0.15,
        "engaged_message_count": 7,
        "engaged_chance": 0.28,
        "idle_message_count": 13,
        "idle_chance": 0.15,
        "sniff_cooldown": 450,
        "engagement_seconds": 240,
    },
    "high": {
        "at_reply_bonus": 0.30,
        "engaged_message_count": 4,
        "engaged_chance": 0.40,
        "idle_message_count": 8,
        "idle_chance": 0.24,
        "sniff_cooldown": 300,
        "engagement_seconds": 300,
    },
}

_state_repository = ServerStateRepository('userdata_v5.db')
_runtime_state_id = 'bot_runtime_state'


# 全局自动序列化/反序列化拦截器
_save_lock = threading.Lock()
# 严格匹配 ISO 8601 时间格式，防止误伤普通字符串
_ISO_DATE_REGEX = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$')

class DateTimeEncoder(json.JSONEncoder):
    """保存时：自动将深层嵌套的 datetime 转换为字符串，防止序列化崩溃"""
    def default(self, obj):
        if isinstance(obj, (datetime.datetime, datetime.date)):
            return obj.isoformat()
        return super().default(obj)

def datetime_decoder(dct):
    """读取时：无感知扫描字典，将符合规范的时间字符串原地还原为 datetime 对象"""
    for k, v in dct.items():
        if isinstance(v, str) and _ISO_DATE_REGEX.match(v):
            try:
                dct[k] = datetime.datetime.fromisoformat(v)
            except ValueError:
                pass
    return dct
# ---


# 3. 创建加载函数
def load_bot_state() -> dict:
    """从 SQLite 读取运行状态。"""
    state_data = _state_repository.get(_runtime_state_id)
    if not state_data:
        state_data = DEFAULT_BOT_STATE.copy()
    for key, value in DEFAULT_BOT_STATE.items():
        state_data.setdefault(key, value)
    _state_repository.replace(_runtime_state_id, state_data)
    return state_data


# 全局锁，防止并发写入文件
_save_lock = threading.Lock()
# ---

# 4. 创建保存函数
def save_bot_state():
    """将完整运行状态保存到 SQLite。"""
    with _save_lock:
        _state_repository.replace(_runtime_state_id, dict(bot_state))


def get_reply_frequency_profile() -> dict:
    """返回所选提及回复和主动回复配置的副本。"""
    level = str(bot_state.get("reply_frequency", "low")).lower()
    if level not in REPLY_FREQUENCY_PROFILES:
        level = "low"
    return dict(REPLY_FREQUENCY_PROFILES[level])

# 嵌套状态也必须在修改发生时持久化。普通 dict/list 无法感知
# ``state["event"]["active"] = False`` 这类修改，因此使用轻量跟踪容器。
def _track_state_value(value, changed):
    if isinstance(value, _TrackedDict) or isinstance(value, _TrackedList):
        return value
    if isinstance(value, dict):
        return _TrackedDict(value, changed)
    if isinstance(value, list):
        return _TrackedList(value, changed)
    return value


class _TrackedDict(dict):
    def __init__(self, value, changed):
        self._changed = changed
        super().__init__((key, _track_state_value(child, changed)) for key, child in value.items())

    def __setitem__(self, key, value):
        super().__setitem__(key, _track_state_value(value, self._changed))
        self._changed()

    def __delitem__(self, key):
        super().__delitem__(key)
        self._changed()

    def clear(self):
        super().clear()
        self._changed()

    def pop(self, key, *default):
        result = super().pop(key, *default)
        self._changed()
        return result

    def popitem(self):
        result = super().popitem()
        self._changed()
        return result

    def setdefault(self, key, default=None):
        if key in self:
            return self[key]
        self[key] = default
        return self[key]

    def update(self, *args, **kwargs):
        values = dict(*args, **kwargs)
        for key, value in values.items():
            super().__setitem__(key, _track_state_value(value, self._changed))
        if values:
            self._changed()


class _TrackedList(list):
    def __init__(self, value, changed):
        self._changed = changed
        super().__init__(_track_state_value(child, changed) for child in value)

    def __setitem__(self, key, value):
        if isinstance(key, slice):
            value = [_track_state_value(child, self._changed) for child in value]
        else:
            value = _track_state_value(value, self._changed)
        super().__setitem__(key, value)
        self._changed()

    def __delitem__(self, key):
        super().__delitem__(key)
        self._changed()

    def append(self, value):
        super().append(_track_state_value(value, self._changed))
        self._changed()

    def extend(self, values):
        super().extend(_track_state_value(value, self._changed) for value in values)
        self._changed()

    def insert(self, index, value):
        super().insert(index, _track_state_value(value, self._changed))
        self._changed()

    def pop(self, index=-1):
        result = super().pop(index)
        self._changed()
        return result

    def remove(self, value):
        super().remove(value)
        self._changed()

    def clear(self):
        super().clear()
        self._changed()

    def reverse(self):
        super().reverse()
        self._changed()

    def sort(self, *args, **kwargs):
        super().sort(*args, **kwargs)
        self._changed()


# 状态字典底层劫持器
class BotStateVaultWrapper(dict):
    """
    底层字典劫持器：
    拦截对小金库资产的读写，重定向至独立 SQLite 仓库。
    config 不再反向导入 data_manager，避免循环依赖和双写。
    """
    # 拦截初始化，物理剔除底层字典中的金库字段】
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        super().pop("niannian_piggy_bank", None)
        super().pop("niannian_piggy_bank_sources", None)
        for key, value in list(super().items()):
            super().__setitem__(key, _track_state_value(value, self._persist_runtime_state))

    _repository = _state_repository
    _state_id = 'niannian_vault_core'

    def _get_from_db(self, key, default):
        try:
            doc = self._repository.get(self._state_id)
            if doc and key in doc:
                return doc[key]
            return default
        except Exception as e:
            print(f"[状态拦截器|读取警告] 数据库读取 {key} 失败，将返回默认值: {e}")
            return default

    def _sync_to_db(self, key, value):
        try:
            self._repository.set_field(self._state_id, key, value)
                
        except Exception as e:
            print(f"[状态拦截器|写入警告] 写入 {key} 失败: {e}")

    def _persist_runtime_state(self):
        self._repository.replace(_runtime_state_id, dict(self))

    def __getitem__(self, key):
        if key == "niannian_piggy_bank":
            return self._get_from_db(key, 0)
        if key == "niannian_piggy_bank_sources":
            return self._get_from_db(key, {})
        return super().__getitem__(key)

    def __setitem__(self, key, value):
        if key in ("niannian_piggy_bank", "niannian_piggy_bank_sources"):
            self._sync_to_db(key, value)
        else:
            if key == "current_mood" and not mood_change_allowed(self, str(value)):
                lock = active_mood_lock(self)
                print(
                    f"[心情锁] 拒绝将【{lock['mood']}】改为【{value}】："
                    f"{lock['reason']}尚未结束。"
                )
                return
            super().__setitem__(key, _track_state_value(value, self._persist_runtime_state))
            # 顶层字段变化后立即持久化，使状态能够在进程异常退出后恢复。
            # 关闭钩子只负责最后一次同步。
            
            self._repository.set_field(_runtime_state_id, key, value)

    def get(self, key, default=None):
        if key == "niannian_piggy_bank":
            return self._get_from_db(key, default if default is not None else 0)
        if key == "niannian_piggy_bank_sources":
            return self._get_from_db(key, default if default is not None else {})
        return super().get(key, default)

    def __delitem__(self, key):
        if key in ("niannian_piggy_bank", "niannian_piggy_bank_sources"):
            raise KeyError("vault fields cannot be deleted through runtime state")
        super().__delitem__(key)
        self._repository.delete_field(_runtime_state_id, key)

    def pop(self, key, *default):
        if key in ("niannian_piggy_bank", "niannian_piggy_bank_sources"):
            if default:
                return self.get(key, default[0])
            raise KeyError("vault fields cannot be removed through runtime state")
        if key not in self:
            if default:
                return default[0]
            raise KeyError(key)
        value = super().pop(key)
        self._repository.delete_field(_runtime_state_id, key)
        return value

# 5. 使用加载函数初始化 bot_state
_raw_state = load_bot_state()
bot_state = BotStateVaultWrapper(_raw_state)


def refresh_bot_state_cache() -> dict:
    """跨模块事务提交后，刷新进程内的运行状态。"""
    fresh = _state_repository.get(_runtime_state_id) or DEFAULT_BOT_STATE.copy()
    fresh.pop("niannian_piggy_bank", None)
    fresh.pop("niannian_piggy_bank_sources", None)
    dict.clear(bot_state)
    for key, value in fresh.items():
        dict.__setitem__(bot_state, key, _track_state_value(value, bot_state._persist_runtime_state))
    return dict(bot_state)


def adjust_niannian_vault(delta: int, source: str | dict[str, int], metadata: dict | None = None) -> int:
    """在同一事务中更新小金库余额、来源统计和流水。业务操作通过此接口结算，避免分别写入两个小金库状态字段。"""
    state = _state_repository.adjust_vault(int(delta), source, metadata)
    return int(state["niannian_piggy_bank"])


def purchase_niannian_life_item(**purchase) -> dict:
    """在同一事务中提交年年的自主购买及长期记忆。"""
    return _state_repository.purchase_life_item(**purchase)


def get_niannian_life_summary(limit: int = 8) -> dict:
    """读取年年持有的物品和近期消费记录。"""
    return _state_repository.get_life_summary(limit)


def get_niannian_life_catalog() -> list[dict]:
    """读取 SQLite 中的自主生活商品目录。"""
    return _state_repository.get_life_catalog()


def register_niannian_life_item(**item) -> dict:
    """保存经过校验的 AI 发现物品。"""
    return _state_repository.register_life_catalog_item(**item)


def record_niannian_save_decision(**decision) -> None:
    """记录年年在本次生活时段中选择存钱。"""
    _state_repository.record_life_save_decision(**decision)


def advance_niannian_pets(**options) -> dict:
    """推进所有存活宠物的状态，返回需要保留的生活事件。"""
    return _state_repository.advance_pet_lifecycle(**options)


def interact_niannian_pet(**interaction) -> dict:
    """将一次玩家互动写入年年的宠物状态。"""
    return _state_repository.interact_with_pet(**interaction)


def treat_niannian_pet(**treatment) -> dict:
    """消耗药品并结算一次宠物治疗。"""
    return _state_repository.treat_pet(**treatment)


def train_niannian_pet(**training) -> dict:
    """记录玩家当天对宠物技能训练的贡献。"""
    return _state_repository.train_pet(**training)


def send_niannian_pet_expedition(**expedition) -> dict:
    """结算每周宠物远足奖励。"""
    return _state_repository.send_pet_expedition(**expedition)


def rescue_niannian_home_stray(**rescue) -> dict:
    """将家园救助事件接入年年的宠物生命周期。"""
    return _state_repository.rescue_home_stray(**rescue)

# 6. 注册生命周期钩子
driver = nonebot.get_driver()


@driver.on_shutdown
async def on_shutdown():
    """机器人关闭时，执行保存操作。"""
    save_bot_state()



# 其他全局设置
# 心情列表
MOODS = ["开心", "平静", "困倦", "烦躁", "好奇", "伤感", "得意", "慵懒", "不安", "嫉妒", "愤怒", "撒娇", "满足", "期待"]

# 广播群组
GROUPS_FOR_BROADCAST = get_json_setting("NIANNIAN_BROADCAST_GROUPS", [])

# 全局互动追踪器
# 用于记录最近一次与机器人进行有效互动的用户，供日记等功能使用
# 结构: {'user_id': str, 'user_name': str, 'timestamp': float}
interaction_tracker = {
    'user_id': None,
    'user_name': None,
    'timestamp': 0,
    'type': None  # 记录最近互动类型，如 signin、cooking、chat。
}

RELATIONSHIP_TIERS = {
    # 负好感度区域
    "绝对拉黑": {"min": -99999, "max": -3000, "title": "咬碎你的小饼干！"},
    "炸毛警告": {"min": -2999, "max": -800, "title": "最讨厌的家伙"},
    "超记仇状态": {"min": -799, "max": -300, "title": "十包小鱼干都哄不好的那种"},
    "警惕与哈气": {"min": -299, "max": -50, "title": "莫挨老娘！"},
    "有点生气": {"min": -49, "max": -1, "title": "笨蛋讨厌鬼"},
    
    # 中立及普通好感度区域
    "暗中观察": {"min": 0, "max": 99, "title": "陌生的两脚兽"}, 
    "看在食物的份上": {"min": 100, "max": 299, "title": "优质饭票"}, 
    "勉强让你顺毛": {"min": 300, "max": 499, "title": "见习铲屎官"},

    # 友好与信赖（逐步加深羁绊）
    "允许触碰耳朵": {"min": 500, "max": 799,    "title": "专属小鱼干特供员"},
    "划入领地": {"min": 800, "max": 1000,   "title": "年年罩着的人"},
    "放下防备": {"min": 1001, "max": 1225, "title": "允许你听呼噜声"},
    "贴贴依赖": {"min": 1226, "max": 1500, "title": "我的专属靠枕"}, 

# 高好感度关系阶段
    "不再害怕的避风港": {"min": 1501, "max": 1800, "title": "年年最后的底牌"},
    "命定之选": {"min": 1801, "max": 2500,   "title": "最最喜欢的你"},
    "无条件偏爱": {"min": 2501, "max": 3500, "title": "我的专属例外"},
    "绝对占有": {"min": 3501, "max": 5000,  "title": "盖过猫爪印的私有物"},
    "永不分离的约定": {"min": 5001, "max": 99999, "title": "说好了，再也不会丢下我"}
}


REAL_GROUPS_CONFIG = get_json_setting("NIANNIAN_REAL_GROUPS", [])



# 用于排行榜模拟的虚拟群组。
FAKE_GROUPS_CONFIG = [
    # 虚拟群组的增长模式。
    # 1. 稳定增长型: 像现实中的大服，用户基数大，总资产稳定缓慢增长。
    {"codename": "天空之城", "description": "一座漂浮在云端的猫咪都市，据说那里的居民从不为钱发愁。", "archetype": "stable_growth", "base_rate": 0.0015}, # 每小时约增长0.15%

    # 2. 激进投资型: 波动较大，可能突然暴涨（投资成功）或小幅下跌（投资失败）。
    {"codename": "深渊之眼", "description": "一个被时空管理局标记为“不可接触”的世界，其财富的来源和目的都是未解之谜...", "archetype": "aggressive_investor", "base_rate": -0.0002}, # 甚至可能是负增长，但偶尔会暴涨
    {"codename": "潮汐王座", "description": "一个由海洋猫族统治的水下王国，据说那里的居民骑着鲨鱼。", "archetype": "aggressive_investor", "base_rate": 0.0005},

    # 3. 咸鱼养老型: 变化非常微小，几乎停滞，偶尔有玩家上线才会动一下。
    {"codename": "永恒焦土", "description": "在核冬天后崛起的废土朋克猫咪要塞，每一条鱼干都来之不易。", "archetype": "stagnant", "base_rate": 0.00005},

    # 4. 黑马追赶型: 前期较弱，但增长率更高，有追赶的潜力。
    {"codename": "幻想剧场", "description": "充满了戏剧与欢笑的不夜城，财富是他们上演华丽剧目的门票。", "archetype": "dark_horse", "base_rate": 0.0025}, # 增长率最高

    # 从真实群组退役的老群
    # 5. 高基数增长型：较小的增长率也会产生较大的资产增量。
    {"codename": "初心之屿", "description": "一切开始的地方，曾经充满无限可能，现在作为传说的平行世界继续运转。", "archetype": "stable_growth", "base_rate": 0.0018}, # 0.18%的小幅压制

    # 6. 老牌活跃型 (曾经的二群): 较高的投资波动潜力，大起大落。
    {"codename": "群星港湾", "description": "银河系最繁忙的贸易中转站，无数文明的财富依然在这里交汇。", "archetype": "aggressive_investor", "base_rate": 0.0012}
]

# 每周排行榜的默认奖励设置
# 类型可以是 'fish' (小鱼干) 或 'item' (道具)
DEFAULT_LEADERBOARD_REWARDS = {
    1: {"type": "fish", "content": "3000"},
    2: {"type": "fish", "content": "2000"},
    3: {"type": "fish", "content": "1000"}
}



def normalize_item_name(raw_name: str) -> str:
    """规范化玩家输入的物品名称，只转换输入格式，不改变存储结构。"""
    if not raw_name or not isinstance(raw_name, str):
        return raw_name
        
    clean_name = raw_name.strip()
    
    # 显式别名映射表（最安全，宁可少转，绝不误转）
    ALIAS_MAP = {
        "真猫神的祝福": "真·猫神的祝福",
        "真 猫神的祝福": "真·猫神的祝福",
        "真.猫神的祝福": "真·猫神的祝福",
        "真猫神祝福": "真·猫神的祝福",
        "真 猫神祝福": "真·猫神的祝福"
    }
    
    # 1. 尝试直接匹配全称
    if clean_name in ALIAS_MAP:
        return ALIAS_MAP[clean_name]
        
    # 2. 尝试无视内部空格进行匹配（处理玩家手滑敲了多个空格的情况）
    no_space_name = clean_name.replace(" ", "")
    if no_space_name in ALIAS_MAP:
        return ALIAS_MAP[no_space_name]
        
    # 3. 如果没命中任何别名，原样返回，交由原有逻辑处理
    return clean_name
