from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from google import genai
from google.genai import types

from config import Settings

ANALYSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "direction_prediction": {"type": "string"},
        "buying_advice": {"type": "string"},
        "financial_analysis": {"type": "string"},
        "technical_analysis": {"type": "string"},
        "pattern_analysis": {"type": "string"},
        "news_social_analysis": {"type": "string"},
        "supply_chain_analysis": {"type": "string"},
        "bull_case": {"type": "string"},
        "bear_case": {"type": "string"},
        "watch_points": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 4,
            "maxItems": 4,
        },
        "risk_tip": {"type": "string"},
    },
    "required": [
        "summary",
        "direction_prediction",
        "buying_advice",
        "financial_analysis",
        "technical_analysis",
        "pattern_analysis",
        "news_social_analysis",
        "supply_chain_analysis",
        "bull_case",
        "bear_case",
        "watch_points",
        "risk_tip",
    ],
}


def _display_value(value: Any, suffix: str = "") -> str:
    if value is None or value == "":
        return "未知"
    if isinstance(value, float):
        return f"{value:.2f}{suffix}"
    return f"{value}{suffix}"


def _default_bundle(message: str) -> dict[str, Any]:
    return {
        "summary": message,
        "direction_prediction": "数据不足时，仅能给出基于历史行情与现有财务线索的情景判断。",
        "buying_advice": "当前更适合把它作为研究样本，结合量价、支撑位与风险承受能力再决定是否参与。",
        "financial_analysis": "财务维度暂无完整可用解读，请等待下一次缓存刷新。",
        "technical_analysis": "技术面暂无完整判断，请稍后刷新缓存后再查看。",
        "pattern_analysis": "形态识别结果暂不可用。",
        "news_social_analysis": "新闻与市场热度模块暂不可用。",
        "supply_chain_analysis": "产业链与供应链判断需要更多公司画像支持，当前仅作保守展示。",
        "bull_case": "若量价继续扩散并守住关键均线，短线情绪仍有延续空间。",
        "bear_case": "若冲高后量能回落并跌破支撑位，短线回撤风险会迅速放大。",
        "watch_points": ["量能是否延续", "支撑位是否失守", "财务趋势是否改善", "新闻热度是否降温"],
        "risk_tip": "以上内容仅供信息展示与研究参考，不构成任何投资建议。",
    }


def _coerce_watch_points(value: Any) -> list[str]:
    if isinstance(value, list):
        items = [str(item).strip() for item in value if str(item).strip()]
    elif isinstance(value, str):
        items = [
            segment.strip(" -•")
            for segment in re.split(r"[，,\n]+", value)
            if segment.strip()
        ]
    else:
        items = []

    while len(items) < 4:
        items.append("继续观察关键数据")
    return items[:4]


def _normalize_bundle(raw_bundle: dict[str, Any], fallback_message: str) -> dict[str, Any]:
    base = _default_bundle(fallback_message)
    base.update(
        {
            "summary": str(raw_bundle.get("summary") or base["summary"]).strip(),
            "direction_prediction": str(
                raw_bundle.get("direction_prediction") or base["direction_prediction"]
            ).strip(),
            "buying_advice": str(raw_bundle.get("buying_advice") or base["buying_advice"]).strip(),
            "financial_analysis": str(
                raw_bundle.get("financial_analysis") or base["financial_analysis"]
            ).strip(),
            "technical_analysis": str(
                raw_bundle.get("technical_analysis") or base["technical_analysis"]
            ).strip(),
            "pattern_analysis": str(
                raw_bundle.get("pattern_analysis") or base["pattern_analysis"]
            ).strip(),
            "news_social_analysis": str(
                raw_bundle.get("news_social_analysis") or base["news_social_analysis"]
            ).strip(),
            "supply_chain_analysis": str(
                raw_bundle.get("supply_chain_analysis") or base["supply_chain_analysis"]
            ).strip(),
            "bull_case": str(raw_bundle.get("bull_case") or base["bull_case"]).strip(),
            "bear_case": str(raw_bundle.get("bear_case") or base["bear_case"]).strip(),
            "watch_points": _coerce_watch_points(raw_bundle.get("watch_points")),
            "risk_tip": str(raw_bundle.get("risk_tip") or base["risk_tip"]).strip(),
        }
    )
    return base


