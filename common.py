import time

from aiogram import Bot
from aiogram.types import Message, CallbackQuery

import database as db
from config import INITIAL_FREE_MB, MIN_REQUEST_INTERVAL_SEC
from keyboards import join_channels_kb
from membership import get_not_joined_channels

_last_request_at: dict[int, float] = {}
_allowed_media_groups: dict[tuple[int, str], float] = {}

_MEDIA_GROUP_TTL_SEC = 60.0
_BYPASS_TEXTS = {
    "❌ لغو عملیات",
    "/cancel",
    "✅ پایان و ساخت PDF",
    "🗑 پاک کردن عکس‌ها",
    "🏠 منوی اصلی",
    "👤 حساب من",
}


def is_rate_limited(user_id: int) -> bool:
    """اگر کاربر خیلی سریع پشت‌سرهم درخواست بفرستد True برمی‌گرداند (برای جلوگیری از اسپم)."""
    now = time.monotonic()
    last = _last_request_at.get(user_id, 0)
    if now - last < MIN_REQUEST_INTERVAL_SEC:
        return True
    _last_request_at[user_id] = now
    return False


def _prune_media_groups(now: float):
    if len(_allowed_media_groups) > 500:
        expired = [k for k, ts in _allowed_media_groups.items() if now - ts > _MEDIA_GROUP_TTL_SEC]
        for k in expired:
            _allowed_media_groups.pop(k, None)


class RateLimitMiddleware:
    """میان‌افزار ساده برای جلوگیری از اسپم پیام توسط کاربران (با پشتیبانی از آلبوم چندتایی)."""

    async def __call__(self, handler, event: Message, data: dict):
        user = getattr(event, "from_user", None)
        if not user:
            return await handler(event, data)

        # دکمه‌های کنترلی/لغو هرگز نباید به خاطر محدودیت نرخ نادیده گرفته شوند
        if getattr(event, "text", None) in _BYPASS_TEXTS:
            return await handler(event, data)

        # در حالت جمع‌آوری عکس برای PDF یا چند فایل برای ZIP، ارسال پشت‌سرهم یا چندتایی مجاز است
        state = data.get("state")
        if state is not None:
            current_state = await state.get_state()
            if current_state in ("PdfStates:collecting_photos", "CollageStates:collecting_photos") and (
                getattr(event, "photo", None) or getattr(event, "document", None)
            ):
                return await handler(event, data)
            if current_state == "CompressStates:collecting_files" and (
                getattr(event, "document", None)
                or getattr(event, "photo", None)
                or getattr(event, "video", None)
                or getattr(event, "audio", None)
            ):
                return await handler(event, data)

        # پیام‌های متعلق به یک آلبوم (media_group_id یکسان) یک درخواست واحد محسوب می‌شوند
        media_group_id = getattr(event, "media_group_id", None)
        if media_group_id:
            now = time.monotonic()
            _prune_media_groups(now)
            key = (user.id, str(media_group_id))
            ts = _allowed_media_groups.get(key)
            if ts is not None and (now - ts) <= _MEDIA_GROUP_TTL_SEC:
                return await handler(event, data)
            if is_rate_limited(user.id):
                return
            _allowed_media_groups[key] = now
            return await handler(event, data)

        if is_rate_limited(user.id):
            return  # پیام نادیده گرفته می‌شود (بدون پاسخ) تا اسپم پردازش نشود
        return await handler(event, data)


async def ensure_access(event: Message | CallbackQuery, bot: Bot) -> bool:
    """بررسی می‌کند کاربر بن نشده و عضو کانال‌های اجباری است. با Message و CallbackQuery کار می‌کند."""
    user_id = event.from_user.id
    user = await db.get_user(user_id)
    if user is None:
        await db.ensure_user(user_id, event.from_user.username, event.from_user.full_name)
        user = await db.get_user(user_id)
    if user and user["is_banned"]:
        if isinstance(event, CallbackQuery):
            await event.answer("⛔️ شما توسط ادمین مسدود شده‌اید.", show_alert=True)
        else:
            await event.answer("⛔️ شما توسط ادمین مسدود شده‌اید.")
        return False

    not_joined = await get_not_joined_channels(bot, user_id)
    if not_joined:
        text = (
            "🔒 <b>عضویت اجباری</b>\n\n"
            "برای استفاده از امکانات ربات، ابتدا در کانال‌های زیر عضو شوید و سپس دکمه بررسی را بزنید:"
        )
        if isinstance(event, CallbackQuery):
            await event.answer("ابتدا در کانال‌های اجباری عضو شوید.", show_alert=True)
            try:
                await event.message.edit_text(text, reply_markup=join_channels_kb(not_joined))
            except Exception:
                await event.message.answer(text, reply_markup=join_channels_kb(not_joined))
        else:
            await event.answer(text, reply_markup=join_channels_kb(not_joined))
        return False
    return True


def make_progress_bar(ratio: float, width: int = 10) -> str:
    """نوار پیشرفت گرافیکی برای نمایش میزان مصرف سهمیه."""
    ratio = max(0.0, min(1.0, ratio))
    filled = round(ratio * width)
    return "🟦" * filled + "⬜" * (width - filled)


def bytes_to_mb(size_bytes: int) -> float:
    return size_bytes / (1024 * 1024)


async def check_quota(user_id: int, needed_mb: float) -> tuple[bool, float]:
    remaining = await db.get_remaining_mb(user_id, INITIAL_FREE_MB)
    return remaining >= needed_mb, remaining


def quota_exceeded_text(remaining: float) -> str:
    return (
        f"⛔️ <b>حجم رایگان حساب شما به پایان رسیده است.</b>\n"
        f"باقیمانده فعلی: <b>{remaining:.1f} مگابایت</b>\n\n"
        f"برای ادامه استفاده می‌توانید از <b>«💳 خرید حجم»</b>، <b>«🎟 کد هدیه»</b> یا <b>«🎁 دعوت دوستان»</b> حجم اضافه دریافت کنید."
    )
