from __future__ import annotations

from apscheduler.schedulers.blocking import BlockingScheduler

from config import get_settings
from fetcher import refresh_market_snapshot


def run_refresh(force: bool = True) -> None:
    payload = refresh_market_snapshot(force=force)
    print(
        f"[定时任务] 已完成缓存更新：{payload['generated_at_text']}，"
        f"缓存日期：{payload['data_date']}"
    )


def main() -> None:
    settings = get_settings()
    scheduler = BlockingScheduler(timezone=settings.timezone_name)
    scheduler.add_job(
        lambda: run_refresh(force=True),
        trigger="cron",
        hour=settings.refresh_hour,
        minute=settings.refresh_minute,
        id="daily-market-refresh",
        replace_existing=True,
    )

    print(
        f"定时任务已启动，将在每天 {settings.refresh_hour:02d}:{settings.refresh_minute:02d} "
        f"({settings.timezone_name}) 刷新缓存。"
    )

    if settings.scheduler_run_on_start:
        run_refresh(force=False)

    scheduler.start()


if __name__ == "__main__":
    main()
