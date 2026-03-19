from __future__ import annotations

import argparse
import asyncio
import copy
import time
from collections import OrderedDict, defaultdict
from datetime import date, datetime, timezone
from typing import Any, Callable

import akshare as ak
import requests
from bs4 import BeautifulSoup
from requests import Response

from ai_analyzer import GeminiAnalyzer
from cache_store import get_local_date_text, get_local_now, is_cache_fresh, load_cache, save_cache
from config import Settings, get_settings
from detail_builder import build_stock_detail

MARKET_DEFINITIONS: "OrderedDict[str, dict[str, Any]]" = OrderedDict(
    {
        "a_shares": {"title": "A股", "currency": "CNY"},
        "hk_shares": {"title": "港股", "currency": "HKD"},
        "us_shares": {"title": "美股", "currency": "USD"},
    }
)

YAHOO_GAINERS_API = "https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved"
YAHOO_GAINERS_HTML = "https://finance.yahoo.com/markets/stocks/gainers/"
YAHOO_CHART_API = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"


class MarketFetchError(RuntimeError):
    pass


def _clean_text(value: Any) -> str:
    text = str(value or "").strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text


def _normalize_symbol(raw_symbol: Any, market_key: str) -> str:
    symbol = _clean_text(raw_symbol)
    lower_symbol = symbol.lower()
    if market_key == "a_shares" and symbol.isdigit():
        return symbol.zfill(6)
    if market_key == "a_shares":
        for prefix in ("sh", "sz", "bj"):
            if lower_symbol.startswith(prefix) and symbol[2:].isdigit():
                return symbol[2:].zfill(6)
    if market_key == "hk_shares" and symbol.isdigit():
        return symbol.zfill(5)
    if market_key == "hk_shares" and lower_symbol.startswith("hk") and symbol[2:].isdigit():
        return symbol[2:].zfill(5)
    return symbol.upper() if market_key == "us_shares" else symbol


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        if "raw" in value:
            return _to_float(value["raw"])
        if "fmt" in value:
            return _to_float(value["fmt"])
    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip().replace(",", "").replace("%", "")
    if not text or text in {"--", "None", "nan"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _pick_column(columns: list[str], candidates: list[str]) -> str | None:
    for candidate in candidates:
        if candidate in columns:
            return candidate
    return None


def _stock_detail_path(market_key: str, symbol: str) -> str:
    return f"/stocks/{market_key}/{symbol}"


def _build_stock_record(
    market_key: str,
    symbol: Any,
    name: Any,
    price: Any,
    change_percent: Any,
    volume: Any,
    turnover: Any,
    currency: str,
) -> dict[str, Any]:
    normalized_symbol = _normalize_symbol(symbol, market_key)
    market_label = MARKET_DEFINITIONS[market_key]["title"]
    return {
        "market_key": market_key,
        "market_label": market_label,
        "symbol": normalized_symbol,
        "name": _clean_text(name) or normalized_symbol,
        "price": _to_float(price),
        "change_percent": _to_float(change_percent),
        "volume": _to_float(volume),
        "turnover": _to_float(turnover),
        "currency": currency,
        "rank": 0,
        "detail_path": _stock_detail_path(market_key, normalized_symbol),
        "analysis": "",
        "analysis_model": "",
        "analysis_thinking_level": "",
        "detail_analysis": {},
        "detail": {
            "candles": [],
            "summary": {},
            "indicators": {},
            "levels": {"support_levels": [], "resistance_levels": []},
            "patterns": [],
            "company_profile": {},
            "financials": {},
            "news": [],
            "attention": {},
            "supply_chain_basis": {},
            "history_source": "",
            "history_error": "",
            "latest_date": "",
            "listed_since": "",
            "detail_errors": [],
        },
    }


def _akshare_to_gainers(dataframe: Any, market_key: str, limit: int) -> list[dict[str, Any]]:
    if dataframe is None or dataframe.empty:
        raise MarketFetchError(f"{MARKET_DEFINITIONS[market_key]['title']}返回空数据。")

    columns = [str(column).strip() for column in dataframe.columns.tolist()]
    symbol_col = _pick_column(columns, ["代码", "symbol", "Symbol"])
    name_col = _pick_column(columns, ["名称", "中文名称", "name", "Name"])
    price_col = _pick_column(columns, ["最新价", "现价", "price", "Price"])
    change_col = _pick_column(columns, ["涨跌幅", "涨幅", "change_percent", "Change %"])
    volume_col = _pick_column(columns, ["成交量", "volume", "Volume"])
    turnover_col = _pick_column(columns, ["成交额", "amount", "Turnover", "成交额(元)"])

    required = {
        "代码": symbol_col,
        "名称": name_col,
        "最新价": price_col,
        "涨跌幅": change_col,
    }
    missing = [label for label, column in required.items() if not column]
    if missing:
        raise MarketFetchError(
            f"{MARKET_DEFINITIONS[market_key]['title']}缺少必要字段：{', '.join(missing)}。"
        )

    records = dataframe.to_dict(orient="records")
    stocks: list[dict[str, Any]] = []
    for row in records:
        stocks.append(
            _build_stock_record(
                market_key=market_key,
                symbol=row.get(symbol_col),
                name=row.get(name_col),
                price=row.get(price_col),
                change_percent=row.get(change_col),
                volume=row.get(volume_col) if volume_col else None,
                turnover=row.get(turnover_col) if turnover_col else None,
                currency=MARKET_DEFINITIONS[market_key]["currency"],
            )
        )

    valid_stocks = [
        stock
        for stock in stocks
        if stock["symbol"] and stock["change_percent"] is not None
    ]
    valid_stocks.sort(key=lambda item: item["change_percent"] or float("-inf"), reverse=True)

    for rank, stock in enumerate(valid_stocks[:limit], start=1):
        stock["rank"] = rank

    return valid_stocks[:limit]


def _request(url: str, settings: Settings, **kwargs: Any) -> Response:
    headers = kwargs.pop("headers", {})
    headers.setdefault("User-Agent", settings.user_agent)
    response = requests.get(
        url,
        timeout=settings.http_timeout_seconds,
        headers=headers,
        **kwargs,
    )
    response.raise_for_status()
    return response


def fetch_a_share_gainers(limit: int) -> list[dict[str, Any]]:
    fetchers: list[Callable[[], Any]] = []
    if hasattr(ak, "stock_zh_a_spot"):
        fetchers.append(ak.stock_zh_a_spot)
    if hasattr(ak, "stock_zh_a_spot_em"):
        fetchers.append(ak.stock_zh_a_spot_em)

    last_error: Exception | None = None
    for attempt in range(2):
        for fetcher in fetchers:
            try:
                dataframe = fetcher()
                return _akshare_to_gainers(dataframe, "a_shares", limit)
            except Exception as exc:
                last_error = exc
        if attempt == 0:
            time.sleep(1.2)

    raise MarketFetchError(f"A股数据抓取失败：{last_error or '未找到可用接口'}。")


def fetch_hk_share_gainers(limit: int) -> list[dict[str, Any]]:
    fetchers: list[Callable[[], Any]] = []
    if hasattr(ak, "stock_hk_spot"):
        fetchers.append(ak.stock_hk_spot)
    if hasattr(ak, "stock_hk_spot_em"):
        fetchers.append(ak.stock_hk_spot_em)
    if hasattr(ak, "stock_hk_main_board_spot_em"):
        fetchers.append(ak.stock_hk_main_board_spot_em)

    last_error: Exception | None = None
    for attempt in range(2):
        for fetcher in fetchers:
            try:
                dataframe = fetcher()
                return _akshare_to_gainers(dataframe, "hk_shares", limit)
            except Exception as exc:
                last_error = exc
        if attempt == 0:
            time.sleep(1.2)

    raise MarketFetchError(f"港股数据抓取失败：{last_error or '未找到可用接口'}。")


def _extract_yahoo_value(value: Any) -> Any:
    if isinstance(value, dict):
        if "raw" in value:
            return value["raw"]
        if "fmt" in value:
            return value["fmt"]
    return value


def _fetch_us_gainers_by_api(limit: int, settings: Settings) -> list[dict[str, Any]]:
    response = _request(
        YAHOO_GAINERS_API,
        settings,
        params={
            "formatted": "true",
            "scrIds": "day_gainers",
            "count": str(limit),
            "start": "0",
        },
    )
    payload = response.json()
    quotes = (
        payload.get("finance", {})
        .get("result", [{}])[0]
        .get("quotes", [])
    )
    if not quotes:
        raise MarketFetchError("Yahoo Finance API 未返回美股涨幅榜。")

    stocks: list[dict[str, Any]] = []
    for quote in quotes[:limit]:
        stock = _build_stock_record(
            market_key="us_shares",
            symbol=quote.get("symbol"),
            name=quote.get("shortName") or quote.get("longName") or quote.get("symbol"),
            price=_extract_yahoo_value(quote.get("regularMarketPrice")),
            change_percent=_extract_yahoo_value(quote.get("regularMarketChangePercent")),
            volume=_extract_yahoo_value(quote.get("regularMarketVolume")),
            turnover=None,
            currency="USD",
        )
        stocks.append(stock)

    for rank, stock in enumerate(stocks, start=1):
        stock["rank"] = rank
    return stocks


def _fetch_us_gainers_by_html(limit: int, settings: Settings) -> list[dict[str, Any]]:
    response = _request(YAHOO_GAINERS_HTML, settings)
    soup = BeautifulSoup(response.text, "html.parser")
    table = soup.find("table")
    if table is None:
        raise MarketFetchError("Yahoo Finance 页面中未找到涨幅榜表格。")

    body = table.find("tbody")
    if body is None:
        raise MarketFetchError("Yahoo Finance 页面表格缺少数据区域。")

    stocks: list[dict[str, Any]] = []
    for row in body.find_all("tr")[:limit]:
        cells = [cell.get_text(" ", strip=True) for cell in row.find_all("td")]
        if len(cells) < 6:
            continue
        stock = _build_stock_record(
            market_key="us_shares",
            symbol=cells[0],
            name=cells[1],
            price=cells[2],
            change_percent=cells[4],
            volume=cells[5] if len(cells) > 5 else None,
            turnover=None,
            currency="USD",
        )
        stocks.append(stock)

    if not stocks:
        raise MarketFetchError("Yahoo Finance 页面解析失败，未提取到股票。")

    for rank, stock in enumerate(stocks, start=1):
        stock["rank"] = rank
    return stocks


def fetch_us_share_gainers(limit: int, settings: Settings | None = None) -> list[dict[str, Any]]:
    current_settings = settings or get_settings()
    try:
        return _fetch_us_gainers_by_api(limit, current_settings)
    except Exception:
        return _fetch_us_gainers_by_html(limit, current_settings)


def _format_history_window(settings: Settings) -> tuple[str, str]:
    end_day = get_local_now().date()
    return "19900101", end_day.strftime("%Y%m%d")


def _candles_from_rows(
    rows: list[dict[str, Any]],
    date_key: str,
    open_key: str,
    high_key: str,
    low_key: str,
    close_key: str,
    volume_key: str | None,
) -> list[dict[str, Any]]:
    candles: list[dict[str, Any]] = []
    for row in rows:
        day = row.get(date_key)
        open_price = _to_float(row.get(open_key))
        high_price = _to_float(row.get(high_key))
        low_price = _to_float(row.get(low_key))
        close_price = _to_float(row.get(close_key))
        volume = _to_float(row.get(volume_key)) if volume_key else None

        if day in (None, "") or None in {open_price, high_price, low_price, close_price}:
            continue

        if isinstance(day, (datetime, date)):
            day_text = day.isoformat()
        else:
            day_text = str(day)

        candles.append(
            {
                "date": day_text,
                "open": open_price,
                "high": high_price,
                "low": low_price,
                "close": close_price,
                "volume": volume,
            }
        )

    candles.sort(key=lambda item: item["date"])
    return candles


def _infer_a_share_prefix(symbol: str) -> str:
    if symbol.startswith(("430", "440", "830", "831", "832", "833", "835", "836", "837", "838", "839", "870", "871", "872", "873", "874", "875", "876", "877", "878", "879", "920")) or symbol[:1] in {"4", "8"}:
        return "bj"
    if symbol.startswith(("5", "6", "9", "11")):
        return "sh"
    return "sz"


def _fetch_a_share_history(symbol: str, settings: Settings) -> tuple[list[dict[str, Any]], str]:
    start_date, end_date = _format_history_window(settings)
    prefixed_symbol = f"{_infer_a_share_prefix(symbol)}{symbol}"

    try:
        dataframe = ak.stock_zh_a_hist_tx(symbol=prefixed_symbol, start_date=start_date, end_date=end_date)
        candles = _candles_from_rows(
            dataframe.to_dict(orient="records"),
            "date",
            "open",
            "high",
            "low",
            "close",
            "amount",
        )
        if candles:
            return candles, "腾讯证券"
    except Exception:
        pass

    dataframe = ak.stock_zh_a_hist(
        symbol=symbol,
        period="daily",
        start_date=start_date,
        end_date=end_date,
        adjust="",
    )
    candles = _candles_from_rows(
        dataframe.to_dict(orient="records"),
        "日期",
        "开盘",
        "最高",
        "最低",
        "收盘",
        "成交量",
    )
    return candles, "东方财富"


def _fetch_hk_share_history(symbol: str, settings: Settings) -> tuple[list[dict[str, Any]], str]:
    start_date, end_date = _format_history_window(settings)

    try:
        dataframe = ak.stock_hk_daily(symbol=symbol)
        candles = _candles_from_rows(
            dataframe.to_dict(orient="records"),
            "date",
            "open",
            "high",
            "low",
            "close",
            "volume",
        )
        if candles:
            return candles, "新浪财经"
    except Exception:
        pass

    dataframe = ak.stock_hk_hist(
        symbol=symbol,
        period="daily",
        start_date=start_date,
        end_date=end_date,
        adjust="",
    )
    candles = _candles_from_rows(
        dataframe.to_dict(orient="records"),
        "日期",
        "开盘",
        "最高",
        "最低",
        "收盘",
        "成交量",
    )
    return candles, "东方财富"


def _fetch_us_share_history(symbol: str, settings: Settings) -> tuple[list[dict[str, Any]], str]:
    response = _request(
        YAHOO_CHART_API.format(symbol=symbol),
        settings,
        params={
            "range": "max",
            "interval": "1d",
            "includePrePost": "false",
            "events": "div,splits",
        },
    )
    payload = response.json()
    result = payload.get("chart", {}).get("result", [])
    if not result:
        raise MarketFetchError("Yahoo Finance 未返回 K 线数据。")

    chart = result[0]
    timestamps = chart.get("timestamp", []) or []
    quote = (chart.get("indicators", {}).get("quote", [{}]) or [{}])[0]

    candles: list[dict[str, Any]] = []
    for index, timestamp in enumerate(timestamps):
        open_price = _to_float((quote.get("open") or [None])[index])
        high_price = _to_float((quote.get("high") or [None])[index])
        low_price = _to_float((quote.get("low") or [None])[index])
        close_price = _to_float((quote.get("close") or [None])[index])
        volume = _to_float((quote.get("volume") or [None])[index])
        if None in {open_price, high_price, low_price, close_price}:
            continue

        day_text = datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat()
        candles.append(
            {
                "date": day_text,
                "open": open_price,
                "high": high_price,
                "low": low_price,
                "close": close_price,
                "volume": volume,
            }
        )

    if not candles:
        raise MarketFetchError("Yahoo Finance K 线解析失败。")
    return candles, "Yahoo Finance"


def _enrich_stock_with_detail(stock: dict[str, Any], settings: Settings) -> dict[str, Any]:
    item = dict(stock)
    detail = copy.deepcopy(stock.get("detail", {}))

    try:
        if stock["market_key"] == "a_shares":
            candles, source = _fetch_a_share_history(stock["symbol"], settings)
        elif stock["market_key"] == "hk_shares":
            candles, source = _fetch_hk_share_history(stock["symbol"], settings)
        else:
            candles, source = _fetch_us_share_history(stock["symbol"], settings)

        enriched_detail, detail_errors = build_stock_detail(stock, candles, source, settings)
        detail.update(enriched_detail)
        detail["detail_errors"] = detail_errors[:12]
    except Exception as exc:
        detail.update(
            {
                "candles": [],
                "summary": {},
                "indicators": {},
                "levels": {"support_levels": [], "resistance_levels": []},
                "patterns": [],
                "company_profile": {},
                "financials": {},
                "news": [],
                "attention": {},
                "supply_chain_basis": {},
                "history_source": "",
                "history_error": str(exc),
                "latest_date": "",
                "listed_since": "",
                "detail_errors": [],
            }
        )

    item["detail"] = detail
    return item


def _empty_market_payload(market_key: str, error: str | None = None) -> dict[str, Any]:
    info = MARKET_DEFINITIONS[market_key]
    return {
        "key": market_key,
        "title": info["title"],
        "currency": info["currency"],
        "status": "empty",
        "status_text": "暂无数据",
        "data_date": get_local_date_text(),
        "error": error or "",
        "stocks": [],
        "count": 0,
    }


def refresh_market_snapshot(force: bool = False) -> dict[str, Any]:
    settings = get_settings()
    cached = load_cache(settings.cache_file)
    target_date = get_local_date_text()

    if not force and is_cache_fresh(cached, target_date):
        return cached

    fresh_market_keys: list[str] = []
    fetch_errors: list[str] = []
    history_errors: list[str] = []
    detail_errors: list[str] = []
    markets: dict[str, dict[str, Any]] = {}
    pending_analysis: list[dict[str, Any]] = []

    fetchers: dict[str, Callable[[], list[dict[str, Any]]]] = {
        "a_shares": lambda: fetch_a_share_gainers(settings.top_n),
        "hk_shares": lambda: fetch_hk_share_gainers(settings.top_n),
        "us_shares": lambda: fetch_us_share_gainers(settings.top_n, settings),
    }

    for market_key in MARKET_DEFINITIONS:
        try:
            print(f"[抓取] 正在获取 {MARKET_DEFINITIONS[market_key]['title']} 涨幅榜...", flush=True)
            stocks = fetchers[market_key]()
            if not stocks:
                raise MarketFetchError("未返回任何股票。")

            enriched_stocks: list[dict[str, Any]] = []
            for index, stock in enumerate(stocks, start=1):
                print(
                    f"[K线] {stock['market_label']} {stock['symbol']} ({index}/{len(stocks)})",
                    flush=True,
                )
                enriched = _enrich_stock_with_detail(stock, settings)
                if enriched["detail"].get("history_error"):
                    history_errors.append(
                        f"{enriched['market_label']} {enriched['symbol']} K线获取失败："
                        f"{enriched['detail']['history_error']}"
                    )
                for error in enriched["detail"].get("detail_errors", [])[:3]:
                    detail_errors.append(f"{enriched['market_label']} {enriched['symbol']}：{error}")
                enriched_stocks.append(enriched)

            market_payload = _empty_market_payload(market_key)
            market_payload.update(
                {
                    "status": "fresh",
                    "status_text": "最新抓取",
                    "stocks": enriched_stocks,
                    "count": len(enriched_stocks),
                }
            )
            markets[market_key] = market_payload
            fresh_market_keys.append(market_key)
            pending_analysis.extend(enriched_stocks)
            print(
                f"[抓取] {MARKET_DEFINITIONS[market_key]['title']} 完成，共 {len(enriched_stocks)} 只股票。",
                flush=True,
            )
        except Exception as exc:
            error_text = str(exc)
            fetch_errors.append(f"{MARKET_DEFINITIONS[market_key]['title']}：{error_text}")
            previous_market = (cached or {}).get("markets", {}).get(market_key)
            if previous_market:
                market_payload = copy.deepcopy(previous_market)
                market_payload["status"] = "cached_fallback"
                market_payload["status_text"] = "沿用缓存"
                market_payload["error"] = error_text
                market_payload["count"] = len(market_payload.get("stocks", []))
                markets[market_key] = market_payload
            else:
                markets[market_key] = _empty_market_payload(market_key, error_text)

    if pending_analysis:
        print(f"[AI] 开始生成 {len(pending_analysis)} 只股票的分析...", flush=True)
        analyzer = GeminiAnalyzer(settings)
        analyzed_stocks = asyncio.run(analyzer.analyze_stocks(pending_analysis))
        grouped: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
        for stock in analyzed_stocks:
            grouped[stock["market_key"]].append(stock)
        for market_key, stocks in grouped.items():
            markets[market_key]["stocks"] = stocks
            markets[market_key]["count"] = len(stocks)
        print("[AI] 分析完成。", flush=True)

    generated_at = get_local_now().isoformat()
    payload = {
        "generated_at": generated_at,
        "generated_at_text": datetime.fromisoformat(generated_at).strftime("%Y-%m-%d %H:%M:%S"),
        "data_date": target_date,
        "meta": {
            "timezone": settings.timezone_name,
            "gemini_model": settings.gemini_model,
            "gemini_enabled": bool(settings.gemini_api_key),
            "gemini_key_source": settings.gemini_api_key_source,
            "gemini_thinking_level": settings.gemini_thinking_level,
            "top_n_per_market": settings.top_n,
            "history_days": settings.history_days,
            "errors": fetch_errors,
            "history_errors": history_errors[:12],
            "detail_errors": detail_errors[:18],
            "fresh_markets": fresh_market_keys,
        },
        "markets": markets,
    }

    save_cache(payload, settings.cache_file)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="抓取每日涨幅榜、K线缓存与 AI 分析。")
    parser.add_argument("--force", action="store_true", help="忽略当日缓存，重新抓取并分析。")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON。")
    args = parser.parse_args()

    payload = refresh_market_snapshot(force=args.force)
    if args.json:
        from json import dumps

        print(dumps(payload, ensure_ascii=False, indent=2))
        return

    print(f"缓存日期：{payload['data_date']}")
    print(f"生成时间：{payload['generated_at_text']}")
    print(f"Gemini 模型：{payload['meta']['gemini_model']}")
    print(f"推理强度：{payload['meta']['gemini_thinking_level']}")
    for market_key in MARKET_DEFINITIONS:
        market = payload["markets"][market_key]
        print(
            f"{market['title']} - {market['status_text']} - {market['count']} 条"
            + (f" - 错误：{market['error']}" if market.get("error") else "")
        )


if __name__ == "__main__":
    main()