class GeminiAnalyzer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.client = genai.Client(api_key=settings.gemini_api_key) if settings.gemini_api_key else None

    def is_enabled(self) -> bool:
        return self.client is not None

    async def analyze_stocks(self, stocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not stocks:
            return []

        if not self.is_enabled():
            placeholder = _default_bundle("未检测到 Gemini API Key，当前显示的是占位文案。")
            return [self._attach_bundle(stock, placeholder) for stock in stocks]

        semaphore = asyncio.Semaphore(max(1, self.settings.gemini_parallelism))
        tasks = [
            asyncio.create_task(self._analyze_one(stock, index + 1, len(stocks), semaphore))
            for index, stock in enumerate(stocks)
        ]
        return await asyncio.gather(*tasks)

    async def _analyze_one(
        self,
        stock: dict[str, Any],
        position: int,
        total: int,
        semaphore: asyncio.Semaphore,
    ) -> dict[str, Any]:
        async with semaphore:
            print(
                f"[AI] 正在分析 {stock.get('market_label', '未知')} "
                f"{stock.get('symbol', '')} ({position}/{total})",
                flush=True,
            )
            try:
                bundle = await asyncio.to_thread(self._generate_bundle, stock)
            except Exception as exc:
                bundle = _default_bundle(f"Gemini 分析暂时不可用：{str(exc)[:160]}")

            if self.settings.gemini_delay_seconds > 0:
                await asyncio.sleep(self.settings.gemini_delay_seconds)
            return self._attach_bundle(stock, bundle)

    def _attach_bundle(self, stock: dict[str, Any], bundle: dict[str, Any]) -> dict[str, Any]:
        item = dict(stock)
        item["analysis"] = bundle["summary"]
        item["detail_analysis"] = bundle
        item["analysis_model"] = self.settings.gemini_model if self.is_enabled() else ""
        item["analysis_thinking_level"] = self.settings.gemini_thinking_level
        return item

    def _generate_bundle(self, stock: dict[str, Any]) -> dict[str, Any]:
        assert self.client is not None

        prompt = self._build_prompt(stock)
        for max_tokens in (
            self.settings.gemini_max_output_tokens,
            self.settings.gemini_retry_max_output_tokens,
        ):
            response = self.client.models.generate_content(
                model=self.settings.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.2,
                    maxOutputTokens=max_tokens,
                    responseMimeType="application/json",
                    responseSchema=ANALYSIS_SCHEMA,
                    thinkingConfig=types.ThinkingConfig(
                        thinkingLevel=self.settings.gemini_thinking_level
                    ),
                    systemInstruction=(
                        "你是一名谨慎的中文股票研究助手。"
                        "所有输出必须使用简体中文。"
                        "只能根据我提供的结构化数据进行分析，不要杜撰外部事实。"
                        "可以给出方向预测和操作建议，但必须明确为情景判断，不能承诺收益或确定涨跌。"
                        "新闻与社交媒体分析只能基于给定新闻标题、热度和量价数据。"
                        "供应链分析如果数据有限，必须明确写出“基于主营业务与行业信息推断”。"
                        "不要输出 JSON 以外的任何文字。"
                    ),
                ),
            )

            text = self._extract_response_text(response)
            bundle = self._parse_bundle_text(text)
            if bundle is not None:
                return _normalize_bundle(bundle, "仅基于缓存行情、财务和新闻线索生成的 AI 简析。")

        return _default_bundle("Gemini 已调用成功，但未返回可解析的分析结果。")

    def _extract_response_text(self, response: Any) -> str:
        text = getattr(response, "text", None)
        if text:
            return str(text).strip()

        candidates = getattr(response, "candidates", None) or []
        for candidate in candidates:
            content = getattr(candidate, "content", None)
            parts = getattr(content, "parts", None) or []
            fragments = [
                str(getattr(part, "text", "")).strip()
                for part in parts
                if getattr(part, "text", "")
            ]
            if fragments:
                return "".join(fragments).strip()
        return ""

    def _parse_bundle_text(self, text: str) -> dict[str, Any] | None:
        if not text:
            return None

        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?", "", cleaned).strip()
            cleaned = re.sub(r"```$", "", cleaned).strip()

        try:
            payload = json.loads(cleaned)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", cleaned, re.DOTALL)
            if match:
                try:
                    payload = json.loads(match.group(0))
                except json.JSONDecodeError:
                    payload = self._recover_truncated_payload(cleaned)
            else:
                payload = self._recover_truncated_payload(cleaned)

        if not isinstance(payload, dict):
            return None
        return payload

    def _recover_truncated_payload(self, text: str) -> dict[str, Any] | None:
        ordered_keys = [
            "summary",
            "direction_prediction",
            "buying_advice",
            "financial_analysis",
            "technical_analysis",
            "pattern_analysis",
            "news_social_analysis",
            "supply_chain_analysis",
            "bull_case",
            "bear_case",
            "watch_points",
            "risk_tip",
        ]
        recovered: dict[str, Any] = {}

        for index, key in enumerate(ordered_keys):
            following_keys = ordered_keys[index + 1 :]
            boundary_pattern = "|".join(re.escape(next_key) for next_key in following_keys)
            if key == "watch_points":
                match = re.search(r'"watch_points"\s*:\s*\[(?P<value>.*?)(?:\]|$)', text, re.DOTALL)
                if not match:
                    continue
                recovered[key] = [
                    item.replace('\\"', '"').strip()
                    for item in re.findall(r'"(.*?)"', match.group("value"), re.DOTALL)
                    if item.strip()
                ]
                continue

            if boundary_pattern:
                pattern = (
                    rf'"{key}"\s*:\s*"(?P<value>.*?)(?=(?<!\\)"\s*,\s*"(?:{boundary_pattern})"|$)'
                )
            else:
                pattern = rf'"{key}"\s*:\s*"(?P<value>.*?)(?=(?<!\\)"\s*\}}|$)'

            match = re.search(pattern, text, re.DOTALL)
            if not match:
                continue

            value = match.group("value").strip()
            value = value.replace('\\"', '"').replace("\\n", " ").replace("\\t", " ")
            recovered[key] = value

        return recovered or None

    def _build_prompt(self, stock: dict[str, Any]) -> str:
        detail = stock.get("detail", {})
        summary = detail.get("summary", {})
        indicators = detail.get("indicators", {})
        levels = detail.get("levels", {})
        company_profile = detail.get("company_profile", {})
        financials = detail.get("financials", {})
        attention = detail.get("attention", {})
        news_items = detail.get("news", [])[:5]

        compact_context = {
            "股票基础信息": {
                "市场": stock.get("market_label", "未知"),
                "代码": stock.get("symbol", "未知"),
                "名称": stock.get("name", "未知"),
                "最新价": stock.get("price"),
                "当日涨跌幅": stock.get("change_percent"),
                "成交量": stock.get("volume"),
                "成交额": stock.get("turnover"),
            },
            "历史行情摘要": {
                "K线数量": summary.get("candle_count"),
                "起始日期": detail.get("listed_since"),
                "最新日期": detail.get("latest_date"),
                "收盘价": summary.get("last_close"),
                "5日收益率": summary.get("return_5d"),
                "20日收益率": summary.get("return_20d"),
                "60日收益率": summary.get("return_60d"),
                "120日收益率": summary.get("return_120d"),
                "250日收益率": summary.get("return_250d"),
                "上市以来收益率": summary.get("return_from_start"),
                "20日区间位置": summary.get("price_position_20d"),
                "60日区间位置": summary.get("price_position_60d"),
                "全历史区间位置": summary.get("price_position_all"),
                "20日量比": summary.get("volume_ratio_20d"),
                "20日年化波动率": summary.get("annualized_volatility_20d"),
            },
            "技术指标": {
                "MA5": indicators.get("ma5"),
                "MA10": indicators.get("ma10"),
                "MA20": indicators.get("ma20"),
                "MA60": indicators.get("ma60"),
                "MA120": indicators.get("ma120"),
                "MA250": indicators.get("ma250"),
                "MACD_DIF": indicators.get("macd_dif"),
                "MACD_DEA": indicators.get("macd_dea"),
                "MACD_HIST": indicators.get("macd_hist"),
                "RSI14": indicators.get("rsi14"),
                "布林上轨": indicators.get("boll_upper"),
                "布林中轨": indicators.get("boll_mid"),
                "布林下轨": indicators.get("boll_lower"),
                "ATR14": indicators.get("atr14"),
                "趋势偏向": indicators.get("trend_bias"),
            },
            "形态识别": detail.get("patterns", []),
            "支撑与压力": levels,
            "公司画像": {
                "公司名称": company_profile.get("company_name"),
                "所属行业": company_profile.get("industry"),
                "上市日期": company_profile.get("listed_date"),
                "成立日期": company_profile.get("founded_date"),
                "市场": company_profile.get("market"),
                "主营业务": company_profile.get("business"),
                "经营范围": company_profile.get("scope"),
                "公司简介": company_profile.get("description"),
            },
            "财务摘要": financials,
            "新闻与热度": {
                "热度": attention,
                "最近新闻": news_items,
            },
            "详情缺失提示": detail.get("detail_errors", []),
        }

        return (
            "请只输出一个 JSON 对象，字段必须严格为："
            "summary, direction_prediction, buying_advice, financial_analysis, technical_analysis, "
            "pattern_analysis, news_social_analysis, supply_chain_analysis, bull_case, bear_case, "
            "watch_points, risk_tip。\n"
            "输出要求：\n"
            "1. summary 控制在 38 到 60 个中文字符，适合首页卡片展示。\n"
            "2. direction_prediction 要明确写出未来 1 到 5 个交易日更偏向上涨、震荡还是回落，并说明核心依据。\n"
            "3. buying_advice 可以给出是否适合追涨、等待回踩、轻仓试探或观望等建议，但不能绝对化。\n"
            "4. financial_analysis 要结合收入、利润、ROE、资产负债率、现金或偿债线索。\n"
            "5. technical_analysis 要结合均线、MACD、RSI、布林带、波动率与支撑压力位。\n"
            "6. pattern_analysis 要解释给定形态意味着什么，不要只重复名称。\n"
            "7. news_social_analysis 只能基于给定新闻标题、热度榜和量价数据判断情绪强弱。\n"
            "8. supply_chain_analysis 若信息不足，必须明确写“基于主营业务与行业信息推断”。\n"
            "9. bull_case、bear_case、risk_tip 每项保持 40 到 90 个中文字符。\n"
            "10. watch_points 必须是 4 条简短中文观察项，每条不超过 18 个字。\n"
            "11. 不能保证涨跌，不能输出任何英文解释，不能引用未提供的外部报道。\n\n"
            f"分析上下文：\n{json.dumps(compact_context, ensure_ascii=False, indent=2)}"
        )
