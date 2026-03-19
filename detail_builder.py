from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from statistics import mean
from typing import Any

import akshare as ak
import requests

from config import Settings

YAHOO_SEARCH_API = "https://query1.finance.yahoo.com/v1/finance/search"


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            if math.isnan(float(value)):
                return None
        except (TypeError, ValueError):
            return None
        return float(value)
    text = str(value).strip().replace(",", "").replace("%", "")
    if not text or text in {"--", "None", "nan", "NaN"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _to_text(value: Any) -> str:
    return str(value or "").strip()


def _iso_date(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = _to_text(value)
    if not text:
        return ""
    if " " in text:
        text = text.split(" ")[0]
    return text


def _safe_round(value: float | None, digits: int = 2) -> float | None:
    if value is None:
        return None
    return round(value, digits)


def _pct_change(current: float | None, previous: float | None) -> float | None:
    if current is None or previous in (None, 0):
        return None
    return round((current - previous) / previous * 100, 2)


def _pick_item(items: dict[str, Any], candidates: list[str]) -> Any:
    for candidate in candidates:
        if candidate in items and items[candidate] not in (None, "", "--"):
            return items[candidate]
    return None


def _sma(values: list[float], window: int) -> float | None:
    if len(values) < window:
        return None
    return sum(values[-window:]) / window


def _ema_series(values: list[float], span: int) -> list[float]:
    if not values:
        return []
    alpha = 2 / (span + 1)
    result = [values[0]]
    for value in values[1:]:
        result.append(alpha * value + (1 - alpha) * result[-1])
    return result


def _rsi(values: list[float], window: int) -> float | None:
    if len(values) <= window:
        return None
    gains: list[float] = []
    losses: list[float] = []
    for index in range(len(values) - window, len(values)):
        change = values[index] - values[index - 1]
        gains.append(max(change, 0))
        losses.append(abs(min(change, 0)))
    average_gain = sum(gains) / window
    average_loss = sum(losses) / window
    if average_loss == 0:
        return 100.0
    rs = average_gain / average_loss
    return 100 - (100 / (1 + rs))


def _atr(candles: list[dict[str, Any]], window: int = 14) -> float | None:
    if len(candles) <= window:
        return None
    true_ranges: list[float] = []
    for index in range(1, len(candles)):
        current = candles[index]
        previous_close = candles[index - 1]["close"]
        true_ranges.append(
            max(
                current["high"] - current["low"],
                abs(current["high"] - previous_close),
                abs(current["low"] - previous_close),
            )
        )
    if len(true_ranges) < window:
        return None
    return sum(true_ranges[-window:]) / window


def _volatility(candles: list[dict[str, Any]], window: int) -> float | None:
    if len(candles) <= window:
        return None
    returns: list[float] = []
    for index in range(len(candles) - window, len(candles)):
        previous_close = candles[index - 1]["close"]
        if previous_close == 0:
            continue
        returns.append((candles[index]["close"] - previous_close) / previous_close)
    if len(returns) < 2:
        return None
    avg = sum(returns) / len(returns)
    variance = sum((item - avg) ** 2 for item in returns) / (len(returns) - 1)
    return math.sqrt(variance) * math.sqrt(252) * 100


def _price_position(close: float, high: float | None, low: float | None) -> float | None:
    if high is None or low is None or high == low:
        return None
    return round((close - low) / (high - low) * 100, 2)


def build_history_summary(candles: list[dict[str, Any]]) -> dict[str, Any]:
    if not candles:
        return {}

    closes = [item["close"] for item in candles]
    highs = [item["high"] for item in candles]
    lows = [item["low"] for item in candles]
    last_close = closes[-1]

    def previous_close(window: int) -> float | None:
        if len(closes) <= window:
            return None
        return closes[-window - 1]

    recent_20 = candles[-20:] if len(candles) >= 20 else candles
    recent_60 = candles[-60:] if len(candles) >= 60 else candles
    recent_250 = candles[-250:] if len(candles) >= 250 else candles
    recent_10 = candles[-10:] if len(candles) >= 10 else candles

    recent_20_volumes = [item.get("volume") for item in recent_20 if item.get("volume") is not None]
    recent_60_volumes = [item.get("volume") for item in recent_60 if item.get("volume") is not None]
    avg_volume_20 = mean(recent_20_volumes) if recent_20_volumes else None
    latest_volume = candles[-1].get("volume")

    up_days_10 = 0
    down_days_10 = 0
    for index in range(1, len(recent_10)):
        if recent_10[index]["close"] >= recent_10[index - 1]["close"]:
            up_days_10 += 1
        else:
            down_days_10 += 1

    return {
        "candle_count": len(candles),
        "first_date": candles[0]["date"],
        "latest_date": candles[-1]["date"],
        "last_close": last_close,
        "return_5d": _pct_change(last_close, previous_close(5)),
        "return_20d": _pct_change(last_close, previous_close(20)),
        "return_60d": _pct_change(last_close, previous_close(60)),
        "return_120d": _pct_change(last_close, previous_close(120)),
        "return_250d": _pct_change(last_close, previous_close(250)),
        "return_from_start": _pct_change(last_close, closes[0]),
        "high_20d": max(item["high"] for item in recent_20),
        "low_20d": min(item["low"] for item in recent_20),
        "high_60d": max(item["high"] for item in recent_60),
        "low_60d": min(item["low"] for item in recent_60),
        "high_250d": max(item["high"] for item in recent_250),
        "low_250d": min(item["low"] for item in recent_250),
        "high_all": max(highs),
        "low_all": min(lows),
        "price_position_20d": _price_position(
            last_close,
            max(item["high"] for item in recent_20),
            min(item["low"] for item in recent_20),
        ),
        "price_position_60d": _price_position(
            last_close,
            max(item["high"] for item in recent_60),
            min(item["low"] for item in recent_60),
        ),
        "price_position_all": _price_position(last_close, max(highs), min(lows)),
        "avg_volume_20d": _safe_round(avg_volume_20, 2),
        "avg_volume_60d": _safe_round(mean(recent_60_volumes), 2) if recent_60_volumes else None,
        "volume_ratio_20d": _safe_round(latest_volume / avg_volume_20, 2) if avg_volume_20 and latest_volume else None,
        "up_days_10": up_days_10,
        "down_days_10": down_days_10,
        "annualized_volatility_20d": _safe_round(_volatility(candles, 20), 2),
    }


def build_indicator_snapshot(candles: list[dict[str, Any]]) -> dict[str, Any]:
    if not candles:
        return {}

    closes = [item["close"] for item in candles]
    ema12_series = _ema_series(closes, 12)
    ema26_series = _ema_series(closes, 26)
    dif_series = [fast - slow for fast, slow in zip(ema12_series, ema26_series)]
    dea_series = _ema_series(dif_series, 9)
    hist_series = [(dif - dea) * 2 for dif, dea in zip(dif_series, dea_series)]

    ma20 = _sma(closes, 20)
    ma60 = _sma(closes, 60)
    ma120 = _sma(closes, 120)
    ma250 = _sma(closes, 250)

    trend_bias = "震荡整理"
    if ma20 and ma60 and ma120:
        if ma20 > ma60 > ma120:
            trend_bias = "中期多头"
        elif ma20 < ma60 < ma120:
            trend_bias = "中期空头"

    boll_mid = ma20
    boll_upper = None
    boll_lower = None
    if len(closes) >= 20 and boll_mid is not None:
        sample = closes[-20:]
        variance = sum((item - boll_mid) ** 2 for item in sample) / len(sample)
        deviation = math.sqrt(variance)
        boll_upper = boll_mid + deviation * 2
        boll_lower = boll_mid - deviation * 2

    return {
        "ma5": _safe_round(_sma(closes, 5)),
        "ma10": _safe_round(_sma(closes, 10)),
        "ma20": _safe_round(ma20),
        "ma60": _safe_round(ma60),
        "ma120": _safe_round(ma120),
        "ma250": _safe_round(ma250),
        "ema12": _safe_round(ema12_series[-1] if ema12_series else None),
        "ema26": _safe_round(ema26_series[-1] if ema26_series else None),
        "macd_dif": _safe_round(dif_series[-1] if dif_series else None, 4),
        "macd_dea": _safe_round(dea_series[-1] if dea_series else None, 4),
        "macd_hist": _safe_round(hist_series[-1] if hist_series else None, 4),
        "rsi6": _safe_round(_rsi(closes, 6)),
        "rsi14": _safe_round(_rsi(closes, 14)),
        "boll_upper": _safe_round(boll_upper),
        "boll_mid": _safe_round(boll_mid),
        "boll_lower": _safe_round(boll_lower),
        "atr14": _safe_round(_atr(candles, 14)),
        "trend_bias": trend_bias,
    }


def build_support_resistance(
    candles: list[dict[str, Any]],
    indicators: dict[str, Any],
) -> dict[str, list[float]]:
    if not candles:
        return {"support_levels": [], "resistance_levels": []}

    recent_20 = candles[-20:] if len(candles) >= 20 else candles
    recent_60 = candles[-60:] if len(candles) >= 60 else candles
    supports = [
        _to_float(indicators.get("ma20")),
        _to_float(indicators.get("ma60")),
        min(item["low"] for item in recent_20),
        min(item["low"] for item in recent_60),
    ]
    resistances = [
        _to_float(indicators.get("ma20")),
        max(item["high"] for item in recent_20),
        max(item["high"] for item in recent_60),
        max(item["high"] for item in candles),
    ]

    def normalize(values: list[float | None]) -> list[float]:
        ordered: list[float] = []
        for value in sorted({round(item, 2) for item in values if item is not None}):
            if not ordered or abs(ordered[-1] - value) > 0.05:
                ordered.append(value)
        return ordered[:4]

    return {
        "support_levels": normalize(supports),
        "resistance_levels": normalize(resistances),
    }


def detect_patterns(
    candles: list[dict[str, Any]],
    indicators: dict[str, Any],
    summary: dict[str, Any],
) -> list[dict[str, Any]]:
    if len(candles) < 5:
        return []

    patterns: list[dict[str, Any]] = []
    latest = candles[-1]
    previous = candles[-2]
    closes = [item["close"] for item in candles]
    highs = [item["high"] for item in candles]
    lows = [item["low"] for item in candles]
    close = latest["close"]

    previous_20_high = max(highs[-21:-1]) if len(highs) > 20 else max(highs[:-1])
    previous_20_low = min(lows[-21:-1]) if len(lows) > 20 else min(lows[:-1])
    volume_ratio = _to_float(summary.get("volume_ratio_20d")) or 0

    if close > previous_20_high and volume_ratio >= 1.2:
        patterns.append(
            {
                "name": "放量突破",
                "signal": "bullish",
                "description": f"最新收盘价突破近20日高点，量比约 {volume_ratio:.2f} 倍。",
            }
        )
    elif close < previous_20_low:
        patterns.append(
            {
                "name": "跌破支撑",
                "signal": "bearish",
                "description": "最新收盘价跌破近20日低点，短线支撑正在承压。",
            }
        )

    ma20 = _to_float(indicators.get("ma20"))
    ma60 = _to_float(indicators.get("ma60"))
    ma120 = _to_float(indicators.get("ma120"))
    previous_ma20 = _sma(closes[:-1], 20)
    previous_ma60 = _sma(closes[:-1], 60)

    if ma20 and ma60 and previous_ma20 and previous_ma60:
        if previous_ma20 <= previous_ma60 and ma20 > ma60:
            patterns.append(
                {
                    "name": "均线金叉",
                    "signal": "bullish",
                    "description": "MA20 上穿 MA60，趋势修复信号增强。",
                }
            )
        elif previous_ma20 >= previous_ma60 and ma20 < ma60:
            patterns.append(
                {
                    "name": "均线死叉",
                    "signal": "bearish",
                    "description": "MA20 下穿 MA60，中期趋势转弱风险上升。",
                }
            )

    if ma20 and ma60 and ma120 and ma20 > ma60 > ma120:
        patterns.append(
            {
                "name": "多头排列",
                "signal": "bullish",
                "description": "MA20、MA60、MA120 依次向上，趋势结构偏强。",
            }
        )
    elif ma20 and ma60 and ma120 and ma20 < ma60 < ma120:
        patterns.append(
            {
                "name": "空头排列",
                "signal": "bearish",
                "description": "MA20、MA60、MA120 依次向下，趋势结构偏弱。",
            }
        )

    if volume_ratio >= 1.8:
        patterns.append(
            {
                "name": "量能异动",
                "signal": "neutral",
                "description": f"最新成交量约为20日均量的 {volume_ratio:.2f} 倍，资金活跃度明显抬升。",
            }
        )

    all_time_high = max(highs)
    if all_time_high and close >= all_time_high * 0.95:
        patterns.append(
            {
                "name": "接近历史高位",
                "signal": "neutral",
                "description": "股价靠近历史高位区间，若继续上攻需看量价配合。",
            }
        )

    full_range = latest["high"] - latest["low"]
    if full_range > 0:
        upper_shadow = latest["high"] - max(latest["open"], latest["close"])
        lower_shadow = min(latest["open"], latest["close"]) - latest["low"]
        body = abs(latest["close"] - latest["open"])
        if upper_shadow / full_range >= 0.45 and body / full_range <= 0.4:
            patterns.append(
                {
                    "name": "长上影",
                    "signal": "bearish",
                    "description": "最新K线长上影明显，高位抛压需要继续观察。",
                }
            )
        elif lower_shadow / full_range >= 0.45 and body / full_range <= 0.4:
            patterns.append(
                {
                    "name": "长下影",
                    "signal": "bullish",
                    "description": "最新K线长下影明显，低位承接力量有所增强。",
                }
            )

    if latest["close"] > previous["close"] and latest["low"] > previous["low"] and latest["high"] > previous["high"]:
        patterns.append(
            {
                "name": "高低点抬升",
                "signal": "bullish",
                "description": "最近一根K线高低点同步抬升，短线趋势延续性较好。",
            }
        )

    return patterns[:6]


def _map_item_value_frame(dataframe: Any) -> dict[str, Any]:
    if dataframe is None or dataframe.empty:
        return {}
    columns = [str(column) for column in dataframe.columns]
    if columns[:2] != ["item", "value"]:
        return {}
    return {
        _to_text(row.get("item")): row.get("value")
        for row in dataframe.to_dict(orient="records")
        if _to_text(row.get("item"))
    }


def _profile_from_a_share(symbol: str) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    profile: dict[str, Any] = {
        "company_name": "",
        "industry": "",
        "listed_date": "",
        "founded_date": "",
        "market": "",
        "website": "",
        "business": "",
        "scope": "",
        "description": "",
        "chairman": "",
        "address": "",
        "office": "",
        "market_cap": None,
        "pe_ratio": None,
        "pb_ratio": None,
        "source": "",
    }

    try:
        dataframe = ak.stock_profile_cninfo(symbol=symbol)
        if dataframe is not None and not dataframe.empty:
            row = dataframe.to_dict(orient="records")[0]
            profile.update(
                {
                    "company_name": _to_text(row.get("公司名称")),
                    "industry": _to_text(row.get("所属行业")),
                    "listed_date": _iso_date(row.get("上市日期")),
                    "founded_date": _iso_date(row.get("成立日期")),
                    "market": _to_text(row.get("所属市场")),
                    "website": _to_text(row.get("官方网站")),
                    "business": _to_text(row.get("主营业务")),
                    "scope": _to_text(row.get("经营范围")),
                    "description": _to_text(row.get("机构简介")),
                    "chairman": _to_text(row.get("法人代表")),
                    "address": _to_text(row.get("注册地址")),
                    "office": _to_text(row.get("办公地址")),
                    "source": "巨潮资讯",
                }
            )
    except Exception as exc:
        errors.append(f"A股公司资料获取失败：{exc}")

    try:
        info_map = _map_item_value_frame(ak.stock_individual_info_em(symbol=symbol))
        profile.update(
            {
                "market_cap": _to_float(
                    _pick_item(info_map, ["总市值", "总市值(元)", "总市值(亿)"])
                ),
                "pe_ratio": _to_float(_pick_item(info_map, ["市盈率", "市盈率-动态", "动态市盈率"])),
                "pb_ratio": _to_float(_pick_item(info_map, ["市净率"])),
            }
        )
        if not profile["company_name"]:
            profile["company_name"] = _to_text(_pick_item(info_map, ["股票简称"]))
    except Exception:
        # This endpoint is useful for market-cap style extras, but it is not
        # essential when the main company profile already exists.
        pass

    return profile, errors


def _profile_from_hk_share(symbol: str) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    profile: dict[str, Any] = {
        "company_name": "",
        "industry": "",
        "listed_date": "",
        "founded_date": "",
        "market": "香港交易所",
        "website": "",
        "business": "",
        "scope": "",
        "description": "",
        "chairman": "",
        "address": "",
        "office": "",
        "market_cap": None,
        "pe_ratio": None,
        "pb_ratio": None,
        "source": "",
    }

    try:
        dataframe = ak.stock_hk_company_profile_em(symbol=symbol)
        if dataframe is not None and not dataframe.empty:
            row = dataframe.to_dict(orient="records")[0]
            profile.update(
                {
                    "company_name": _to_text(row.get("公司名称")),
                    "industry": _to_text(row.get("所属行业")),
                    "founded_date": _iso_date(row.get("公司成立日期")),
                    "website": _to_text(row.get("公司网址")),
                    "description": _to_text(row.get("公司介绍")),
                    "chairman": _to_text(row.get("董事长")),
                    "office": _to_text(row.get("办公地址")),
                    "address": _to_text(row.get("注册地址")),
                    "source": "东方财富公司资料",
                }
            )
    except Exception as exc:
        errors.append(f"港股公司资料获取失败：{exc}")

    try:
        dataframe = ak.stock_hk_security_profile_em(symbol=symbol)
        if dataframe is not None and not dataframe.empty:
            row = dataframe.to_dict(orient="records")[0]
            profile.update(
                {
                    "listed_date": _iso_date(row.get("上市日期")),
                    "market": _to_text(row.get("交易所")) or profile["market"],
                }
            )
    except Exception as exc:
        errors.append(f"港股证券资料获取失败：{exc}")

    return profile, errors


def _profile_from_us_share(stock: dict[str, Any], settings: Settings) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    profile: dict[str, Any] = {
        "company_name": _to_text(stock.get("name")),
        "industry": "",
        "listed_date": "",
        "founded_date": "",
        "market": "美股",
        "website": "",
        "business": "",
        "scope": "",
        "description": "",
        "chairman": "",
        "address": "",
        "office": "",
        "market_cap": None,
        "pe_ratio": None,
        "pb_ratio": None,
        "source": "",
    }

    params = {
        "q": _to_text(stock.get("symbol")),
        "quotesCount": 1,
        "newsCount": 0,
        "enableFuzzyQuery": "false",
        "lang": "en-US",
        "region": "US",
    }
    headers = {
        "User-Agent": settings.user_agent,
        "Accept": "application/json,text/plain,*/*",
    }
    try:
        response = requests.get(
            YAHOO_SEARCH_API,
            params=params,
            timeout=settings.http_timeout_seconds,
            headers=headers,
        )
        response.raise_for_status()
        text = response.text.strip()
        if text.startswith("{"):
            payload = response.json()
            quote = (payload.get("quotes") or [{}])[0]
            profile.update(
                {
                    "company_name": _to_text(quote.get("shortname") or quote.get("longname"))
                    or profile["company_name"],
                    "industry": _to_text(
                        quote.get("sectorDisp")
                        or quote.get("industryDisp")
                        or quote.get("exchangeDisp")
                    ),
                    "market": _to_text(quote.get("exchangeDisp")) or profile["market"],
                    "source": "Yahoo Finance Search",
                }
            )
    except Exception as exc:
        errors.append(f"美股公司资料获取失败：{exc}")

    if not profile["description"]:
        profile["description"] = "当前数据源未提供完整公司简介，供应链与产业链判断将主要基于财务、行情与相关新闻线索。"
    return profile, errors


def fetch_company_profile(stock: dict[str, Any], settings: Settings) -> tuple[dict[str, Any], list[str]]:
    market_key = stock.get("market_key")
    symbol = _to_text(stock.get("symbol"))
    if market_key == "a_shares":
        return _profile_from_a_share(symbol)
    if market_key == "hk_shares":
        return _profile_from_hk_share(symbol)
    return _profile_from_us_share(stock, settings)


def _frame_to_sorted_records(dataframe: Any, date_key: str) -> list[dict[str, Any]]:
    if dataframe is None or dataframe.empty:
        return []
    records = dataframe.to_dict(orient="records")
    records.sort(key=lambda row: _iso_date(row.get(date_key)), reverse=True)
    return records


def _extract_report_amount(
    report_records: list[dict[str, Any]],
    date_key: str,
    item_key: str,
    amount_key: str,
    patterns: list[str],
) -> float | None:
    if not report_records:
        return None
    latest_date = _iso_date(report_records[0].get(date_key))
    latest_rows = [
        row
        for row in report_records
        if _iso_date(row.get(date_key)) == latest_date
    ]
    for pattern in patterns:
        for row in latest_rows:
            if pattern in _to_text(row.get(item_key)):
                return _to_float(row.get(amount_key))
    return None


def _summarize_a_share_financials(symbol: str) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    bundle: dict[str, Any] = {
        "latest_period": "",
        "latest_metrics": {},
        "history": [],
        "balance_sheet": {},
        "source": "",
    }

    try:
        abstract_df = ak.stock_financial_abstract(symbol=symbol)
        if abstract_df is not None and not abstract_df.empty:
            records = abstract_df.to_dict(orient="records")
            metric_map = {
                _to_text(row.get("指标")): row
                for row in records
                if _to_text(row.get("指标"))
            }
            period_columns = [
                _to_text(column)
                for column in abstract_df.columns
                if _to_text(column) not in {"选项", "指标"}
            ]
            period_columns = sorted(period_columns, reverse=True)
            latest_period = period_columns[0] if period_columns else ""
            history: list[dict[str, Any]] = []
            for period in period_columns[:4]:
                history.append(
                    {
                        "period": period,
                        "revenue": _to_float(metric_map.get("营业总收入", {}).get(period)),
                        "net_profit": _to_float(metric_map.get("归母净利润", {}).get(period)),
                    }
                )
            bundle.update(
                {
                    "latest_period": latest_period,
                    "history": history,
                    "latest_metrics": {
                        "revenue": _to_float(metric_map.get("营业总收入", {}).get(latest_period)),
                        "net_profit": _to_float(metric_map.get("归母净利润", {}).get(latest_period)),
                        "cash_flow": _to_float(
                            metric_map.get("经营活动产生的现金流量净额", {}).get(latest_period)
                        ),
                        "gross_margin": _to_float(metric_map.get("销售毛利率", {}).get(latest_period)),
                    },
                    "source": "同花顺财务摘要",
                }
            )
    except Exception as exc:
        errors.append(f"A股财务摘要获取失败：{exc}")

    try:
        indicator_df = ak.stock_financial_analysis_indicator(symbol=symbol, start_year="2022")
        indicator_records = _frame_to_sorted_records(indicator_df, "日期")
        if indicator_records:
            latest = indicator_records[0]
            bundle["latest_period"] = bundle["latest_period"] or _iso_date(latest.get("日期"))
            bundle["latest_metrics"].update(
                {
                    "revenue_growth": _to_float(latest.get("主营业务收入增长率(%)")),
                    "net_profit_growth": _to_float(latest.get("净利润增长率(%)")),
                    "roe": _to_float(latest.get("净资产收益率(%)")),
                    "roa": _to_float(latest.get("资产报酬率(%)")),
                    "debt_ratio": _to_float(latest.get("资产负债率(%)")),
                    "current_ratio": _to_float(latest.get("流动比率")),
                    "quick_ratio": _to_float(latest.get("速动比率")),
                }
            )
            history_extra = [
                {
                    "period": _iso_date(row.get("日期")),
                    "revenue_growth": _to_float(row.get("主营业务收入增长率(%)")),
                    "net_profit_growth": _to_float(row.get("净利润增长率(%)")),
                    "roe": _to_float(row.get("净资产收益率(%)")),
                    "debt_ratio": _to_float(row.get("资产负债率(%)")),
                }
                for row in indicator_records[:4]
            ]
            bundle["history"] = history_extra if not bundle["history"] else bundle["history"]
            bundle["source"] = "同花顺财务摘要 + 东方财富财务指标"
    except Exception as exc:
        errors.append(f"A股财务指标获取失败：{exc}")

    return bundle, errors


def _summarize_hk_financials(symbol: str) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    bundle: dict[str, Any] = {
        "latest_period": "",
        "latest_metrics": {},
        "history": [],
        "balance_sheet": {},
        "source": "东方财富港股财务",
    }

    try:
        indicator_df = ak.stock_financial_hk_analysis_indicator_em(symbol=symbol, indicator="年度")
        indicator_records = _frame_to_sorted_records(indicator_df, "REPORT_DATE")
        if indicator_records:
            latest = indicator_records[0]
            bundle.update(
                {
                    "latest_period": _iso_date(latest.get("REPORT_DATE")),
                    "latest_metrics": {
                        "revenue": _to_float(latest.get("OPERATE_INCOME")),
                        "revenue_growth": _to_float(latest.get("OPERATE_INCOME_YOY")),
                        "net_profit": _to_float(latest.get("HOLDER_PROFIT")),
                        "net_profit_growth": _to_float(latest.get("HOLDER_PROFIT_YOY")),
                        "eps": _to_float(latest.get("BASIC_EPS")),
                        "gross_margin": _to_float(latest.get("GROSS_PROFIT_RATIO")),
                        "roe": _to_float(latest.get("ROE_AVG")),
                        "roa": _to_float(latest.get("ROA")),
                        "debt_ratio": _to_float(latest.get("DEBT_ASSET_RATIO")),
                        "current_ratio": _to_float(latest.get("CURRENT_RATIO")),
                    },
                    "history": [
                        {
                            "period": _iso_date(row.get("REPORT_DATE")),
                            "revenue": _to_float(row.get("OPERATE_INCOME")),
                            "revenue_growth": _to_float(row.get("OPERATE_INCOME_YOY")),
                            "net_profit": _to_float(row.get("HOLDER_PROFIT")),
                            "net_profit_growth": _to_float(row.get("HOLDER_PROFIT_YOY")),
                            "roe": _to_float(row.get("ROE_AVG")),
                            "debt_ratio": _to_float(row.get("DEBT_ASSET_RATIO")),
                        }
                        for row in indicator_records[:4]
                    ],
                }
            )
    except Exception as exc:
        errors.append(f"港股财务指标获取失败：{exc}")

    try:
        report_df = ak.stock_financial_hk_report_em(stock=symbol, symbol="资产负债表", indicator="年度")
        report_records = _frame_to_sorted_records(report_df, "REPORT_DATE")
        bundle["balance_sheet"] = {
            "cash": _extract_report_amount(
                report_records,
                "REPORT_DATE",
                "STD_ITEM_NAME",
                "AMOUNT",
                ["现金及现金等价物", "现金及等价物"],
            ),
            "total_assets": _extract_report_amount(
                report_records,
                "REPORT_DATE",
                "STD_ITEM_NAME",
                "AMOUNT",
                ["资产总计", "总资产"],
            ),
            "total_liabilities": _extract_report_amount(
                report_records,
                "REPORT_DATE",
                "STD_ITEM_NAME",
                "AMOUNT",
                ["负债总计", "总负债"],
            ),
            "equity": _extract_report_amount(
                report_records,
                "REPORT_DATE",
                "STD_ITEM_NAME",
                "AMOUNT",
                ["权益总计", "股东权益", "总权益"],
            ),
        }
    except Exception as exc:
        errors.append(f"港股资产负债表获取失败：{exc}")

    return bundle, errors


def _summarize_us_financials(symbol: str) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    bundle: dict[str, Any] = {
        "latest_period": "",
        "latest_metrics": {},
        "history": [],
        "balance_sheet": {},
        "source": "东方财富美股财务",
    }

    try:
        indicator_df = ak.stock_financial_us_analysis_indicator_em(symbol=symbol, indicator="年报")
        indicator_records = _frame_to_sorted_records(indicator_df, "REPORT_DATE")
        if indicator_records:
            latest = indicator_records[0]
            bundle.update(
                {
                    "latest_period": _iso_date(latest.get("REPORT_DATE")),
                    "latest_metrics": {
                        "revenue": _to_float(latest.get("OPERATE_INCOME")),
                        "revenue_growth": _to_float(latest.get("OPERATE_INCOME_YOY")),
                        "net_profit": _to_float(latest.get("PARENT_HOLDER_NETPROFIT")),
                        "net_profit_growth": _to_float(latest.get("PARENT_HOLDER_NETPROFIT_YOY")),
                        "eps": _to_float(latest.get("BASIC_EPS")),
                        "gross_margin": _to_float(latest.get("GROSS_PROFIT_RATIO")),
                        "roe": _to_float(latest.get("ROE_AVG")),
                        "roa": _to_float(latest.get("ROA")),
                        "debt_ratio": _to_float(latest.get("DEBT_ASSET_RATIO")),
                        "current_ratio": _to_float(latest.get("CURRENT_RATIO")),
                    },
                    "history": [
                        {
                            "period": _iso_date(row.get("REPORT_DATE")),
                            "revenue": _to_float(row.get("OPERATE_INCOME")),
                            "revenue_growth": _to_float(row.get("OPERATE_INCOME_YOY")),
                            "net_profit": _to_float(row.get("PARENT_HOLDER_NETPROFIT")),
                            "net_profit_growth": _to_float(row.get("PARENT_HOLDER_NETPROFIT_YOY")),
                            "roe": _to_float(row.get("ROE_AVG")),
                            "debt_ratio": _to_float(row.get("DEBT_ASSET_RATIO")),
                        }
                        for row in indicator_records[:4]
                    ],
                }
            )
    except Exception as exc:
        errors.append(f"美股财务指标获取失败：{exc}")

    try:
        report_df = ak.stock_financial_us_report_em(stock=symbol, symbol="资产负债表", indicator="年报")
        report_records = _frame_to_sorted_records(report_df, "REPORT_DATE")
        bundle["balance_sheet"] = {
            "cash": _extract_report_amount(
                report_records,
                "REPORT_DATE",
                "ITEM_NAME",
                "AMOUNT",
                ["现金及现金等价物"],
            ),
            "total_assets": _extract_report_amount(
                report_records,
                "REPORT_DATE",
                "ITEM_NAME",
                "AMOUNT",
                ["资产总计", "总资产"],
            ),
            "total_liabilities": _extract_report_amount(
                report_records,
                "REPORT_DATE",
                "ITEM_NAME",
                "AMOUNT",
                ["负债合计", "负债总计", "总负债"],
            ),
            "equity": _extract_report_amount(
                report_records,
                "REPORT_DATE",
                "ITEM_NAME",
                "AMOUNT",
                ["股东权益", "权益总计", "总权益"],
            ),
        }
    except Exception as exc:
        errors.append(f"美股资产负债表获取失败：{exc}")

    return bundle, errors


def fetch_financials(stock: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    market_key = stock.get("market_key")
    symbol = _to_text(stock.get("symbol"))
    if market_key == "a_shares":
        return _summarize_a_share_financials(symbol)
    if market_key == "hk_shares":
        return _summarize_hk_financials(symbol)
    return _summarize_us_financials(symbol)


def _hot_rank_from_a_share(symbol: str) -> dict[str, Any]:
    prefix = "SH" if symbol.startswith(("5", "6", "9", "11")) else "SZ"
    info_map = _map_item_value_frame(ak.stock_hot_rank_latest_em(symbol=f"{prefix}{symbol}"))
    all_count = _to_float(info_map.get("marketAllCount"))
    rank = _to_float(info_map.get("rank"))
    percentile = None
    if all_count and rank:
        percentile = round((all_count - rank + 1) / all_count * 100, 2)
    return {
        "rank": int(rank) if rank is not None else None,
        "rank_change": int(_to_float(info_map.get("rankChange")) or 0),
        "historical_rank_jump": int(_to_float(info_map.get("hisRankChange")) or 0),
        "heat_percentile": percentile,
        "source": "东方财富热度榜",
    }


def _hot_rank_from_hk_share(symbol: str) -> dict[str, Any]:
    info_map = _map_item_value_frame(ak.stock_hk_hot_rank_latest_em(symbol=symbol))
    all_count = _to_float(info_map.get("marketAllCount"))
    rank = _to_float(info_map.get("rank"))
    percentile = None
    if all_count and rank:
        percentile = round((all_count - rank + 1) / all_count * 100, 2)
    return {
        "rank": int(rank) if rank is not None else None,
        "rank_change": int(_to_float(info_map.get("rankChange")) or 0),
        "historical_rank_jump": int(_to_float(info_map.get("hisRankChange")) or 0),
        "heat_percentile": percentile,
        "source": "东方财富热度榜",
    }


def _heat_label(volume_ratio: float | None, news_count: int, percentile: float | None) -> str:
    score = 0
    if volume_ratio and volume_ratio >= 2:
        score += 2
    elif volume_ratio and volume_ratio >= 1.3:
        score += 1
    if news_count >= 5:
        score += 2
    elif news_count >= 2:
        score += 1
    if percentile and percentile >= 90:
        score += 2
    elif percentile and percentile >= 70:
        score += 1
    if score >= 4:
        return "高"
    if score >= 2:
        return "中"
    return "低"


def fetch_news_bundle(
    stock: dict[str, Any],
    summary: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    symbol = _to_text(stock.get("symbol"))
    bundle: dict[str, Any] = {
        "items": [],
        "attention": {
            "heat_label": "低",
            "news_count": 0,
            "recent_news_count_14d": 0,
            "hot_rank": None,
            "hot_rank_change": None,
            "heat_percentile": None,
            "volume_ratio_20d": summary.get("volume_ratio_20d"),
            "source": "新闻标题与成交量代理",
        },
        "source": "",
    }

    try:
        dataframe = ak.stock_news_em(symbol=symbol)
        records = dataframe.to_dict(orient="records") if dataframe is not None else []
        items: list[dict[str, Any]] = []
        cutoff = datetime.now() - timedelta(days=14)
        recent_count = 0
        for row in records[:8]:
            published_at = _to_text(row.get("发布时间"))
            try:
                published_dt = datetime.fromisoformat(published_at)
            except ValueError:
                published_dt = None
            if published_dt and published_dt >= cutoff:
                recent_count += 1
            items.append(
                {
                    "title": _to_text(row.get("新闻标题")),
                    "summary": _to_text(row.get("新闻内容")),
                    "source": _to_text(row.get("文章来源")),
                    "published_at": published_at,
                    "url": _to_text(row.get("新闻链接")),
                }
            )
        bundle["items"] = items
        bundle["source"] = "东方财富新闻"
        bundle["attention"]["news_count"] = len(items)
        bundle["attention"]["recent_news_count_14d"] = recent_count
    except Exception:
        pass

    try:
        hot_rank: dict[str, Any] = {}
        if stock.get("market_key") == "a_shares":
            hot_rank = _hot_rank_from_a_share(symbol)
        elif stock.get("market_key") == "hk_shares":
            hot_rank = _hot_rank_from_hk_share(symbol)
        bundle["attention"].update(
            {
                "hot_rank": hot_rank.get("rank"),
                "hot_rank_change": hot_rank.get("rank_change"),
                "heat_percentile": hot_rank.get("heat_percentile"),
                "source": hot_rank.get("source") or bundle["attention"]["source"],
            }
        )
    except Exception as exc:
        errors.append(f"热度数据获取失败：{exc}")

    bundle["attention"]["heat_label"] = _heat_label(
        _to_float(summary.get("volume_ratio_20d")),
        int(bundle["attention"]["recent_news_count_14d"]),
        _to_float(bundle["attention"].get("heat_percentile")),
    )
    return bundle, errors


def build_stock_detail(
    stock: dict[str, Any],
    candles: list[dict[str, Any]],
    history_source: str,
    settings: Settings,
) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    summary = build_history_summary(candles)
    indicators = build_indicator_snapshot(candles)
    levels = build_support_resistance(candles, indicators)
    patterns = detect_patterns(candles, indicators, summary)

    company_profile, company_errors = fetch_company_profile(stock, settings)
    errors.extend(company_errors)

    financials, financial_errors = fetch_financials(stock)
    errors.extend(financial_errors)

    news_bundle, news_errors = fetch_news_bundle(stock, summary)
    errors.extend(news_errors)

    detail = {
        "candles": candles,
        "summary": summary,
        "indicators": indicators,
        "levels": levels,
        "patterns": patterns,
        "company_profile": company_profile,
        "financials": financials,
        "news": news_bundle.get("items", []),
        "attention": news_bundle.get("attention", {}),
        "supply_chain_basis": {
            "industry": company_profile.get("industry"),
            "business": company_profile.get("business"),
            "description": company_profile.get("description"),
            "news_titles": [item.get("title") for item in news_bundle.get("items", [])[:5]],
        },
        "history_source": history_source,
        "history_error": "",
        "latest_date": candles[-1]["date"] if candles else "",
        "listed_since": candles[0]["date"] if candles else company_profile.get("listed_date", ""),
        "detail_errors": errors[:12],
    }
    return detail, errors
