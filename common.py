import time

from aiogram import Bot
from aiogram.types import Message

import database as db
from config import DAILY_FREE_MB, MIN_REQUEST_INTERVAL_SEC
from keyboards import join_channels_kb
from membership import get_not_joined_channels

_last_request_at: dict[int, float] = {}


def is_rate_limited(user_id: int) -> bool:
    """اگر کاربر خیلی سریع پشت‌سرهم درخواست بفرستد True برمی‌گرداند (برای جلوگیری از اسپم)."""
    now = time.monotonic()
    last = _last_request_at.get(user_id, 0)
    if now - last < MIN_REQUEST_INTERVAL_SEC:
        return True
    _last_request_at[user_id] = now
    return False


class RateLimitMiddleware:
    """میان‌افزار ساده برای جلوگیری از اسپم پیام توسط کاربران."""

    async def __call__(self, handler, event: Message, data: dict):
        user = getattr(event, "from_user", None)
        if user and is_rate_limited(user.id):
            return  # پیام نادیده گرفته می‌شود (بدون پاسخ) تا اسپم پردازش نشود
        return await handler(event, data)


async def ensure_access(message: Message, bot: Bot) -> bool:
    """بررسی می‌کند کاربر بن نشده و عضو کانال‌های اجباری است. در صورت مشکل پیام مناسب می‌فرستد و False برمی‌گرداند."""
    user = await db.get_user(message.from_user.id)
    if user and user["is_banned"]:
        await message.answer("⛔️ شما توسط ادمین مسدود شده‌اید.")
        return False

    not_joined = await get_not_joined_channels(bot, message.from_user.id)
    if not_joined:
        await message.answer(
            "برای استفاده از ربات ابتدا باید در کانال‌های زیر عضو شوید:",
            reply_markup=join_channels_kb(not_joined),
        )
        return False
    return True


def bytes_to_mb(size_bytes: int) -> float:
    return size_bytes / (1024 * 1024)


async def check_quota(user_id: int, needed_mb: float) -> tuple[bool, float]:
    remaining = await db.get_remaining_mb(user_id, DAILY_FREE_MB)
    return remaining >= needed_mb, remaining


def quota_exceeded_text(remaining: float) -> str:
    return (
        f"⛔️ حجم روزانه رایگان شما تمام شده است.\n"
        f"باقیمانده امروز: {remaining:.1f} مگابایت\n\n"
        f"برای ادامه استفاده می‌توانید از منوی «💳 خرید حجم» حجم اضافه خریداری کنید."
    )
