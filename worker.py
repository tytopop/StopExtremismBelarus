#!/usr/bin/env python3
"""
Worker процесс для фонового мониторинга подписок
Запускается отдельно от Flask
"""
import asyncio
import os
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from core.banned_resources import update_banned_cache
from core.subscription_monitor import monitor_all_users_once
from core.trigger_monitor import (
    enable_owner,
    start_trigger_listeners,
    stop_all_trigger_listeners,
)
from db.database import init_db
from utils.logger import monitor_logger
import signal
import sys

scheduler = AsyncIOScheduler()
shutdown_event = asyncio.Event()

# Чтение исходящих сообщений пользователей ради триггер-слов.
# По умолчанию ВЫКЛЮЧЕНО; включается только явным значением флага.
def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}

TRIGGER_MONITORING_ENABLED = _env_flag("TRIGGER_MONITORING_ENABLED")

def handle_shutdown(signum, frame):
    """Обработка Ctrl+C и kill"""
    monitor_logger.info("📛 Получен сигнал остановки")
    shutdown_event.set()

async def main():
    # Инициализация БД
    await init_db()
    monitor_logger.info("✅ База данных инициализирована")
    
    # Регистрация обработчиков сигналов
    signal.signal(signal.SIGINT, handle_shutdown)
    signal.signal(signal.SIGTERM, handle_shutdown)

    # Первый запуск - обновляем список сразу
    monitor_logger.info("🔄 Первоначальное обновление списка запрещённых ресурсов...")
    await update_banned_cache()

    # Планировщик: обновление списка в 00:05 и 12:05 каждый день
    scheduler.add_job(
        update_banned_cache,
        trigger=CronTrigger(hour="0,12", minute=5),
        id='update_banned_list',
        name='Обновление списка 2 раза в сутки',
        replace_existing=True
    )

    # Планировщик: проверка подписок каждые 10 минут
    scheduler.add_job(
        monitor_all_users_once,
        'interval',
        minutes=10,
        id='monitor_subscriptions',
        name='Периодическая проверка подписок',
        replace_existing=True
    )

    if TRIGGER_MONITORING_ENABLED:
        enable_owner()
        monitor_logger.warning(
            "⚠️ Триггер-мониторинг читает исходящие сообщения пользователей "
            "(включая личную переписку). Отключение: TRIGGER_MONITORING_ENABLED=0"
        )
        scheduler.add_job(
            start_trigger_listeners,
            'interval',
            minutes=5,
            id='refresh_trigger_listeners',
            name='Обновление слушателей триггеров',
            replace_existing=True,
        )
    else:
        monitor_logger.info(
            "ℹ️ Триггер-мониторинг выключен (по умолчанию). "
            "Включение: TRIGGER_MONITORING_ENABLED=1"
        )

    scheduler.start()
    monitor_logger.info("🚀 Планировщик запущен:")
    monitor_logger.info("   → Обновление списка: 00:05 и 12:05 ежедневно")
    monitor_logger.info("   → Проверка подписок: каждые 10 минут")
    if TRIGGER_MONITORING_ENABLED:
        monitor_logger.info("   → Мониторинг триггер-слов: в реальном времени")

    if TRIGGER_MONITORING_ENABLED:
        await start_trigger_listeners()

    # Держим процесс живым до получения сигнала
    try:
        await shutdown_event.wait()
    except KeyboardInterrupt:
        pass
    finally:
        monitor_logger.info("🛑 Остановка планировщиков...")
        await stop_all_trigger_listeners()
        scheduler.shutdown()
        monitor_logger.info("👋 Worker завершён")

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n👋 Пока!")
