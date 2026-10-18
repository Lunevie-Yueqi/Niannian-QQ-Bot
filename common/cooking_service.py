"""烹饪指令使用的事务服务。仓储层负责 SQLite 读写，服务层负责玩法判定并返回结构化结果，玩家文案保留在 plugins/cooking.py 中。"""
from __future__ import annotations

import copy
import datetime
import hashlib
import json
import math
import time
from collections import Counter
from typing import Any, Iterable, Mapping

from .sqlite_store import SQLiteStore


DAILY_KITCHEN_ENERGY = 100
DAILY_COOKING_FAVOR_CAP = 300
MASTERY_STAR_THRESHOLDS = (3, 10, 25, 50, 100)


class CookingError(ValueError):
    pass


class CookingLimitReached(CookingError):
    pass


class InsufficientCookingIngredients(CookingError):
    def __init__(self, missing: Mapping[str, int]):
        self.missing = dict(missing)
        super().__init__("insufficient cooking ingredients")


class DuplicateCookingSettlement(CookingError):
    pass


class CookingRecipeLocked(CookingError):
    pass


class CookingSkillTooLow(CookingError):
    pass


class PantryCapacityExceeded(CookingError):
    pass


def _stars_for_xp(xp: int) -> int:
    return sum(int(xp) >= threshold for threshold in MASTERY_STAR_THRESHOLDS)


def kitchen_energy_cost(skill_required: int) -> int:
    """根据菜谱难度计算单次费用，以 5 为单位。"""

    required = max(0, int(skill_required))
    if required <= 15:
        return 10
    if required <= 39:
        return 15
    if required <= 69:
        return 25
    if required <= 99:
        return 35
    if required <= 139:
        return 45
    if required <= 179:
        return 55
    if required <= 219:
        return 65
    if required <= 249:
        return 75
    return 80


