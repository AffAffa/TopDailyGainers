from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from cache_store import format_local_datetime, load_cache
from config import get_settings
from fetcher import MARKET_DEFINITIONS

settings = get_settings()
app = FastAPI(title="每日涨幅榜", version="3.0.0")
app.mount("/static", StaticFiles(directory=settings.static_dir), name="static")
templates = Jinja2Templates(directory=str(settings.template_dir))


def _format_number(value: Any, digits: int = 2) -> str:
    if value is None or value == "":
        return "--"
    try:
        if isinstance(value, (int, float)):
            return f"{value:,.{digits}f}"
        return str(value)
    except Exception:
        return "--"


def _format_percent(value: Any) -> str:
    if value is None or value == "":
        return "--"
    try:
        return f"{float(value):.2f}%"
    except Exception:
        return str(value)


templates.env.filters["number"] = _format_number
templates.env.filters["percent"] = _format_percent
templates.env.filters["local_datetime"] = format_local_datetime


def _get_payload() -> dict[str, Any] | None:
    return load_cache(settings.cache_file)


def _build_market_cards(payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not payload:
        return []
    markets = payload.get("markets", {})
    return [markets[key] for key in MARKET_DEFINITIONS if key in markets]


def _find_stock(payload: dict[str, Any], market_key: str, symbol: str) -> dict[str, Any] | None:
    market = payload.get("markets", {}).get(market_key, {})
    for stock in market.get("stocks", []):
        if str(stock.get("symbol", "")).upper() == symbol.upper():
            return stock
    return None


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    payload = _get_payload()
    context = {
        "request": request,
        "payload": payload,
        "markets": _build_market_cards(payload),
        "refresh_time": f"{settings.refresh_hour:02d}:{settings.refresh_minute:02d}",
    }
    return templates.TemplateResponse("index.html", context)


@app.get("/stocks/{market_key}/{symbol}", response_class=HTMLResponse)
async def stock_detail(request: Request, market_key: str, symbol: str) -> HTMLResponse:
    payload = _get_payload()
    if not payload:
        raise HTTPException(status_code=404, detail="尚未生成缓存，请先运行抓取任务。")

    stock = _find_stock(payload, market_key, symbol)
    if not stock:
        raise HTTPException(status_code=404, detail="未找到对应股票。")

    market = payload["markets"].get(market_key, {})
    related = [
        item
        for item in market.get("stocks", [])
        if item.get("symbol") != stock.get("symbol")
    ][:4]
    detail = stock.get("detail", {})
    context = {
        "request": request,
        "payload": payload,
        "market": market,
        "stock": stock,
        "related_stocks": related,
        "chart_data": detail.get("candles", []),
        "history_summary": detail.get("summary", {}),
        "indicators": detail.get("indicators", {}),
        "levels": detail.get("levels", {}),
        "patterns": detail.get("patterns", []),
        "company_profile": detail.get("company_profile", {}),
        "financials": detail.get("financials", {}),
        "news_items": detail.get("news", []),
        "attention": detail.get("attention", {}),
        "default_chart_days": settings.history_days,
    }
    return templates.TemplateResponse("detail.html", context)


@app.get("/api/snapshot", response_class=JSONResponse)
async def snapshot() -> JSONResponse:
    payload = _get_payload() or {
        "generated_at": None,
        "data_date": None,
        "meta": {"errors": ["尚未生成缓存，请先运行抓取任务。"]},
        "markets": {},
    }
    return JSONResponse(content=payload)


@app.get("/api/stocks/{market_key}/{symbol}", response_class=JSONResponse)
async def stock_snapshot(market_key: str, symbol: str) -> JSONResponse:
    payload = _get_payload()
    if not payload:
        raise HTTPException(status_code=404, detail="尚未生成缓存，请先运行抓取任务。")

    stock = _find_stock(payload, market_key, symbol)
    if not stock:
        raise HTTPException(status_code=404, detail="未找到对应股票。")
    return JSONResponse(content=stock)


@app.get("/health", response_class=JSONResponse)
async def health() -> JSONResponse:
    payload = _get_payload()
    return JSONResponse(
        content={
            "status": "ok",
            "has_cache": payload is not None,
            "data_date": payload.get("data_date") if payload else None,
            "gemini_enabled": payload.get("meta", {}).get("gemini_enabled") if payload else False,
        }
    )
