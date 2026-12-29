import asyncio
import hashlib
import logging
import os
import time

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

from config import (
    BOT_MODE,
    BOT_TOKEN,
    PORT,
    TMP_DIR,
    WEBHOOK_PATH,
    WEBHOOK_SECRET,
    WEBHOOK_URL,
)
import database as db
import handlers_admin
import handlers_user
from common import RateLimitMiddleware

logger = logging.getLogger(__name__)


def cleanup_old_tmp_files(max_age_hours: int = 6):
    """فایل‌های موقت باقی‌مانده از اجراهای قبلی (مثلاً بعد از کرش) را پاک می‌کند."""
    cutoff = time.time() - max_age_hours * 3600
    if not os.path.isdir(TMP_DIR):
        return
    for name in os.listdir(TMP_DIR):
        path = os.path.join(TMP_DIR, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass


async def _periodic_cleanup():
    while True:
        await asyncio.sleep(3600)
        cleanup_old_tmp_files()


def _build_bot_and_dispatcher() -> tuple[Bot, Dispatcher]:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN تنظیم نشده است. فایل .env یا متغیرهای محیطی را بررسی کنید.")

    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.middleware(RateLimitMiddleware())

    # ادمین باید اول رجیستر شود تا دستورات ادمین قبل از منوی عمومی گرفته شوند
    dp.include_router(handlers_admin.router)
    dp.include_router(handlers_user.router)
    return bot, dp


async def _setup_common(bot: Bot):
    await db.init_db()
    cleanup_old_tmp_files()
    await bot.set_my_commands([
        BotCommand(command="start", description="شروع و نمایش منوی شیشه‌ای"),
        BotCommand(command="menu", description="باز کردن منوی اصلی"),
        BotCommand(command="account", description="مشاهده حساب کاربری و سهمیه"),
        BotCommand(command="cancel", description="لغو عملیات جاری"),
    ])


def _get_webhook_secret() -> str:
    if WEBHOOK_SECRET:
        return WEBHOOK_SECRET
    return hashlib.sha256(f"tg-webhook:{BOT_TOKEN}".encode()).hexdigest()[:48]


def _should_use_webhook() -> bool:
    if BOT_MODE == "polling":
        return False
    if BOT_MODE == "webhook":
        return True
    return bool(WEBHOOK_URL)


def run_webhook():
    if not WEBHOOK_URL:
        raise RuntimeError("برای حالت Webhook باید WEBHOOK_URL یا RENDER_EXTERNAL_URL تنظیم شود.")

    bot, dp = _build_bot_and_dispatcher()
    secret_token = _get_webhook_secret()
    full_webhook_url = f"{WEBHOOK_URL}{WEBHOOK_PATH}"
    cleanup_task: asyncio.Task | None = None

    async def on_startup(bot: Bot):
        nonlocal cleanup_task
        await _setup_common(bot)
        cleanup_task = asyncio.create_task(_periodic_cleanup())
        await bot.set_webhook(
            url=full_webhook_url,
            secret_token=secret_token,
            drop_pending_updates=False,
        )
        logger.info("Webhook set to %s", full_webhook_url)

    async def on_shutdown(bot: Bot):
        if cleanup_task:
            cleanup_task.cancel()
        await db.close_db()

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    app = web.Application()

    async def healthz(_request: web.Request) -> web.Response:
        return web.Response(text="OK")

    app.router.add_get("/", healthz)
    app.router.add_get("/healthz", healthz)

    SimpleRequestHandler(
        dispatcher=dp,
        bot=bot,
        secret_token=secret_token,
    ).register(app, path=WEBHOOK_PATH)

    setup_application(app, dp, bot=bot)
    logger.info("Starting webhook server on 0.0.0.0:%s", PORT)
    web.run_app(app, host="0.0.0.0", port=PORT)


async def run_polling():
    bot, dp = _build_bot_and_dispatcher()
    await _setup_common(bot)
    cleanup_task = asyncio.create_task(_periodic_cleanup())
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        logger.info("Starting long polling...")
        await dp.start_polling(bot)
    finally:
        cleanup_task.cancel()
        await db.close_db()
        await bot.session.close()


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    if _should_use_webhook():
        run_webhook()
    else:
        asyncio.run(run_polling())


if __name__ == "__main__":
    main()
