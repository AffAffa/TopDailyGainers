from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parent

MODEL_ALIASES = {
    "gemini3.1pro": "gemini-3.1-pro-preview",
    "gemini-3.1-pro": "gemini-3.1-pro-preview",
    "gemini-3.1-pro-preview": "gemini-3.1-pro-preview",
    "models/gemini-3.1-pro-preview": "gemini-3.1-pro-preview",
    "gemini3pro": "gemini-3-pro-preview",
    "gemini-3-pro": "gemini-3-pro-preview",
    "gemini-3-pro-preview": "gemini-3-pro-preview",
    "models/gemini-3-pro-preview": "gemini-3-pro-preview",
}


def _read_env_layers() -> tuple[dict[str, str], str]:
    example_values = {
        key: str(value).strip()
        for key, value in dotenv_values(BASE_DIR / ".env.example").items()
        if value is not None
    }
    env_values = {
        key: str(value).strip()
        for key, value in dotenv_values(BASE_DIR / ".env").items()
        if value is not None
    }

    merged: dict[str, str] = {}
    key_source = ""

    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        if example_values.get(name):
            merged[name] = example_values[name]
            key_source = ".env.example"

    for source_name, source_values in ((".env", env_values), ("environment", dict(os.environ))):
        for key, raw_value in source_values.items():
            value = str(raw_value).strip()
            if not value:
                continue
            merged[key] = value
            if key in {"GEMINI_API_KEY", "GOOGLE_API_KEY"}:
                key_source = source_name

    return merged, key_source


ENV_VALUES, API_KEY_SOURCE = _read_env_layers()


def _env_get(*names: str, default: str = "") -> str:
    for name in names:
        value = ENV_VALUES.get(name)
        if value:
            return value.strip()
    return default


def _read_int(*names: str, default: int) -> int:
    value = _env_get(*names)
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _read_float(*names: str, default: float) -> float:
    value = _env_get(*names)
    if not value:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _read_bool(*names: str, default: bool) -> bool:
    value = _env_get(*names)
    if not value:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def _normalize_model_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        return "gemini-3.1-pro-preview"
    return MODEL_ALIASES.get(cleaned.lower(), cleaned.removeprefix("models/"))


def _normalize_thinking_level(value: str) -> str:
    cleaned = value.strip().lower()
    if cleaned in {"low", "medium", "high"}:
        return cleaned
    return "high"


@dataclass(frozen=True)
class Settings:
    base_dir: Path
    template_dir: Path
    static_dir: Path
    data_dir: Path
    cache_file: Path
    timezone_name: str
    top_n: int
    history_days: int
    gemini_api_key: str
    gemini_api_key_source: str
    gemini_model: str
    gemini_delay_seconds: float
    gemini_thinking_level: str
    gemini_parallelism: int
    gemini_max_output_tokens: int
    gemini_retry_max_output_tokens: int
    http_timeout_seconds: int
    refresh_hour: int
    refresh_minute: int
    scheduler_run_on_start: bool
    user_agent: str


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    data_dir = BASE_DIR / "data"
    return Settings(
        base_dir=BASE_DIR,
        template_dir=BASE_DIR / "templates",
        static_dir=BASE_DIR / "static",
        data_dir=data_dir,
        cache_file=data_dir / "market_snapshot.json",
        timezone_name=_env_get("APP_TIMEZONE", default="Asia/Shanghai"),
        top_n=_read_int("TOP_N_PER_MARKET", default=10),
        history_days=_read_int("DETAIL_HISTORY_DAYS", default=240),
        gemini_api_key=_env_get("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        gemini_api_key_source=API_KEY_SOURCE,
        gemini_model=_normalize_model_name(_env_get("GEMINI_MODEL", default="gemini-3.1-pro-preview")),
        gemini_delay_seconds=_read_float("GEMINI_DELAY_SECONDS", default=1.2),
        gemini_thinking_level=_normalize_thinking_level(
            _env_get("GEMINI_THINKING_LEVEL", default="high")
        ),
        gemini_parallelism=max(1, _read_int("GEMINI_PARALLELISM", default=2)),
        gemini_max_output_tokens=_read_int("GEMINI_MAX_OUTPUT_TOKENS", default=4200),
        gemini_retry_max_output_tokens=_read_int("GEMINI_RETRY_MAX_OUTPUT_TOKENS", default=5200),
        http_timeout_seconds=_read_int("HTTP_TIMEOUT_SECONDS", default=20),
        refresh_hour=_read_int("REFRESH_HOUR", default=18),
        refresh_minute=_read_int("REFRESH_MINUTE", default=30),
        scheduler_run_on_start=_read_bool("SCHEDULER_RUN_ON_START", default=True),
        user_agent=_env_get(
            "HTTP_USER_AGENT",
            default=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/134.0.0.0 Safari/537.36"
            ),
        ),
    )
