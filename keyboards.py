from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder


def main_menu_kb() -> ReplyKeyboardMarkup:
    b = ReplyKeyboardBuilder()
    b.row(KeyboardButton(text="📄 عکس به PDF"))
    b.row(KeyboardButton(text="✏️ تغییر نام فایل"), KeyboardButton(text="🗜 فشرده‌سازی فایل"))
    b.row(KeyboardButton(text="🔄 تبدیل فرمت عکس"), KeyboardButton(text="📉 کاهش حجم عکس"))
    b.row(KeyboardButton(text="🏷 واترمارک عکس"))
    b.row(KeyboardButton(text="🎵 ویدیو به صوت"), KeyboardButton(text="📹 کاهش حجم ویدیو"))
    b.row(KeyboardButton(text="💳 خرید حجم"), KeyboardButton(text="👤 حساب من"))
    b.row(KeyboardButton(text="🎁 دعوت دوستان"), KeyboardButton(text="🎫 پشتیبانی"))
    b.row(KeyboardButton(text="❌ لغو عملیات"))
    return b.as_markup(resize_keyboard=True)


def cancel_kb() -> ReplyKeyboardMarkup:
    b = ReplyKeyboardBuilder()
    b.row(KeyboardButton(text="❌ لغو عملیات"))
    return b.as_markup(resize_keyboard=True)


def pdf_progress_kb() -> ReplyKeyboardMarkup:
    b = ReplyKeyboardBuilder()
    b.row(KeyboardButton(text="✅ پایان و ساخت PDF"))
    b.row(KeyboardButton(text="❌ لغو عملیات"))
    return b.as_markup(resize_keyboard=True)


def join_channels_kb(channels: list[dict]) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for ch in channels:
        chat_id = ch["chat_id"]
        url = f"https://t.me/{chat_id.lstrip('@')}" if str(chat_id).startswith("@") else None
        title = ch["title"] or str(chat_id)
        if url:
            b.row(InlineKeyboardButton(text=f"📢 {title}", url=url))
    b.row(InlineKeyboardButton(text="✅ عضو شدم، بررسی کن", callback_data="check_membership"))
    return b.as_markup()


def image_format_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(text="JPG", callback_data="imgfmt:jpg"),
        InlineKeyboardButton(text="PNG", callback_data="imgfmt:png"),
        InlineKeyboardButton(text="WEBP", callback_data="imgfmt:webp"),
    )
    return b.as_markup()


def image_quality_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(text="کیفیت بالا", callback_data="imgq:85"),
        InlineKeyboardButton(text="کیفیت متوسط", callback_data="imgq:60"),
        InlineKeyboardButton(text="کیفیت پایین", callback_data="imgq:35"),
    )
    return b.as_markup()


def order_decision_kb(order_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(text="✅ تایید", callback_data=f"order_approve:{order_id}"),
        InlineKeyboardButton(text="❌ رد", callback_data=f"order_reject:{order_id}"),
    )
    return b.as_markup()
