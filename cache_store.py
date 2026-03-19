from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    from backports.zoneinfo import ZoneInfo

from config import get_settings


def get_local_now() -> datetime:
    settings = get_settings()
    return datetime.now(ZoneInfo(settings.timezone_name))


def get_local_date_text() -> str:
    return get_local_now().date().isoformat()


def ensure_data_dir() -> None:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)


def load_cache(path: Path | None = None) -> dict[str, Any] | None:
    settings = get_settings()
    cache_path = path or settings.cache_file
    if not cache_path.exists():
        return None
    try:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def save_cache(payload: dict[str, Any], path: Path | None = None) -> None:
    settings = get_settings()
    cache_path = path or settings.cache_file
    ensure_data_dir()
    cache_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def is_cache_fresh(payload: dict[str, Any] | None, target_date: str | None = None) -> bool:
    if not payload:
        return False
    return payload.get("data_date") == (target_date or get_local_date_text())


def format_local_datetime(value: str | None) -> str:
    if not value:
        return "--"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return value
    settings = get_settings()
    local_dt = parsed.astimezone(ZoneInfo(settings.timezone_name))
    return local_dt.strftime("%Y-%m-%d %H:%M")
