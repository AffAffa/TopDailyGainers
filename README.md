# 每日涨幅榜 Web 应用

这是一个基于 FastAPI 的轻量项目，用于抓取 A 股、港股、美股每日涨幅前十股票，缓存每只股票的简要行情、近 60 日 K 线与 Gemini 中文分析，并以中文网页展示结果。

## 主要能力

- 首页展示三地市场涨幅前十股票与 AI 简析
- 点击股票进入详情页，查看近 60 日 K 线、走势速览与更完整的 AI 推演
- 页面只读取缓存，不会在每次刷新页面时重复调用行情接口和 LLM 接口
- 抓取脚本和定时任务每天运行一次，独立更新缓存
- A 股与港股采用多数据源回退，尽量避免单一接口失败

## 项目结构

- `main.py`：FastAPI Web 服务
- `fetcher.py`：抓取涨幅榜、K 线并生成缓存
- `ai_analyzer.py`：调用 Gemini 官方 SDK，生成简体中文分析
- `scheduler.py`：按固定时间刷新缓存
- `templates/index.html`：首页模板
- `templates/detail.html`：详情页模板
- `static/styles.css`：页面样式
- `data/market_snapshot.json`：每日缓存文件

## Python 版本

请优先使用 Python 3.12。当前这台机器默认 `python` 是 3.8.8，而 Gemini 官方 SDK `google-genai` 更适合用较新的 Python 版本运行。

## Gemini 配置

推荐在项目根目录创建 `.env`，至少配置以下内容：

```env
GEMINI_API_KEY=你的 Gemini API Key
GEMINI_MODEL=gemini-3.1-pro-preview
GEMINI_THINKING_LEVEL=high
REFRESH_HOUR=18
REFRESH_MINUTE=30
```

说明：

- 代码会优先读取 `.env`
- 如果 `.env` 不存在，会尝试从 `.env.example` 读取 API Key 作为回退
- `GEMINI_API_KEY` 和 `GOOGLE_API_KEY` 都支持
- 常见别名如 `gemini3.1pro` 会自动归一化为 `gemini-3.1-pro-preview`

## 安装依赖

```bash
C:\Users\M3\AppData\Local\Programs\Python\Python312\python.exe -m pip install -r requirements.txt
```

## 手动生成缓存

```bash
C:\Users\M3\AppData\Local\Programs\Python\Python312\python.exe fetcher.py --force
```

成功后会在 `data/market_snapshot.json` 生成最新缓存。

## 启动定时任务

```bash
C:\Users\M3\AppData\Local\Programs\Python\Python312\python.exe scheduler.py
```

默认会在启动时检查并生成当日缓存，然后每天按 `.env` 中配置的时间再次刷新。

## 启动 Web 服务

```bash
C:\Users\M3\AppData\Local\Programs\Python\Python312\python.exe -m uvicorn main:app --reload
```

访问：

```text
http://127.0.0.1:8000
```

## 手动核对清单

- `.env` 中的 Gemini API Key 是否有效
- 首页顶部是否显示正确的 Gemini 模型与推理强度
- A 股、港股、美股是否都能展示数据
- 点击股票卡片后能否进入详情页
- 详情页的 K 线是否正常绘制
- `data/market_snapshot.json` 是否成功生成
- 页面文案是否全部为简体中文
- 页面刷新时是否没有重复触发行情抓取和 AI 分析
