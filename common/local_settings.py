"""读取本机配置；环境变量优先于项目目录中的 .env。"""
import json
import os
from pathlib import Path

from dotenv import dotenv_values


PROJECT_ROOT = Path(__file__).resolve().parents[1]
_file_values = dotenv_values(PROJECT_ROOT / ".env")


def get_setting(name: str, default: str = "") -> str:
    value = os.environ.get(name, _file_values.get(name))
    return default if value is None else str(value)


def get_json_setting(name: str, default):
    raw = get_setting(name)
    if not raw:
        return default
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError(f"{name} 必须是有效的 JSON 配置") from None
    if not isinstance(value, type(default)):
        raise ValueError(f"{name} 的配置类型不正确")
    return value