class CookingRepository:
    def __init__(self, store: SQLiteStore):
        self.store = store

    @property
    def connection(self):
        return self.store.connection

    def _ensure_profile(self, user_id: str) -> None:
        self.connection.execute(
            "INSERT OR IGNORE INTO cooking_profiles(user_id) VALUES (?)",
            (str(user_id),),
        )

    @staticmethod
    def _energy_spent(profile: Mapping[str, Any], today: str) -> int:
        if str(profile.get("daily_energy_date", "")) != str(today):
            return 0
        return max(0, int(profile.get("daily_energy_spent", 0) or 0))

    @staticmethod
    def _energy_after(
        profile: Mapping[str, Any], today: str, energy_cost: int,
    ) -> tuple[int, int, int]:
        cost = max(1, int(energy_cost))
        before = CookingRepository._energy_spent(profile, today)
        after = before + cost
        if after > DAILY_KITCHEN_ENERGY:
            raise CookingLimitReached("insufficient kitchen energy")
        completion_page = int(
            after == DAILY_KITCHEN_ENERGY
            and str(profile.get("daily_completion_page_date", "")) != str(today)
        )
        return before, after, completion_page

    def _read_attribute(self, user_id: str, key: str, default: Any) -> Any:
        row = self.connection.execute(
            "SELECT value FROM user_attributes WHERE user_id=? AND attribute_key=?",
            (str(user_id), str(key)),
        ).fetchone()
        if row is None:
            return copy.deepcopy(default)
        try:
            return json.loads(row[0])
        except (TypeError, ValueError):
            return copy.deepcopy(default)

    def _write_attribute(self, user_id: str, key: str, value: Any) -> None:
        self.store._set_attribute_in_transaction(str(user_id), str(key), value)

    def _replace_inventory(self, user_id: str, inventory: Iterable[str]) -> None:
        values = list(inventory)
        self.connection.execute(
            "DELETE FROM user_inventory WHERE user_id=?", (str(user_id),)
        )
        self.connection.executemany(
            "INSERT INTO user_inventory(user_id,position,item_name) VALUES (?,?,?)",
            [(str(user_id), index, item) for index, item in enumerate(values)],
        )

    def _replace_buffs(self, user_id: str, buffs: list[dict[str, Any]]) -> None:
        self.connection.execute(
            "INSERT OR IGNORE INTO user_buff_state(user_id,revision) VALUES (?,0)",
            (str(user_id),),
        )
        self.store._replace_rows(str(user_id), buffs)
        self.connection.execute(
            "UPDATE user_buff_state SET revision=revision+1 WHERE user_id=?",
            (str(user_id),),
        )

    def _record_cooking_asset(
        self,
        user_id: str,
        asset_name: str,
        delta: int,
        balance_after: int,
        reason: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        if not int(delta):
            return
        self.connection.execute(
            "INSERT INTO asset_ledger"
            "(user_id,asset_type,delta,balance_after,reason,metadata) "
            "VALUES (?,?,?,?,?,?)",
            (
                str(user_id),
                f"cooking:{asset_name}",
                int(delta),
                int(balance_after),
                str(reason),
                json.dumps(dict(metadata or {}), ensure_ascii=False),
            ),
        )

    def _consume_angel_protection(self, user_id: str) -> tuple[bool, int]:
        buffs = [copy.deepcopy(dict(buff)) for buff in self.store.get_buffs(user_id)]
        for buff in buffs:
            if (
                buff.get("effect_id") == "angel_protection"
                and int(buff.get("prevent_fail", 0)) > 0
            ):
                buff["prevent_fail"] = int(buff["prevent_fail"]) - 1
                remaining = int(buff["prevent_fail"])
                if remaining <= 0:
                    buffs.remove(buff)
                self._replace_buffs(user_id, buffs)
                return True, max(0, remaining)
        return False, 0

    def _pop_saved_dish_payload(
        self, user_id: str, recipe_name: str,
    ) -> dict[str, Any]:
        """在事务中取出最早保存的一份料理及其详细数据。旧料理没有详情记录时返回空数据，由调用方使用菜谱的基础好感度。"""

        row = self.connection.execute(
            "SELECT dish_id,reward_payload FROM cooking_saved_dishes "
            "WHERE user_id=? AND recipe_name=? ORDER BY dish_id LIMIT 1",
            (str(user_id), str(recipe_name)),
        ).fetchone()
        if row is None:
            return {}
        self.connection.execute(
            "DELETE FROM cooking_saved_dishes WHERE dish_id=?", (int(row[0]),)
        )
        try:
            payload = json.loads(row[1] or "{}")
        except (TypeError, ValueError):
            return {}
        return dict(payload) if isinstance(payload, dict) else {}

    def get_profile(self, user_id: str) -> dict[str, Any]:
        with self.store._lock, self.connection:
            self._ensure_profile(str(user_id))
            row = self.connection.execute(
                "SELECT * FROM cooking_profiles WHERE user_id=?", (str(user_id),)
            ).fetchone()
        return dict(row)

    def pantry_capacity(self, user_id: str) -> int:
        profile = self.get_profile(user_id)
        return 60 + int(profile["furniture_tier"]) * 20

    def get_pantry_counts(self, user_id: str) -> dict[str, int]:
        with self.store._lock:
            rows = self.connection.execute(
                "SELECT item_name,quantity FROM cooking_pantry "
                "WHERE user_id=? ORDER BY item_name",
                (str(user_id),),
            ).fetchall()
        return {str(row[0]): int(row[1]) for row in rows}

    def get_pantry(self, user_id: str) -> list[str]:
        counts = self.get_pantry_counts(user_id)
        return [
            item_name
            for item_name, quantity in counts.items()
            for _ in range(quantity)
        ]

    def deposit_ingredient(
        self, user_id: str, item_name: str, quantity: int,
        allowed_items: Iterable[str],
    ) -> dict[str, Any]:
        user_id, item_name, quantity = str(user_id), str(item_name), int(quantity)
        if item_name not in {str(item) for item in allowed_items} or quantity <= 0:
            raise CookingError("invalid pantry deposit")
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                self._ensure_profile(user_id)
                inventory = self.store.get_inventory(user_id)
                if inventory.count(item_name) < quantity:
                    raise InsufficientCookingIngredients({item_name: quantity - inventory.count(item_name)})
                profile = self.connection.execute(
                    "SELECT furniture_tier FROM cooking_profiles WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                capacity = 60 + int(profile[0]) * 20
                used = int(self.connection.execute(
                    "SELECT COALESCE(SUM(quantity),0) FROM cooking_pantry WHERE user_id=?",
                    (user_id,),
                ).fetchone()[0])
                if used + quantity > capacity:
                    raise PantryCapacityExceeded("pantry capacity exceeded")
                for _ in range(quantity):
                    inventory.remove(item_name)
                self._replace_inventory(user_id, inventory)
                self.connection.execute(
                    "INSERT INTO cooking_pantry(user_id,item_name,quantity) VALUES (?,?,?) "
                    "ON CONFLICT(user_id,item_name) DO UPDATE SET "
                    "quantity=cooking_pantry.quantity+excluded.quantity",
                    (user_id, item_name, quantity),
                )
                self.connection.commit()
                return {"item_name": item_name, "quantity": quantity,
                        "used": used + quantity, "capacity": capacity}
            except Exception:
                self.connection.rollback()
                raise

    def withdraw_ingredient(
        self, user_id: str, item_name: str, quantity: int,
    ) -> dict[str, Any]:
        user_id, item_name, quantity = str(user_id), str(item_name), int(quantity)
        if quantity <= 0:
            raise CookingError("invalid pantry withdrawal")
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.connection.execute(
                    "SELECT quantity FROM cooking_pantry WHERE user_id=? AND item_name=?",
                    (user_id, item_name),
                ).fetchone()
                available = int(row[0]) if row else 0
                if available < quantity:
                    raise InsufficientCookingIngredients({item_name: quantity - available})
                remaining = available - quantity
                if remaining:
                    self.connection.execute(
                        "UPDATE cooking_pantry SET quantity=? "
                        "WHERE user_id=? AND item_name=?",
                        (remaining, user_id, item_name),
                    )
                else:
                    self.connection.execute(
                        "DELETE FROM cooking_pantry WHERE user_id=? AND item_name=?",
                        (user_id, item_name),
                    )
                inventory = self.store.get_inventory(user_id)
                inventory.extend([item_name] * quantity)
                self._replace_inventory(user_id, inventory)
                self.connection.commit()
                return {"item_name": item_name, "quantity": quantity, "remaining": remaining}
            except Exception:
                self.connection.rollback()
                raise

    def get_mastery(self, user_id: str, recipe_name: str | None = None):
        with self.store._lock:
            if recipe_name is not None:
                row = self.connection.execute(
                    "SELECT * FROM cooking_recipe_mastery "
                    "WHERE user_id=? AND recipe_name=?",
                    (str(user_id), str(recipe_name)),
                ).fetchone()
                return dict(row) if row else {
                    "user_id": str(user_id), "recipe_name": str(recipe_name),
                    "times_cooked": 0, "mastery_xp": 0, "stars": 0,
                }
            rows = self.connection.execute(
                "SELECT * FROM cooking_recipe_mastery WHERE user_id=? "
                "ORDER BY stars DESC,mastery_xp DESC,recipe_name",
                (str(user_id),),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_recipe_stats(self, recipe_name: str) -> dict[str, Any]:
        with self.store._lock:
            row = self.connection.execute(
                "SELECT * FROM cooking_recipe_stats WHERE recipe_name=?",
                (str(recipe_name),),
            ).fetchone()
        return dict(row) if row else {
            "recipe_name": str(recipe_name), "total_success": 0,
            "first_user_id": "", "first_user_name": "", "first_ts": None,
        }

    def get_weather_notes(self, user_id: str) -> list[dict[str, Any]]:
        with self.store._lock:
            rows = self.connection.execute(
                "SELECT weather,recipe_name,heat_choice,success_delta,"
                "masterpiece_delta,last_seen_at FROM cooking_weather_notes "
                "WHERE user_id=? ORDER BY last_seen_at DESC,recipe_name",
                (str(user_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_completed_order_keys(
        self, user_id: str, completed_date: str,
    ) -> set[str]:
        with self.store._lock:
            rows = self.connection.execute(
                "SELECT order_key FROM cooking_order_claims "
                "WHERE user_id=? AND completed_date=?",
                (str(user_id), str(completed_date)),
            ).fetchall()
        return {str(row[0]) for row in rows}

    def complete_order(
        self, user_id: str, order_key: str, reputation: int, pages: int,
        completed_date: str,
    ) -> dict[str, int]:
        user_id = str(user_id)
        reputation, pages = max(0, int(reputation)), max(0, int(pages))
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                self._ensure_profile(user_id)
                try:
                    self.connection.execute(
                        "INSERT INTO cooking_order_claims"
                        "(user_id,order_key,completed_date,reputation_reward,page_reward) "
                        "VALUES (?,?,?,?,?)",
                        (user_id, str(order_key), str(completed_date), reputation, pages),
                    )
                except Exception as exc:
                    if "UNIQUE constraint failed" in str(exc):
                        raise DuplicateCookingSettlement("order already completed") from exc
                    raise
                self.connection.execute(
                    "UPDATE cooking_profiles SET reputation=reputation+?,"
                    "lifetime_reputation=lifetime_reputation+?,"
                    "recipe_pages=recipe_pages+?,tableware_fragments=tableware_fragments+1,"
                    "updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                    (reputation, reputation, pages, user_id),
                )
                self.connection.commit()
                return {
                    "reputation_gained": reputation,
                    "pages_gained": pages,
                    "tableware_fragments_gained": 1,
                }
            except Exception:
                self.connection.rollback()
                raise

    def upgrade_furniture(self, user_id: str, reputation_cost: int) -> dict[str, int]:
        user_id, reputation_cost = str(user_id), max(0, int(reputation_cost))
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                self._ensure_profile(user_id)
                row = self.connection.execute(
                    "SELECT reputation,furniture_tier FROM cooking_profiles "
                    "WHERE user_id=?", (user_id,)
                ).fetchone()
                reputation, tier = int(row[0]), int(row[1])
                if tier >= 5:
                    raise CookingError("furniture already at maximum tier")
                if reputation < reputation_cost:
                    raise CookingError("insufficient cooking reputation")
                self.connection.execute(
                    "UPDATE cooking_profiles SET reputation=?,furniture_tier=?,"
                    "updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                    (reputation - reputation_cost, tier + 1, user_id),
                )
                self.connection.commit()
                return {
                    "furniture_tier": tier + 1,
                    "reputation": reputation - reputation_cost,
                    "reputation_spent": reputation_cost,
                    "pantry_capacity": 60 + (tier + 1) * 20,
                }
            except Exception:
                self.connection.rollback()
                raise

    def upgrade_tableware(self, user_id: str, fragment_cost: int) -> dict[str, int]:
        user_id, fragment_cost = str(user_id), max(0, int(fragment_cost))
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                self._ensure_profile(user_id)
                row = self.connection.execute(
                    "SELECT tableware_fragments,tableware_tier FROM cooking_profiles "
                    "WHERE user_id=?", (user_id,)
                ).fetchone()
                fragments, tier = int(row[0]), int(row[1])
                if tier >= 5:
                    raise CookingError("tableware already at maximum tier")
                if fragments < fragment_cost:
                    raise CookingError("insufficient tableware fragments")
                self.connection.execute(
                    "UPDATE cooking_profiles SET tableware_fragments=?,tableware_tier=?,"
                    "updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                    (fragments - fragment_cost, tier + 1, user_id),
                )
                self.connection.commit()
                return {
                    "tableware_tier": tier + 1,
                    "tableware_fragments": fragments - fragment_cost,
                    "fragments_spent": fragment_cost,
                }
            except Exception:
                self.connection.rollback()
                raise

    def exchange_recipe_book(
        self,
        user_id: str,
        book_name: str,
        page_cost: int,
        reputation_required: int,
        recipes: Iterable[str],
    ) -> dict[str, Any]:
        user_id, book_name = str(user_id), str(book_name)
        page_cost = max(1, int(page_cost))
        reputation_required = max(0, int(reputation_required))
        recipe_names = [str(name) for name in recipes]
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                self._ensure_profile(user_id)
                profile = self.connection.execute(
                    "SELECT recipe_pages,lifetime_reputation "
                    "FROM cooking_profiles WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                pages = int(profile[0])
                lifetime_reputation = int(profile[1])
                if lifetime_reputation < reputation_required:
                    raise CookingError("insufficient lifetime cooking reputation")
                if pages < page_cost:
                    raise CookingError("insufficient recipe pages")
                try:
                    self.connection.execute(
                        "INSERT INTO cooking_recipe_restorations(user_id,book_name) "
                        "VALUES (?,?)",
                        (user_id, book_name),
                    )
                except Exception as exc:
                    if "UNIQUE constraint failed" in str(exc):
                        raise CookingError("recipe book already restored") from exc
                    raise
                unlocked = list(
                    self._read_attribute(user_id, "unlocked_recipes", [])
                )
                newly_learned = []
                for recipe_name in recipe_names:
                    if recipe_name not in unlocked:
                        unlocked.append(recipe_name)
                        newly_learned.append(recipe_name)
                self._write_attribute(user_id, "unlocked_recipes", unlocked)
                self.connection.execute(
                    "UPDATE cooking_profiles SET recipe_pages=?,"
                    "updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                    (pages - page_cost, user_id),
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger"
                    "(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,?,?,?, 'cooking_recipe_exchange',?)",
                    (
                        user_id, "cooking:recipe_pages", -page_cost,
                        pages - page_cost,
                        json.dumps(
                            {
                                "book_name": book_name,
                                "reputation_required": reputation_required,
                                "new_recipes": newly_learned,
                            },
                            ensure_ascii=False,
                        ),
                    ),
                )
                self.connection.commit()
                return {
                    "book_name": book_name,
                    "recipe_pages": pages - page_cost,
                    "pages_spent": page_cost,
                    "lifetime_reputation": lifetime_reputation,
                    "newly_learned": newly_learned,
                }
            except Exception:
                self.connection.rollback()
                raise

    def claim_milestones(
        self, user_id: str, milestones: Mapping[int, Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        user_id = str(user_id)
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                skill = int(self._read_attribute(user_id, "cooking_skill", 0))
                claimed = {
                    int(value)
                    for value in self._read_attribute(
                        user_id, "claimed_cooking_milestones", []
                    )
                }
                row = self.connection.execute(
                    "SELECT fish_count,unlocked_titles FROM users WHERE id=?",
                    (user_id,),
                ).fetchone()
                if row is None:
                    raise CookingError("player not found")
                fish_before = int(row[0] or 0)
                try:
                    titles = list(json.loads(row[1] or "[]"))
                except (TypeError, ValueError):
                    titles = []
                inventory = self.store.get_inventory(user_id)
                rewards = []
                fish_reward = 0
                produced = Counter()
                latest_title = None
                for required_skill in sorted(int(value) for value in milestones):
                    if required_skill > skill or required_skill in claimed:
                        continue
                    info = dict(milestones[required_skill])
                    reward_type = str(info.get("type", ""))
                    reward_value = info.get("value")
                    if reward_type == "currency":
                        fish_reward += max(0, int(reward_value))
                    elif reward_type == "item" and reward_value:
                        produced[str(reward_value)] += 1
                    title = str(info.get("title", "")).strip()
                    if title and title not in titles:
                        titles.append(title)
                        latest_title = title
                    claimed.add(required_skill)
                    rewards.append({"required_skill": required_skill, **info})
                if not rewards:
                    self.connection.rollback()
                    return []
                for item_name, quantity in produced.items():
                    inventory.extend([item_name] * quantity)
                self._replace_inventory(user_id, inventory)
                fish_after = fish_before + fish_reward
                self.connection.execute(
                    "UPDATE users SET fish_count=?,unlocked_titles=? WHERE id=?",
                    (
                        fish_after,
                        json.dumps(titles, ensure_ascii=False),
                        user_id,
                    ),
                )
                self._write_attribute(
                    user_id, "claimed_cooking_milestones", sorted(claimed)
                )
                if latest_title:
                    self._write_attribute(user_id, "custom_title", latest_title)
                if fish_reward:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?, 'cooking_milestone','{}')",
                        (user_id, fish_reward, fish_after),
                    )
                for item_name, quantity in produced.items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'cooking_milestone','{}')",
                        (
                            user_id, f"inventory:{item_name}", quantity,
                            inventory.count(item_name),
                        ),
                    )
                self.connection.commit()
                return rewards
            except Exception:
                self.connection.rollback()
                raise

    def learn_recipe_book(
        self, user_id: str, book_name: str, recipes: Iterable[str],
    ) -> dict[str, Any]:
        user_id, book_name = str(user_id), str(book_name)
        recipe_names = [str(recipe) for recipe in recipes]
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                inventory = self.store.get_inventory(user_id)
                if book_name not in inventory:
                    raise InsufficientCookingIngredients({book_name: 1})
                inventory.remove(book_name)
                unlocked = list(self._read_attribute(user_id, "unlocked_recipes", []))
                newly_learned = []
                for recipe_name in recipe_names:
                    if recipe_name not in unlocked:
                        unlocked.append(recipe_name)
                        newly_learned.append(recipe_name)
                self._replace_inventory(user_id, inventory)
                self._write_attribute(user_id, "unlocked_recipes", unlocked)
                self.connection.execute(
                    "INSERT INTO asset_ledger"
                    "(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,?,?,?, 'cooking_recipe_learn',?)",
                    (
                        user_id, f"inventory:{book_name}", -1,
                        inventory.count(book_name),
                        json.dumps({"new_recipes": newly_learned}, ensure_ascii=False),
                    ),
                )
                self.connection.commit()
                return {
                    "book_name": book_name,
                    "newly_learned": newly_learned,
                    "unlocked_recipes": unlocked,
                }
            except Exception:
                self.connection.rollback()
                raise

    def consume_saved_dish(
        self, *, user_id: str, event_key: str, recipe_name: str,
        base_favor: int, today: str,
    ) -> dict[str, Any]:
        user_id, event_key = str(user_id), str(event_key)
        recipe_name, today = str(recipe_name), str(today)
        dish_item = f"料理·{recipe_name}"
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM cooking_settlements WHERE event_key=?",
                    (event_key,),
                ).fetchone():
                    raise DuplicateCookingSettlement("dish already consumed")
                self._ensure_profile(user_id)
                inventory = self.store.get_inventory(user_id)
                if dish_item not in inventory:
                    raise InsufficientCookingIngredients({dish_item: 1})
                inventory.remove(dish_item)
                payload = self._pop_saved_dish_payload(user_id, recipe_name)
                profile = dict(self.connection.execute(
                    "SELECT * FROM cooking_profiles WHERE user_id=?", (user_id,)
                ).fetchone())
                used = (
                    int(profile["daily_favor_gained"])
                    if profile["daily_favor_date"] == today else 0
                )
                requested = max(0, int(payload.get("favor", base_favor)))
                favor_gain = min(
                    requested, max(0, DAILY_COOKING_FAVOR_CAP - used)
                )
                overflow = requested - favor_gain
                row = self.connection.execute(
                    "SELECT fish_count,favorability FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if row is None:
                    raise CookingError("player not found")
                fish_reward = max(0, int(payload.get("fish", 0)))
                fish_after = int(row[0] or 0) + fish_reward
                favor_after = int(row[1] or 0) + favor_gain
                produced = Counter({
                    str(name): max(0, int(quantity))
                    for name, quantity in dict(payload.get("items") or {}).items()
                    if int(quantity) > 0
                })
                for item_name, quantity in produced.items():
                    inventory.extend([item_name] * quantity)
                self._replace_inventory(user_id, inventory)
                self.connection.execute(
                    "UPDATE users SET fish_count=?,favorability=? WHERE id=?",
                    (fish_after, favor_after, user_id),
                )
                vigor_restored = 0
                requested_vigor = max(0, int(payload.get("home_vigor", 0)))
                if requested_vigor:
                    housing = copy.deepcopy(
                        self._read_attribute(user_id, "housing", {})
                    )
                    if isinstance(housing, dict) and housing.get("type"):
                        vigor_before = int(housing.get("home_vigor", 0))
                        vigor_after = min(100, vigor_before + requested_vigor)
                        vigor_restored = vigor_after - vigor_before
                        housing["home_vigor"] = vigor_after
                        self._write_attribute(user_id, "housing", housing)
                buff_name = ""
                buff_reward = payload.get("buff")
                if isinstance(buff_reward, dict) and buff_reward:
                    buffs = [
                        copy.deepcopy(dict(buff))
                        for buff in self.store.get_buffs(user_id)
                    ]
                    applied_buff = copy.deepcopy(buff_reward)
                    applied_buff["timestamp"] = time.time()
                    buffs.append(applied_buff)
                    self._replace_buffs(user_id, buffs)
                    buff_name = str(applied_buff.get("name", ""))
                self.connection.execute(
                    "UPDATE cooking_profiles SET reputation=reputation+?,"
                    "lifetime_reputation=lifetime_reputation+?,"
                    "daily_favor_date=?,daily_favor_gained=?,"
                    "updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                    (overflow, overflow, today, used + favor_gain, user_id),
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger"
                    "(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,?,?,?, 'saved_dish_consume',?)",
                    (
                        user_id, f"inventory:{dish_item}", -1,
                        inventory.count(dish_item),
                        json.dumps({"recipe": recipe_name}, ensure_ascii=False),
                    ),
                )
                if favor_gain:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'favorability',?,?, 'saved_dish_consume',?)",
                        (
                            user_id, favor_gain, favor_after,
                            json.dumps({"recipe": recipe_name}, ensure_ascii=False),
                        ),
                    )
                if fish_reward:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?, 'saved_dish_consume',?)",
                        (
                            user_id, fish_reward, fish_after,
                            json.dumps({"recipe": recipe_name}, ensure_ascii=False),
                        ),
                    )
                for item_name, quantity in produced.items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'saved_dish_consume',?)",
                        (
                            user_id, f"inventory:{item_name}", quantity,
                            inventory.count(item_name),
                            json.dumps({"recipe": recipe_name}, ensure_ascii=False),
                        ),
                    )
                details = {
                    "favor_gained": favor_gain,
                    "favor_overflow": overflow,
                    "reputation_gained": overflow,
                    "fish_gained": fish_reward,
                    "items_produced": dict(produced),
                    "vigor_restored": vigor_restored,
                    "buff_name": buff_name,
                    "favorite_flavor": bool(payload.get("favorite_flavor", False)),
                    "masterpiece": bool(payload.get("masterpiece", False)),
                    "legacy_box": not bool(payload),
                }
                self.connection.execute(
                    "INSERT INTO cooking_settlements"
                    "(event_key,user_id,recipe_name,outcome,destination,details) "
                    "VALUES (?,?,?,'consume_saved','eat',?)",
                    (
                        event_key, user_id, recipe_name,
                        json.dumps(details, ensure_ascii=False),
                    ),
                )
                self.connection.commit()
                return {
                    **details,
                    "favorability": favor_after,
                    "fish_count": fish_after,
                }
            except Exception:
                self.connection.rollback()
                raise

    def serve_saved_dish_to_greenhouse(
        self,
        *,
        user_id: str,
        event_key: str,
        creature_reference: str,
        recipe_name: str,
        today: str,
        daily_feed_limit: int,
    ) -> dict[str, Any]:
        """在同一事务中让温室伙伴试吃料理。此处只结算照料效果，不再次领取料理的小鱼干、好感度、道具或增益。"""
        from .greenhouse_rules import (
            display_name,
            normalize_greenhouse,
            resolve_creature,
        )

        user_id, event_key = str(user_id), str(event_key)
        recipe_name, today = str(recipe_name), str(today)
        dish_item = f"料理·{recipe_name}"
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM cooking_settlements WHERE event_key=?",
                    (event_key,),
                ).fetchone():
                    raise DuplicateCookingSettlement(event_key)
                inventory = self.store.get_inventory(user_id)
                if dish_item not in inventory:
                    raise InsufficientCookingIngredients({dish_item: 1})
                attributes = self.store.get_attributes(user_id)
                greenhouse = normalize_greenhouse(
                    attributes.get("dream_greenhouse", {})
                )
                if not greenhouse.get("unlocked"):
                    raise LookupError("greenhouse locked")
                creature, matches = resolve_creature(
                    greenhouse, creature_reference
                )
                if creature is None or len(matches) != 1:
                    raise LookupError("greenhouse creature missing or ambiguous")
                if greenhouse.get("last_feed_date") != today:
                    greenhouse["daily_feed_count"] = 0
                if int(greenhouse.get("daily_feed_count", 0)) >= int(
                    daily_feed_limit
                ):
                    raise ValueError("greenhouse feed limit reached")

                inventory.remove(dish_item)
                self._pop_saved_dish_payload(user_id, recipe_name)
                old_mood = int(creature.get("mood", 100))
                new_mood = min(100, old_mood + 10)
                creature["mood"] = new_mood
                creature["care_count"] = int(creature.get("care_count", 0)) + 1
                greenhouse["daily_feed_count"] = int(
                    greenhouse.get("daily_feed_count", 0)
                ) + 1
                greenhouse["last_feed_date"] = today
                greenhouse["last_tasting_date"] = today
                self._replace_inventory(user_id, inventory)
                self._write_attribute(user_id, "dream_greenhouse", greenhouse)
                details = {
                    "creature_id": int(creature["id"]),
                    "creature_name": str(creature["name"]),
                    "old_mood": old_mood,
                    "new_mood": new_mood,
                    "remaining_feeds": max(
                        0,
                        int(daily_feed_limit)
                        - int(greenhouse["daily_feed_count"]),
                    ),
                    "discarded_meal_rewards": True,
                }
                self.connection.execute(
                    "INSERT INTO asset_ledger"
                    "(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,?,?,?, 'greenhouse_tasting',?)",
                    (
                        user_id,
                        f"inventory:{dish_item}",
                        -1,
                        inventory.count(dish_item),
                        json.dumps(details, ensure_ascii=False),
                    ),
                )
                self.connection.execute(
                    "INSERT INTO cooking_settlements"
                    "(event_key,user_id,recipe_name,outcome,destination,details) "
                    "VALUES (?,?,?,'greenhouse_tasting','greenhouse',?)",
                    (
                        event_key,
                        user_id,
                        recipe_name,
                        json.dumps(details, ensure_ascii=False),
                    ),
                )
                self.connection.commit()
                return {
                    **details,
                    "display_name": display_name(creature),
                }
            except Exception:
                self.connection.rollback()
                raise

    def complete_weekly_banquet(
        self,
        *,
        user_id: str,
        week_key: str,
        recipe_names: Iterable[str],
    ) -> dict[str, Any]:
        """每周消耗一次保存的三道菜菜单。"""

        user_id, week_key = str(user_id), str(week_key)
        recipes = [str(name) for name in recipe_names]
        if len(recipes) != 3 or len(set(recipes)) != 3:
            raise CookingError("weekly banquet requires three distinct dishes")
        event_key = f"weekly-banquet:{user_id}:{week_key}"
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM cooking_settlements WHERE event_key=?",
                    (event_key,),
                ).fetchone():
                    raise DuplicateCookingSettlement(event_key)
                inventory = self.store.get_inventory(user_id)
                inventory_after = list(inventory)
                dish_items = [f"料理·{name}" for name in recipes]
                for recipe_name, dish_item in zip(recipes, dish_items):
                    if dish_item not in inventory_after:
                        raise InsufficientCookingIngredients({dish_item: 1})
                    inventory_after.remove(dish_item)
                    self._pop_saved_dish_payload(user_id, recipe_name)
                star_rows = self.connection.execute(
                    "SELECT recipe_name,stars FROM cooking_recipe_mastery "
                    "WHERE user_id=?",
                    (user_id,),
                ).fetchall()
                star_map = {str(row[0]): int(row[1]) for row in star_rows}
                star_total = sum(star_map.get(name, 0) for name in recipes)
                reputation_gain = min(90, 45 + star_total * 3)
                page_gain = 2
                tableware_gain = 2 + star_total // 5
                self._ensure_profile(user_id)
                self.connection.execute(
                    "UPDATE cooking_profiles SET reputation=reputation+?,"
                    "lifetime_reputation=lifetime_reputation+?,"
                    "recipe_pages=recipe_pages+?,"
                    "tableware_fragments=tableware_fragments+?,"
                    "updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                    (
                        reputation_gain,
                        reputation_gain,
                        page_gain,
                        tableware_gain,
                        user_id,
                    ),
                )
                self._replace_inventory(user_id, inventory_after)
                details = {
                    "recipes": recipes,
                    "reputation_gain": reputation_gain,
                    "recipe_pages": page_gain,
                    "tableware_fragments": tableware_gain,
                    "star_total": star_total,
                }
                self.connection.execute(
                    "INSERT INTO cooking_settlements"
                    "(event_key,user_id,recipe_name,outcome,destination,details) "
                    "VALUES (?,?,?,'success','weekly_banquet',?)",
                    (
                        event_key,
                        user_id,
                        "｜".join(recipes),
                        json.dumps(details, ensure_ascii=False),
                    ),
                )
                after_counts = Counter(inventory_after)
                for dish_item in dish_items:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'weekly_banquet',?)",
                        (
                            user_id,
                            f"inventory:{dish_item}",
                            -1,
                            after_counts[dish_item],
                            json.dumps(
                                {"week_key": week_key}, ensure_ascii=False
                            ),
                        ),
                    )
                self.connection.commit()
                return details
            except Exception:
                self.connection.rollback()
                raise

    def get_group_banquet(
        self, group_id: str, week_key: str,
    ) -> list[dict[str, Any]]:
        with self.store._lock:
            rows = self.connection.execute(
                "SELECT role,user_id,user_name,recipe_name,stars,contributed_at "
                "FROM cooking_group_banquet_contributions "
                "WHERE group_id=? AND week_key=? ORDER BY "
                "CASE role WHEN '前菜' THEN 1 WHEN '主菜' THEN 2 ELSE 3 END",
                (str(group_id), str(week_key)),
            ).fetchall()
        return [dict(row) for row in rows]

    def contribute_group_banquet(
        self,
        *,
        group_id: str,
        week_key: str,
        role: str,
        user_id: str,
        user_name: str,
        recipe_name: str,
        buff_duration: int = 86400,
    ) -> dict[str, Any]:
        """消耗一份料理；第三位不同的厨师参与后点亮整桌宴席。"""

        group_id, week_key = str(group_id), str(week_key)
        role, user_id = str(role), str(user_id)
        user_name, recipe_name = str(user_name), str(recipe_name)
        if role not in {"前菜", "主菜", "甜点"}:
            raise CookingError("invalid banquet role")
        event_key = f"group-banquet:{group_id}:{week_key}:{role}:{user_id}"
        dish_item = f"料理·{recipe_name}"
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM cooking_settlements WHERE event_key=?",
                    (event_key,),
                ).fetchone():
                    raise DuplicateCookingSettlement(event_key)
                inventory = self.store.get_inventory(user_id)
                if dish_item not in inventory:
                    raise InsufficientCookingIngredients({dish_item: 1})
                mastery = self.connection.execute(
                    "SELECT stars FROM cooking_recipe_mastery "
                    "WHERE user_id=? AND recipe_name=?",
                    (user_id, recipe_name),
                ).fetchone()
                stars = int(mastery[0]) if mastery else 0
                try:
                    self.connection.execute(
                        "INSERT INTO cooking_group_banquet_contributions"
                        "(group_id,week_key,role,user_id,user_name,recipe_name,stars) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (
                            group_id, week_key, role, user_id,
                            user_name, recipe_name, stars,
                        ),
                    )
                except Exception as exc:
                    if "UNIQUE constraint failed" in str(exc):
                        raise CookingError(
                            "banquet role occupied or player already contributed"
                        ) from exc
                    raise
                inventory.remove(dish_item)
                self._pop_saved_dish_payload(user_id, recipe_name)
                self._replace_inventory(user_id, inventory)
                self._ensure_profile(user_id)
                # 交菜就有一份小回礼，避免前两名玩家只能付出、没有反馈。
                self.connection.execute(
                    "UPDATE cooking_profiles SET reputation=reputation+15,"
                    "lifetime_reputation=lifetime_reputation+15,"
                    "recipe_pages=recipe_pages+1,tableware_fragments="
                    "tableware_fragments+1,updated_at=CURRENT_TIMESTAMP "
                    "WHERE user_id=?",
                    (user_id,),
                )
                contributor_profile = self.connection.execute(
                    "SELECT reputation,recipe_pages,tableware_fragments "
                    "FROM cooking_profiles WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                contribution_meta = {
                    "group_id": group_id, "week_key": week_key, "role": role,
                }
                self._record_cooking_asset(
                    user_id, "reputation", 15, int(contributor_profile[0]),
                    "group_banquet_contribution", contribution_meta,
                )
                self._record_cooking_asset(
                    user_id, "recipe_pages", 1, int(contributor_profile[1]),
                    "group_banquet_contribution", contribution_meta,
                )
                self._record_cooking_asset(
                    user_id, "tableware_fragments", 1,
                    int(contributor_profile[2]),
                    "group_banquet_contribution", contribution_meta,
                )
                contributions = self.get_group_banquet(group_id, week_key)
                completed = len(contributions) == 3
                expires_at = 0.0
                if completed:
                    contributor_ids = [str(value["user_id"]) for value in contributions]
                    if len(set(contributor_ids)) != 3:
                        raise CookingError(
                            "weekly banquet requires three distinct players"
                        )
                    for contributor_id in contributor_ids:
                        self._ensure_profile(contributor_id)
                        self.connection.execute(
                            "UPDATE cooking_profiles SET reputation=reputation+40,"
                            "lifetime_reputation=lifetime_reputation+40,"
                            "recipe_pages=recipe_pages+4,tableware_fragments="
                            "tableware_fragments+2,updated_at=CURRENT_TIMESTAMP "
                            "WHERE user_id=?",
                            (contributor_id,),
                        )
                        completion_profile = self.connection.execute(
                            "SELECT reputation,recipe_pages,tableware_fragments "
                            "FROM cooking_profiles WHERE user_id=?",
                            (contributor_id,),
                        ).fetchone()
                        completion_meta = {
                            "group_id": group_id, "week_key": week_key,
                        }
                        self._record_cooking_asset(
                            contributor_id, "reputation", 40,
                            int(completion_profile[0]),
                            "group_banquet_completion", completion_meta,
                        )
                        self._record_cooking_asset(
                            contributor_id, "recipe_pages", 4,
                            int(completion_profile[1]),
                            "group_banquet_completion", completion_meta,
                        )
                        self._record_cooking_asset(
                            contributor_id, "tableware_fragments", 2,
                            int(completion_profile[2]),
                            "group_banquet_completion", completion_meta,
                        )
                    doc_id, group = self.store._group_document_in_transaction(group_id)
                    now = time.time()
                    expires_at = now + max(1, int(buff_duration))
                    active_buffs = [
                        copy.deepcopy(value)
                        for value in list(group.get("active_buffs") or [])
                        if isinstance(value, dict)
                        and (
                            value.get("permanent")
                            or value.get("type") == "permanent_shrine_buff"
                            or float(value.get("expires_at", 0) or 0) > now
                        )
                        and value.get("type") != "weekly_banquet"
                    ]
                    active_buffs.append({
                        "name": "一桌灯火",
                        "type": "weekly_banquet",
                        "expires_at": expires_at,
                        "effects": {
                            "cooking_success_bonus": 0.05,
                            "home_income_multiplier": 1.05,
                            "fishing_restore_multiplier": 1.10,
                        },
                    })
                    group["active_buffs"] = active_buffs
                    self.connection.execute(
                        "UPDATE document_records SET data=?,revision=revision+1,"
                        "updated_at=CURRENT_TIMESTAMP "
                        "WHERE table_name='groups' AND doc_id=?",
                        (self.store._encode(group), doc_id),
                    )
                    completion_details = {
                        "group_id": group_id,
                        "week_key": week_key,
                        "contributors": contributions,
                        "expires_at": expires_at,
                    }
                    self.connection.execute(
                        "INSERT INTO cooking_settlements"
                        "(event_key,user_id,recipe_name,outcome,destination,details) "
                        "VALUES (?,?,?,'success','group_banquet',?)",
                        (
                            f"group-banquet-complete:{group_id}:{week_key}",
                            user_id,
                            "｜".join(
                                str(value["recipe_name"])
                                for value in contributions
                            ),
                            json.dumps(completion_details, ensure_ascii=False),
                        ),
                    )
                contribution_details = {
                    "group_id": group_id,
                    "week_key": week_key,
                    "role": role,
                    "recipe_name": recipe_name,
                    "stars": stars,
                    "completed": completed,
                }
                self.connection.execute(
                    "INSERT INTO cooking_settlements"
                    "(event_key,user_id,recipe_name,outcome,destination,details) "
                    "VALUES (?,?,?,'success','group_banquet_contribution',?)",
                    (
                        event_key, user_id, recipe_name,
                        json.dumps(contribution_details, ensure_ascii=False),
                    ),
                )
                self.connection.execute(
                    "INSERT INTO asset_ledger"
                    "(user_id,asset_type,delta,balance_after,reason,metadata) "
                    "VALUES (?,?,?,?, 'group_banquet_contribution',?)",
                    (
                        user_id, f"inventory:{dish_item}", -1,
                        inventory.count(dish_item),
                        json.dumps(
                            {"group_id": group_id, "week_key": week_key, "role": role},
                            ensure_ascii=False,
                        ),
                    ),
                )
                self.connection.commit()
                return {
                    **contribution_details,
                    "contributions": contributions,
                    "expires_at": expires_at,
                    "contribution_reward": {
                        "reputation": 15, "recipe_pages": 1,
                        "tableware_fragments": 1,
                    },
                    "completion_reward": (
                        {
                            "reputation": 40, "recipe_pages": 4,
                            "tableware_fragments": 2,
                        }
                        if completed else {}
                    ),
                }
            except Exception:
                self.connection.rollback()
                raise

    def settle_blind_cooking(
        self,
        *,
        user_id: str,
        event_key: str,
        ingredients: Mapping[str, int],
        today: str,
        energy_cost: int,
        discovered_recipe: str = "",
        result_item: str = "",
        buff_reward: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """在同一事务中结算两种或三种食材的烹饪实验。"""

        user_id, event_key, today = str(user_id), str(event_key), str(today)
        consume = {
            str(name): int(quantity)
            for name, quantity in dict(ingredients).items()
            if int(quantity) > 0
        }
        if sum(consume.values()) not in {2, 3}:
            raise CookingError("blind cooking requires two or three ingredients")
        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM cooking_settlements WHERE event_key=?",
                    (event_key,),
                ).fetchone():
                    raise DuplicateCookingSettlement(event_key)
                self._ensure_profile(user_id)
                profile = dict(self.connection.execute(
                    "SELECT * FROM cooking_profiles WHERE user_id=?", (user_id,)
                ).fetchone())
                _, energy_after, completion_page = self._energy_after(
                    profile, today, energy_cost
                )
                inventory = self.store.get_inventory(user_id)
                inventory_counts = Counter(inventory)
                pantry = {
                    str(row[0]): int(row[1])
                    for row in self.connection.execute(
                        "SELECT item_name,quantity FROM cooking_pantry "
                        "WHERE user_id=?",
                        (user_id,),
                    ).fetchall()
                }
                missing = {
                    name: quantity - inventory_counts[name] - pantry.get(name, 0)
                    for name, quantity in consume.items()
                    if inventory_counts[name] + pantry.get(name, 0) < quantity
                }
                if missing:
                    raise InsufficientCookingIngredients(missing)
                for item_name, quantity in consume.items():
                    pantry_used = min(quantity, pantry.get(item_name, 0))
                    remaining_pantry = pantry.get(item_name, 0) - pantry_used
                    if pantry_used:
                        if remaining_pantry:
                            self.connection.execute(
                                "UPDATE cooking_pantry SET quantity=? "
                                "WHERE user_id=? AND item_name=?",
                                (remaining_pantry, user_id, item_name),
                            )
                        else:
                            self.connection.execute(
                                "DELETE FROM cooking_pantry "
                                "WHERE user_id=? AND item_name=?",
                                (user_id, item_name),
                            )
                        pantry[item_name] = remaining_pantry
                    for _ in range(quantity - pantry_used):
                        inventory.remove(item_name)
                discovered = False
                if discovered_recipe:
                    try:
                        self.connection.execute(
                            "INSERT INTO cooking_blind_discoveries"
                            "(user_id,recipe_name) VALUES (?,?)",
                            (user_id, str(discovered_recipe)),
                        )
                        discovered = True
                    except Exception as exc:
                        if "UNIQUE constraint failed" in str(exc):
                            raise CookingError(
                                "blind recipe already discovered"
                            ) from exc
                        raise
                    unlocked = list(
                        self._read_attribute(user_id, "unlocked_recipes", [])
                    )
                    if discovered_recipe not in unlocked:
                        unlocked.append(discovered_recipe)
                        self._write_attribute(user_id, "unlocked_recipes", unlocked)
                        discovered = True
                if result_item:
                    inventory.append(str(result_item))
                self._replace_inventory(user_id, inventory)
                skill = int(self._read_attribute(user_id, "cooking_skill", 0)) + 1
                self._write_attribute(user_id, "cooking_skill", skill)
                buff_name = ""
                cooldown_reduced = 0
                reward = copy.deepcopy(dict(buff_reward or {}))
                if reward.get("effect_id") == "work_cooldown_relief":
                    cooldown_reduced = max(0, int(reward.get("seconds", 0)))
                    previous = float(
                        self._read_attribute(user_id, "last_work_time", 0) or 0
                    )
                    self._write_attribute(
                        user_id, "last_work_time",
                        max(0.0, previous - cooldown_reduced),
                    )
                    buff_name = str(reward.get("name", ""))
                elif reward:
                    buffs = [
                        copy.deepcopy(dict(buff))
                        for buff in self.store.get_buffs(user_id)
                    ]
                    reward["timestamp"] = time.time()
                    buffs.append(reward)
                    self._replace_buffs(user_id, buffs)
                    buff_name = str(reward.get("name", ""))
                self.connection.execute(
                    "UPDATE cooking_profiles SET reputation=reputation+1,"
                    "lifetime_reputation=lifetime_reputation+1,"
                    "recipe_pages=recipe_pages+?,daily_cook_date=?,"
                    "daily_cook_count=CASE WHEN daily_cook_date=? "
                    "THEN daily_cook_count+1 ELSE 1 END,"
                    "daily_energy_date=?,daily_energy_spent=?,"
                    "daily_completion_page_date=CASE WHEN ?=1 THEN ? "
                    "ELSE daily_completion_page_date END,"
                    "updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                    (
                        completion_page, today, today, today, energy_after,
                        completion_page, today, user_id,
                    ),
                )
                blind_profile = self.connection.execute(
                    "SELECT reputation,recipe_pages FROM cooking_profiles "
                    "WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                self._record_cooking_asset(
                    user_id, "reputation", 1, int(blind_profile[0]),
                    "blind_cooking",
                )
                self._record_cooking_asset(
                    user_id, "recipe_pages", completion_page,
                    int(blind_profile[1]), "blind_cooking",
                )
                for item_name, quantity in consume.items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'blind_cooking_ingredient','{}')",
                        (
                            user_id, f"inventory:{item_name}", -quantity,
                            inventory.count(item_name) + pantry.get(item_name, 0),
                        ),
                    )
                if result_item:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'blind_cooking_result','{}')",
                        (
                            user_id, f"inventory:{result_item}", 1,
                            inventory.count(result_item),
                        ),
                    )
                details = {
                    "ingredients": consume,
                    "discovered_recipe": discovered_recipe,
                    "new_discovery": discovered,
                    "result_item": result_item,
                    "buff_name": buff_name,
                    "cooldown_reduced": cooldown_reduced,
                    "energy_cost": int(energy_cost),
                    "energy_spent": energy_after,
                    "energy_remaining": DAILY_KITCHEN_ENERGY - energy_after,
                    "daily_completion_page": completion_page,
                }
                self.connection.execute(
                    "INSERT INTO cooking_settlements"
                    "(event_key,user_id,recipe_name,outcome,destination,details) "
                    "VALUES (?,?,?,'success','blind_cooking',?)",
                    (
                        event_key, user_id,
                        discovered_recipe or result_item or "盲盒料理",
                        json.dumps(details, ensure_ascii=False),
                    ),
                )
                self.connection.commit()
                return {**details, "skill": skill}
            except Exception:
                self.connection.rollback()
                raise

    def settle_attempt(self, **plan) -> dict[str, Any]:
        user_id = str(plan["user_id"])
        event_key = str(plan["event_key"])
        recipe_name = str(plan["recipe_name"])
        ingredients = {
            str(name): int(quantity)
            for name, quantity in dict(plan.get("ingredients") or {}).items()
            if int(quantity) > 0
        }
        outcome = str(plan["outcome"])
        destination = str(plan.get("destination", "eat"))
        weather_tool = str(plan.get("weather_tool", ""))
        today = str(plan.get("today") or datetime.date.today().isoformat())
        if outcome not in {"success", "failure", "disaster"}:
            raise CookingError("invalid cooking outcome")
        if destination not in {"eat", "save", "order"}:
            raise CookingError("invalid dish destination")
        if weather_tool not in {"", "油封火绳", "防风炉心", "油布锅罩", "蓄热炉砖"}:
            raise CookingError("invalid cooking weather tool")

        with self.store._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if self.connection.execute(
                    "SELECT 1 FROM cooking_settlements WHERE event_key=?", (event_key,)
                ).fetchone():
                    raise DuplicateCookingSettlement("cooking event already settled")
                self._ensure_profile(user_id)
                profile = dict(self.connection.execute(
                    "SELECT * FROM cooking_profiles WHERE user_id=?", (user_id,)
                ).fetchone())
                daily_count = (
                    int(profile["daily_cook_count"])
                    if profile["daily_cook_date"] == today else 0
                )
                energy_cost = max(
                    1,
                    int(
                        plan.get(
                            "energy_cost",
                            kitchen_energy_cost(plan.get("skill_required", 0)),
                        )
                    ),
                )
                _, energy_spent_after, completion_page = self._energy_after(
                    profile, today, energy_cost
                )

                unlocked = list(self._read_attribute(user_id, "unlocked_recipes", []))
                if plan.get("enforce_unlock", True) and recipe_name not in unlocked:
                    raise CookingRecipeLocked(recipe_name)
                skill = int(self._read_attribute(user_id, "cooking_skill", 0))
                if skill < int(plan.get("skill_required", 0)):
                    raise CookingSkillTooLow(recipe_name)

                inventory = self.store.get_inventory(user_id)
                inventory_counts = Counter(inventory)
                pantry = {
                    str(row[0]): int(row[1])
                    for row in self.connection.execute(
                        "SELECT item_name,quantity FROM cooking_pantry WHERE user_id=?",
                        (user_id,),
                    ).fetchall()
                }
                missing = {
                    item: required - inventory_counts[item] - pantry.get(item, 0)
                    for item, required in ingredients.items()
                    if inventory_counts[item] + pantry.get(item, 0) < required
                }
                if missing:
                    raise InsufficientCookingIngredients(missing)
                if weather_tool and inventory_counts[weather_tool] < 1:
                    raise InsufficientCookingIngredients({weather_tool: 1})

                weather_preparation_used = False
                weather_preparation_remaining = 0
                if bool(plan.get("use_weather_preparation")):
                    prepared = self.connection.execute(
                        "SELECT * FROM weather_preparations WHERE user_id=?",
                        (user_id,),
                    ).fetchone()
                    if (
                        not prepared
                        or str(prepared["target_date"]) != today
                        or str(prepared["system_name"]) != "厨房"
                        or int(prepared["uses_remaining"]) <= 0
                    ):
                        raise CookingError("weather preparation is unavailable")
                    weather_preparation_remaining = (
                        int(prepared["uses_remaining"]) - 1
                    )
                    self.connection.execute(
                        "UPDATE weather_preparations SET activated=1,uses_remaining=? "
                        "WHERE user_id=?",
                        (weather_preparation_remaining, user_id),
                    )
                    weather_preparation_used = True

                for item_name, required in ingredients.items():
                    pantry_used = min(required, pantry.get(item_name, 0))
                    if pantry_used:
                        pantry[item_name] -= pantry_used
                        if pantry[item_name]:
                            self.connection.execute(
                                "UPDATE cooking_pantry SET quantity=? "
                                "WHERE user_id=? AND item_name=?",
                                (pantry[item_name], user_id, item_name),
                            )
                        else:
                            self.connection.execute(
                                "DELETE FROM cooking_pantry "
                                "WHERE user_id=? AND item_name=?",
                                (user_id, item_name),
                            )
                    for _ in range(required - pantry_used):
                        inventory.remove(item_name)

                weather_tool_remaining = 0
                weather_tool_broken = False
                weather_tool_inventory_remaining = inventory_counts[weather_tool]
                if weather_tool in {"油封火绳", "防风炉心", "油布锅罩", "蓄热炉砖"}:
                    durability = copy.deepcopy(
                        self._read_attribute(user_id, "item_durability", {})
                    )
                    if not isinstance(durability, dict):
                        durability = {}
                    default_uses = {
                        "油封火绳": 2,
                        "防风炉心": 4,
                        "油布锅罩": 3,
                        "蓄热炉砖": 3,
                    }[weather_tool]
                    weather_tool_remaining = int(
                        durability.get(weather_tool, default_uses)
                    ) - 1
                    if weather_tool_remaining <= 0:
                        inventory.remove(weather_tool)
                        weather_tool_inventory_remaining -= 1
                        durability.pop(weather_tool, None)
                        weather_tool_remaining = 0
                        weather_tool_broken = True
                        if weather_tool == "防风炉心":
                            inventory.append(f"[损坏的]{weather_tool}")
                    else:
                        durability[weather_tool] = weather_tool_remaining
                    self._write_attribute(user_id, "item_durability", durability)

                saved_by_angel = False
                angel_remaining = 0
                if (
                    outcome != "success"
                    and bool(plan.get("allow_angel_protection", True))
                ):
                    saved_by_angel, angel_remaining = self._consume_angel_protection(user_id)
                    if saved_by_angel:
                        outcome = "success"

                first_discoverer = False
                if outcome == "success":
                    stats = self.connection.execute(
                        "SELECT total_success FROM cooking_recipe_stats "
                        "WHERE recipe_name=?", (recipe_name,)
                    ).fetchone()
                    first_discoverer = stats is None or int(stats[0]) == 0
                    if stats is None:
                        self.connection.execute(
                            "INSERT INTO cooking_recipe_stats"
                            "(recipe_name,total_success,first_user_id,first_user_name,first_ts) "
                            "VALUES (?,?,?,?,?)",
                            (
                                recipe_name, 1, user_id,
                                str(plan.get("user_name", "")), time.time(),
                            ),
                        )
                    else:
                        self.connection.execute(
                            "UPDATE cooking_recipe_stats SET total_success=total_success+1 "
                            "WHERE recipe_name=?", (recipe_name,)
                        )

                multiplier = CookingService.reward_multiplier(
                    first_discoverer=first_discoverer,
                    masterpiece=bool(plan.get("masterpiece")),
                    favorite_flavor=bool(plan.get("favorite_flavor")),
                )
                requested_favor = int(plan.get("requested_favor", 0))
                fish_reward = int(plan.get("fish_reward", 0))
                if plan.get("base_favor") is not None:
                    requested_favor = math.floor(int(plan["base_favor"]) * multiplier)
                if plan.get("base_fish") is not None:
                    fish_reward = math.floor(int(plan["base_fish"]) * multiplier)
                requested_favor += int(plan.get("event_favor_bonus", 0))
                guaranteed_fish = max(
                    0, int(plan.get("guaranteed_fish_reward", 0))
                )
                saved_payload: dict[str, Any] = {}
                if outcome == "success" and destination == "save":
                    item_multiplier = (
                        1 + int(first_discoverer)
                        + int(bool(plan.get("masterpiece")))
                    )
                    saved_items = {
                        str(item_name): max(0, int(quantity)) * item_multiplier
                        for item_name, quantity
                        in dict(plan.get("item_rewards") or {}).items()
                        if int(quantity) > 0
                    }
                    saved_buff = copy.deepcopy(plan.get("buff_reward"))
                    if isinstance(saved_buff, dict) and "duration" in saved_buff:
                        saved_buff["duration"] = int(
                            float(saved_buff["duration"])
                            * (
                                1 + int(first_discoverer)
                                + int(bool(plan.get("masterpiece")))
                            )
                        )
                    saved_payload = {
                        "favor": max(0, requested_favor),
                        "fish": max(0, fish_reward) + guaranteed_fish,
                        "items": saved_items,
                        "buff": saved_buff if isinstance(saved_buff, dict) else {},
                        "home_vigor": math.floor(
                            max(0, int(plan.get("base_home_vigor", 0)))
                            * multiplier
                        ),
                        "favorite_flavor": bool(plan.get("favorite_flavor")),
                        "masterpiece": bool(plan.get("masterpiece")),
                        "first_discoverer": first_discoverer,
                    }
                if outcome != "success" or destination != "eat":
                    fish_reward = 0
                    requested_favor = 0

                favor_row = self.connection.execute(
                    "SELECT fish_count,favorability FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if favor_row is None:
                    raise CookingError("player not found")
                fish_before, favor_before = int(favor_row[0] or 0), int(favor_row[1] or 0)
                favor_used = (
                    int(profile["daily_favor_gained"])
                    if profile["daily_favor_date"] == today else 0
                )
                reputation_gain = max(0, int(plan.get("reputation_reward", 0)))
                favor_overflow = 0
                if requested_favor > 0:
                    favor_gain = min(
                        requested_favor,
                        max(0, int(plan.get("daily_favor_cap", DAILY_COOKING_FAVOR_CAP)) - favor_used),
                    )
                    favor_overflow = requested_favor - favor_gain
                    reputation_gain += favor_overflow
                    favor_used += favor_gain
                else:
                    favor_gain = requested_favor
                if destination == "save":
                    guaranteed_fish = 0
                fish_after = fish_before + max(0, fish_reward) + guaranteed_fish
                favor_after = favor_before + favor_gain

                produced = Counter()
                if outcome == "success" and destination == "eat":
                    item_multiplier = (
                        1 + int(first_discoverer) + int(bool(plan.get("masterpiece")))
                    )
                    for item_name, quantity in dict(plan.get("item_rewards") or {}).items():
                        produced[str(item_name)] += max(0, int(quantity)) * item_multiplier
                elif outcome == "success" and destination == "save":
                    produced[f"料理·{recipe_name}"] += 1
                elif outcome == "disaster" and plan.get("failure_item"):
                    produced[str(plan["failure_item"])] += 1

                order_reward = plan.get("order_reward")
                pages_gained = 0
                fragments_gained = 0
                if outcome == "success" and destination == "order":
                    if not order_reward:
                        raise CookingError("recipe is not requested by a current order")
                    try:
                        self.connection.execute(
                            "INSERT INTO cooking_order_claims"
                            "(user_id,order_key,completed_date,reputation_reward,page_reward) "
                            "VALUES (?,?,?,?,?)",
                            (
                                user_id, str(order_reward["order_key"]), today,
                                int(order_reward["reputation"]), int(order_reward["pages"]),
                            ),
                        )
                    except Exception as exc:
                        if "UNIQUE constraint failed" in str(exc):
                            raise DuplicateCookingSettlement("order already completed") from exc
                        raise
                    reputation_gain += int(order_reward["reputation"])
                    pages_gained = int(order_reward["pages"])
                    fragments_gained = 1
                pages_gained += completion_page

                for item_name, quantity in produced.items():
                    inventory.extend([item_name] * quantity)
                self._replace_inventory(user_id, inventory)
                if outcome == "success" and destination == "save":
                    self.connection.execute(
                        "INSERT INTO cooking_saved_dishes"
                        "(user_id,recipe_name,reward_payload) VALUES (?,?,?)",
                        (
                            user_id,
                            recipe_name,
                            json.dumps(saved_payload, ensure_ascii=False),
                        ),
                    )

                vigor_restored = 0
                if (
                    outcome == "success"
                    and destination == "eat"
                    and int(plan.get("base_home_vigor", 0)) > 0
                ):
                    housing = copy.deepcopy(
                        self._read_attribute(user_id, "housing", {})
                    )
                    if isinstance(housing, dict) and housing.get("type"):
                        vigor_reward = math.floor(
                            int(plan["base_home_vigor"]) * multiplier
                        )
                        vigor_before = int(housing.get("home_vigor", 0))
                        vigor_after = min(100, vigor_before + max(0, vigor_reward))
                        vigor_restored = vigor_after - vigor_before
                        housing["home_vigor"] = vigor_after
                        self._write_attribute(user_id, "housing", housing)

                buff_name = ""
                buff_reward = plan.get("buff_reward")
                if outcome == "success" and destination == "eat" and buff_reward:
                    buffs = [
                        copy.deepcopy(dict(buff))
                        for buff in self.store.get_buffs(user_id)
                    ]
                    applied_buff = copy.deepcopy(dict(buff_reward))
                    applied_buff["timestamp"] = time.time()
                    if "duration" in applied_buff:
                        applied_buff["duration"] = int(
                            float(applied_buff["duration"])
                            * (1 + int(first_discoverer) + int(bool(plan.get("masterpiece"))))
                        )
                    buffs.append(applied_buff)
                    self._replace_buffs(user_id, buffs)
                    buff_name = str(applied_buff.get("name", ""))

                self.connection.execute(
                    "UPDATE users SET fish_count=?,favorability=? WHERE id=?",
                    (fish_after, favor_after, user_id),
                )

                skill_gain = max(0, int(plan.get("skill_gain", 0)))
                skill_after = skill + skill_gain
                self._write_attribute(user_id, "cooking_skill", skill_after)
                self._write_attribute(user_id, "daily_cooking_count", daily_count + 1)
                self._write_attribute(user_id, "last_cooking_date", today)

                mastery_xp = 0
                mastery_stars = 0
                if outcome == "success":
                    mastery_xp_gain = max(1, int(plan.get("mastery_xp", 1)))
                    mastery = self.connection.execute(
                        "SELECT times_cooked,mastery_xp FROM cooking_recipe_mastery "
                        "WHERE user_id=? AND recipe_name=?", (user_id, recipe_name)
                    ).fetchone()
                    times_before = int(mastery[0]) if mastery else 0
                    xp_before = int(mastery[1]) if mastery else 0
                    mastery_xp = xp_before + mastery_xp_gain
                    mastery_stars = _stars_for_xp(mastery_xp)
                    self.connection.execute(
                        "INSERT INTO cooking_recipe_mastery"
                        "(user_id,recipe_name,times_cooked,mastery_xp,stars) VALUES (?,?,?,?,?) "
                        "ON CONFLICT(user_id,recipe_name) DO UPDATE SET "
                        "times_cooked=excluded.times_cooked,mastery_xp=excluded.mastery_xp,"
                        "stars=excluded.stars,updated_at=CURRENT_TIMESTAMP",
                        (
                            user_id, recipe_name, times_before + 1,
                            mastery_xp, mastery_stars,
                        ),
                    )

                self.connection.execute(
                    "UPDATE cooking_profiles SET reputation=reputation+?,"
                    "lifetime_reputation=lifetime_reputation+?,"
                    "recipe_pages=recipe_pages+?,tableware_fragments=tableware_fragments+?,"
                    "daily_favor_date=?,daily_favor_gained=?,daily_cook_date=?,"
                    "daily_cook_count=?,daily_energy_date=?,daily_energy_spent=?,"
                    "daily_completion_page_date=CASE WHEN ?=1 THEN ? "
                    "ELSE daily_completion_page_date END,"
                    "updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                    (
                        reputation_gain, reputation_gain,
                        pages_gained, fragments_gained,
                        today, favor_used, today, daily_count + 1,
                        today, energy_spent_after,
                        completion_page, today, user_id,
                    ),
                )
                settlement_meta = {"recipe": recipe_name, "destination": destination}
                self._record_cooking_asset(
                    user_id,
                    "reputation",
                    reputation_gain,
                    int(profile["reputation"]) + reputation_gain,
                    "cooking_settlement",
                    settlement_meta,
                )
                self._record_cooking_asset(
                    user_id,
                    "recipe_pages",
                    pages_gained,
                    int(profile["recipe_pages"]) + pages_gained,
                    "cooking_settlement",
                    settlement_meta,
                )
                self._record_cooking_asset(
                    user_id,
                    "tableware_fragments",
                    fragments_gained,
                    int(profile["tableware_fragments"]) + fragments_gained,
                    "cooking_settlement",
                    settlement_meta,
                )

                if fish_after != fish_before:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'fish_count',?,?, 'cooking_settlement',?)",
                        (
                            user_id, fish_after - fish_before, fish_after,
                            json.dumps({"recipe": recipe_name}, ensure_ascii=False),
                        ),
                    )
                if favor_after != favor_before:
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,'favorability',?,?, 'cooking_settlement',?)",
                        (
                            user_id, favor_after - favor_before, favor_after,
                            json.dumps({"recipe": recipe_name}, ensure_ascii=False),
                        ),
                    )
                for item_name, quantity in ingredients.items():
                    balance_after = inventory.count(item_name) + pantry.get(item_name, 0)
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'cooking_ingredient',?)",
                        (
                            user_id, f"inventory:{item_name}", -quantity, balance_after,
                            json.dumps({"recipe": recipe_name}, ensure_ascii=False),
                        ),
                    )
                for item_name, quantity in produced.items():
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'cooking_reward',?)",
                        (
                            user_id, f"inventory:{item_name}", quantity,
                            inventory.count(item_name),
                            json.dumps({"recipe": recipe_name}, ensure_ascii=False),
                        ),
                    )
                if weather_tool == "油封火绳":
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'cooking_weather_tool',?)",
                        (
                            user_id, f"durability:{weather_tool}", -1,
                            weather_tool_remaining,
                            json.dumps({"recipe": recipe_name}, ensure_ascii=False),
                        ),
                    )
                    if weather_tool_broken:
                        self.connection.execute(
                            "INSERT INTO asset_ledger"
                            "(user_id,asset_type,delta,balance_after,reason,metadata) "
                            "VALUES (?,?,?,?, 'cooking_weather_tool_depleted',?)",
                            (
                                user_id, f"inventory:{weather_tool}", -1,
                                weather_tool_inventory_remaining,
                                json.dumps(
                                    {"recipe": recipe_name}, ensure_ascii=False
                                ),
                            ),
                        )
                elif weather_tool == "防风炉心":
                    self.connection.execute(
                        "INSERT INTO asset_ledger"
                        "(user_id,asset_type,delta,balance_after,reason,metadata) "
                        "VALUES (?,?,?,?, 'cooking_weather_tool',?)",
                        (
                            user_id, f"durability:{weather_tool}", -1,
                            weather_tool_remaining,
                            json.dumps({"recipe": recipe_name}, ensure_ascii=False),
                        ),
                    )
                    if weather_tool_broken:
                        for item_name, delta in (
                            (weather_tool, -1), (f"[损坏的]{weather_tool}", 1)
                        ):
                            self.connection.execute(
                                "INSERT INTO asset_ledger"
                                "(user_id,asset_type,delta,balance_after,reason,metadata) "
                                "VALUES (?,?,?,?, 'cooking_weather_tool_broken',?)",
                                (
                                    user_id, f"inventory:{item_name}", delta,
                                    inventory.count(item_name),
                                    json.dumps({"recipe": recipe_name}, ensure_ascii=False),
                                ),
                            )

                details = {
                    "outcome": outcome,
                    "favor_gained": favor_gain,
                    "reputation_gained": reputation_gain,
                    "favor_overflow": favor_overflow,
                    "fish_gained": fish_after - fish_before,
                    "first_discoverer": first_discoverer,
                    "mastery_xp": mastery_xp,
                    "mastery_stars": mastery_stars,
                    "saved_by_angel": saved_by_angel,
                    "angel_remaining": angel_remaining,
                    "vigor_restored": vigor_restored,
                    "buff_name": buff_name,
                    "saved_reward_payload": saved_payload,
                    "energy_cost": energy_cost,
                    "energy_spent": energy_spent_after,
                    "energy_remaining": DAILY_KITCHEN_ENERGY - energy_spent_after,
                    "daily_completion_page": completion_page,
                    "weather_tool": weather_tool,
                    "weather_tool_remaining": weather_tool_remaining,
                    "weather_tool_broken": weather_tool_broken,
                    "weather_tool_inventory_remaining": weather_tool_inventory_remaining,
                    "weather_preparation_used": weather_preparation_used,
                    "weather_preparation_remaining": weather_preparation_remaining,
                }
                weather_name = str(plan.get("weather", ""))
                weather_heat = str(plan.get("weather_heat", ""))
                if weather_name and weather_heat:
                    self.connection.execute(
                        "INSERT INTO cooking_weather_notes"
                        "(user_id,weather,recipe_name,heat_choice,success_delta,"
                        "masterpiece_delta) VALUES (?,?,?,?,?,?) "
                        "ON CONFLICT(user_id,weather,recipe_name,heat_choice) "
                        "DO UPDATE SET success_delta=excluded.success_delta,"
                        "masterpiece_delta=excluded.masterpiece_delta,"
                        "last_seen_at=CURRENT_TIMESTAMP",
                        (
                            user_id, weather_name, recipe_name, weather_heat,
                            float(plan.get("weather_success_delta", 0.0)),
                            float(plan.get("weather_masterpiece_delta", 0.0)),
                        ),
                    )
                self.connection.execute(
                    "INSERT INTO cooking_settlements"
                    "(event_key,user_id,recipe_name,outcome,destination,details) "
                    "VALUES (?,?,?,?,?,?)",
                    (
                        event_key, user_id, recipe_name, outcome, destination,
                        json.dumps(details, ensure_ascii=False),
                    ),
                )
                self.connection.commit()
                return {
                    **details,
                    "favorability": favor_after,
                    "fish_count": fish_after,
                    "skill": skill_after,
                    "items_produced": dict(produced),
                    "pages_gained": pages_gained,
                    "tableware_fragments_gained": fragments_gained,
                    "daily_cook_count": daily_count + 1,
                }
            except Exception:
                self.connection.rollback()
                raise


