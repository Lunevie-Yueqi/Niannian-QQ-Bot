"""跨插件能力注册表，用于解开直接导入依赖。"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

_services: dict[str, Callable[..., Any]] = {}


def register_service(name: str, service: Callable[..., Any]) -> None:
    if name in _services and _services[name] is not service:
        raise RuntimeError(f"service already registered: {name}")
    _services[name] = service


def get_service(name: str) -> Callable[..., Any]:
    try:
        return _services[name]
    except KeyError as error:
        raise RuntimeError(f"service is not available: {name}") from error
