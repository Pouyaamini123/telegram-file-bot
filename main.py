import asyncio
import logging
import os
import time

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from config import BOT_TOKEN, TMP_DIR
import database as db
import handlers_admin
import handlers_user
from common import RateLimitMiddleware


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


async def main():
    logging.basicConfig(level=logging.INFO)

    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN تنظیم نشده است. فایل .env را بررسی کنید.")

    await db.init_db()
    cleanup_old_tmp_files()

    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.middleware(RateLimitMiddleware())

    # ادمین باید اول رجیستر شود تا دستورات ادمین قبل از منوی عمومی گرفته شوند
    dp.include_router(handlers_admin.router)
    dp.include_router(handlers_user.router)

    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