class CookingService:
    ORDER_RECIPES = (
        "猫的报恩（烤鱼）", "山珍野菌汤", "蜜汁烤肉", "蜂蜜松饼",
        "元气满满鳗鱼饭", "盐烤秋刀鱼", "水晶龙虾饺", "海皇捞饭",
        "星露萝卜鱼汤", "暖阳番茄炖蟹", "月铃南瓜焗饭",
        "云絮莓果酱松饼", "潮汐玉米脆鱼排", "月影冬灯茶",
    )
    FURNITURE_COSTS = {1: 30, 2: 80, 3: 180, 4: 360, 5: 700}
    TABLEWARE_COSTS = {1: 5, 2: 10, 3: 18, 4: 30, 5: 50}

    def __init__(self, repository: CookingRepository):
        self.repository = repository

    @staticmethod
    def reward_multiplier(
        *, first_discoverer: bool, masterpiece: bool, favorite_flavor: bool,
    ) -> float:
        return (
            1.0
            + (1.0 if first_discoverer else 0.0)
            + (1.0 if masterpiece else 0.0)
            + (0.5 if favorite_flavor else 0.0)
        )

    @staticmethod
    def classify_roll(roll: float, success_rate: float) -> str:
        roll = min(1.0, max(0.0, float(roll)))
        success_rate = min(0.999999, max(0.0, float(success_rate)))
        if roll < success_rate:
            return "success"
        failure_position = (roll - success_rate) / (1.0 - success_rate)
        return "disaster" if failure_position >= 0.80 else "failure"

    def daily_orders(
        self,
        date_value: str | datetime.date,
        *,
        unlocked_recipes: Iterable[str] | None = None,
        user_id: str = "",
        recipe_difficulties: Mapping[str, int] | None = None,
        current_skill: int | None = None,
        weather_favored_recipes: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        date_text = (
            date_value.isoformat()
            if isinstance(date_value, datetime.date) else str(date_value)
        )
        eligible = list(self.ORDER_RECIPES)
        if unlocked_recipes is not None:
            unlocked = {str(name) for name in unlocked_recipes}
            eligible = [name for name in eligible if name in unlocked]
        if not eligible:
            return []
        difficulties = {
            str(name): max(0, int(value))
            for name, value in dict(recipe_difficulties or {}).items()
        }
        if current_skill is not None:
            eligible = [
                name for name in eligible
                if difficulties.get(name, 0) <= int(current_skill)
            ]
        if not eligible:
            return []
        seed_owner = str(user_id) if user_id else "global"
        scored = sorted(
            eligible,
            key=lambda name: hashlib.sha256(
                f"{date_text}:{seed_owner}:{name}".encode("utf-8")
            ).digest(),
        )
        chosen = list(scored[:3])
        weather_candidates = {
            str(name) for name in (weather_favored_recipes or ())
            if str(name) in eligible
        }
        weather_recipe = next(
            (name for name in scored if name in weather_candidates), ""
        )
        if weather_recipe and weather_recipe not in chosen:
            if len(chosen) >= 3:
                chosen[-1] = weather_recipe
            else:
                chosen.append(weather_recipe)
        orders = []
        for index, recipe_name in enumerate(chosen, start=1):
            difficulty = difficulties.get(recipe_name, 0)
            if difficulty <= 30:
                reputation, pages = 12, 1
                difficulty_label = "家常"
            elif difficulty <= 80:
                reputation, pages = 20, 2
                difficulty_label = "进阶"
            elif difficulty <= 140:
                reputation, pages = 30, 3
                difficulty_label = "高阶"
            else:
                reputation, pages = 42, 4
                difficulty_label = "珍馐"
            orders.append({
                "order_key": f"{date_text}:{index}:{recipe_name}",
                "recipe_name": recipe_name,
                "reputation": reputation,
                "pages": pages,
                "difficulty": difficulty,
                "difficulty_label": difficulty_label,
                "weather_order": bool(recipe_name == weather_recipe),
            })
        return orders

    def settle_attempt(self, **plan) -> dict[str, Any]:
        destination = str(plan.get("destination", "eat"))
        if destination == "order":
            today = str(plan.get("today") or datetime.date.today().isoformat())
            recipe_name = str(plan["recipe_name"])
            user_id = str(plan["user_id"])
            unlocked = self.repository._read_attribute(
                user_id, "unlocked_recipes", []
            )
            current_skill = int(
                self.repository._read_attribute(user_id, "cooking_skill", 0)
            )
            order = next(
                (
                    item
                    for item in self.daily_orders(
                        today,
                        unlocked_recipes=unlocked,
                        user_id=user_id,
                        recipe_difficulties=plan.get("order_difficulties"),
                        current_skill=current_skill,
                        weather_favored_recipes=plan.get(
                            "weather_order_recipes"
                        ),
                    )
                    if item["recipe_name"] == recipe_name
                ),
                None,
            )
            if order is None:
                raise CookingError("recipe is not requested by a current order")
            tableware_tier = int(
                self.repository.get_profile(str(plan["user_id"]))["tableware_tier"]
            )
            order = dict(order)
            order["reputation"] = math.floor(
                int(order["reputation"]) * (1.0 + tableware_tier * 0.10)
            )
            plan["order_reward"] = order
        return self.repository.settle_attempt(**plan)

    def upgrade_furniture(self, user_id: str) -> dict[str, int]:
        tier = int(self.repository.get_profile(user_id)["furniture_tier"])
        if tier >= 5:
            raise CookingError("furniture already at maximum tier")
        return self.repository.upgrade_furniture(
            user_id, self.FURNITURE_COSTS[tier + 1]
        )

    def upgrade_tableware(self, user_id: str) -> dict[str, int]:
        tier = int(self.repository.get_profile(user_id)["tableware_tier"])
        if tier >= 5:
            raise CookingError("tableware already at maximum tier")
        return self.repository.upgrade_tableware(
            user_id, self.TABLEWARE_COSTS[tier + 1]
        )

    def exchange_recipe_book(
        self,
        user_id: str,
        book_name: str,
        *,
        page_cost: int,
        reputation_required: int,
        recipes: Iterable[str],
    ) -> dict[str, Any]:
        return self.repository.exchange_recipe_book(
            user_id,
            book_name,
            page_cost,
            reputation_required,
            recipes,
        )

    def claim_milestones(
        self, user_id: str, milestones: Mapping[int, Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        return self.repository.claim_milestones(user_id, milestones)

    def learn_recipe_book(
        self, user_id: str, book_name: str, recipes: Iterable[str],
    ) -> dict[str, Any]:
        return self.repository.learn_recipe_book(user_id, book_name, recipes)

    def consume_saved_dish(
        self, *, user_id: str, event_key: str, recipe_name: str,
        base_favor: int, today: str | None = None,
    ) -> dict[str, Any]:
        return self.repository.consume_saved_dish(
            user_id=user_id,
            event_key=event_key,
            recipe_name=recipe_name,
            base_favor=base_favor,
            today=today or datetime.date.today().isoformat(),
        )

    def serve_saved_dish_to_greenhouse(self, **plan) -> dict[str, Any]:
        return self.repository.serve_saved_dish_to_greenhouse(**plan)

    def complete_weekly_banquet(
        self,
        *,
        user_id: str,
        week_key: str,
        recipe_names: Iterable[str],
    ) -> dict[str, Any]:
        return self.repository.complete_weekly_banquet(
            user_id=user_id,
            week_key=week_key,
            recipe_names=recipe_names,
        )

    def get_group_banquet(
        self, group_id: str, week_key: str,
    ) -> list[dict[str, Any]]:
        return self.repository.get_group_banquet(group_id, week_key)

    def contribute_group_banquet(self, **plan) -> dict[str, Any]:
        return self.repository.contribute_group_banquet(**plan)

    def settle_blind_cooking(self, **plan) -> dict[str, Any]:
        return self.repository.settle_blind_cooking(**plan)
