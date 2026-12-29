from urllib.parse import quote

from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    KeyboardButton,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

try:
    from aiogram.types import CopyTextButton
except ImportError:  # pragma: no cover - سازگاری با نسخه‌های قدیمی‌تر aiogram
    CopyTextButton = None

_SUPPORTS_STYLE = "style" in getattr(InlineKeyboardButton, "model_fields", {})
_SUPPORTS_COPY_TEXT = (
    CopyTextButton is not None
    and "copy_text" in getattr(InlineKeyboardButton, "model_fields", {})
)


def _ibtn(
    text: str,
    *,
    callback_data: str | None = None,
    url: str | None = None,
    style: str | None = None,
    copy_text: str | None = None,
) -> InlineKeyboardButton:
    """ساخت دکمه شیشه‌ای با پشتیبانی ایمن از رنگ‌بندی (Bot API 9.4+) و دکمه کپی فوری."""
    kwargs: dict = {"text": text}
    if callback_data is not None:
        kwargs["callback_data"] = callback_data
    if url is not None:
        kwargs["url"] = url
    if style is not None and _SUPPORTS_STYLE:
        kwargs["style"] = style
    if copy_text is not None and _SUPPORTS_COPY_TEXT:
        kwargs["copy_text"] = CopyTextButton(text=copy_text)
    elif copy_text is not None and callback_data is None and url is None:
        # fallback برای نسخه‌های قدیمی‌تر aiogram
        kwargs["callback_data"] = "noop"
    return InlineKeyboardButton(**kwargs)


# ------------------------------------------------------ نوار سریع پایین ----

def main_menu_kb() -> ReplyKeyboardMarkup:
    """نوار کوچک و مرتب پایین صفحه برای دسترسی فوری به منوی شیشه‌ای."""
    b = ReplyKeyboardBuilder()
    b.row(
        KeyboardButton(text="🏠 منوی اصلی"),
        KeyboardButton(text="👤 حساب من"),
    )
    return b.as_markup(resize_keyboard=True, input_field_placeholder="از دکمه‌های شیشه‌ای استفاده کنید...")


def cancel_kb() -> ReplyKeyboardMarkup:
    b = ReplyKeyboardBuilder()
    b.row(KeyboardButton(text="❌ لغو عملیات"))
    return b.as_markup(resize_keyboard=True)


def pdf_progress_kb() -> ReplyKeyboardMarkup:
    b = ReplyKeyboardBuilder()
    b.row(KeyboardButton(text="✅ پایان و ساخت PDF"))
    b.row(KeyboardButton(text="🗑 پاک کردن عکس‌ها"), KeyboardButton(text="❌ لغو عملیات"))
    return b.as_markup(resize_keyboard=True)


# ------------------------------------------------- منوهای شیشه‌ای اصلی ----

def main_menu_inline_kb(is_admin: bool = False) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        _ibtn("📄 تبدیل چند عکس به PDF", callback_data="tool:pdf", style="primary"),
    )
    b.row(
        _ibtn("🖼 ابزارهای عکس", callback_data="menu:cat_image"),
        _ibtn("🎬 ویدیو و صدا", callback_data="menu:cat_video"),
    )
    b.row(
        _ibtn("📁 ابزارهای فایل", callback_data="menu:cat_file"),
        _ibtn("👤 حساب من", callback_data="menu:account"),
    )
    b.row(
        _ibtn("💳 خرید حجم", callback_data="menu:buy", style="success"),
        _ibtn("🎟 کد هدیه", callback_data="tool:gift", style="primary"),
    )
    b.row(
        _ibtn("🎁 دعوت دوستان", callback_data="menu:referral"),
        _ibtn("🎫 پشتیبانی", callback_data="tool:ticket"),
    )
    if is_admin:
        b.row(
            _ibtn("🛠 پنل مدیریت", callback_data="admin:panel"),
        )
    return b.as_markup()


def image_tools_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_ibtn("🏷 واترمارک حرفه‌ای عکس", callback_data="tool:watermark", style="primary"))
    b.row(
        _ibtn("🔄 تبدیل فرمت عکس", callback_data="tool:imgconvert"),
        _ibtn("📉 کاهش حجم عکس", callback_data="tool:imgresize"),
    )
    b.row(
        _ibtn("📐 تغییر سایز و کادر", callback_data="tool:imgdim"),
        _ibtn("🖼 کلاژ (چسباندن عکس)", callback_data="tool:collage", style="success"),
    )
    b.row(
        _ibtn("🧩 تبدیل به استیکر", callback_data="tool:sticker"),
        _ibtn("🎨 فیلتر و چرخش عکس", callback_data="tool:imgedit"),
    )
    b.row(_ibtn("🔙 بازگشت به منوی اصلی", callback_data="menu:main"))
    return b.as_markup()


def video_tools_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        _ibtn("🎤 تبدیل به ویس تلگرام", callback_data="tool:to_voice", style="primary"),
        _ibtn("🎵 استخراج صدا (MP3)", callback_data="tool:v2a"),
    )
    b.row(
        _ibtn("⭕️ ویدیو مسیج گرد", callback_data="tool:vnote", style="success"),
        _ibtn("🎞 ویدیو به GIF", callback_data="tool:vgif"),
    )
    b.row(
        _ibtn("📹 کاهش حجم ویدیو", callback_data="tool:vcompress"),
        _ibtn("🔇 حذف صدای ویدیو", callback_data="tool:vmute"),
    )
    b.row(_ibtn("🔙 بازگشت به منوی اصلی", callback_data="menu:main"))
    return b.as_markup()


def file_tools_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_ibtn("✏️ تغییر نام فایل", callback_data="tool:rename", style="primary"))
    b.row(
        _ibtn("🗜 ساخت ZIP (چند فایل)", callback_data="tool:compress", style="success"),
        _ibtn("📂 استخراج فایل ZIP", callback_data="tool:unzip"),
    )
    b.row(_ibtn("🔙 بازگشت به منوی اصلی", callback_data="menu:main"))
    return b.as_markup()


def cancel_inline_kb(back_label: str = "❌ لغو و بازگشت به منو") -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_ibtn(back_label, callback_data="action:cancel", style="danger"))
    return b.as_markup()


def after_task_kb(retry_tool: str | None = None) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    if retry_tool:
        b.row(_ibtn("🔁 انجام مجدد همین ابزار", callback_data=f"tool:{retry_tool}", style="primary"))
    b.row(_ibtn("🏠 بازگشت به منوی اصلی", callback_data="menu:main"))
    return b.as_markup()


def back_to_main_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_ibtn("🔙 بازگشت به منوی اصلی", callback_data="menu:main"))
    return b.as_markup()


# -------------------------------------------------------- کیبوردهای ابزار ----

def pdf_progress_inline_kb(count: int = 0) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    if count > 0:
        b.row(_ibtn(f"✅ ساخت PDF ({count} عکس)", callback_data="pdf:finish", style="success"))
        b.row(
            _ibtn("🗑 پاک کردن لیست", callback_data="pdf:clear"),
            _ibtn("❌ لغو عملیات", callback_data="action:cancel", style="danger"),
        )
    else:
        b.row(_ibtn("❌ لغو و بازگشت به منو", callback_data="action:cancel", style="danger"))
    return b.as_markup()


def account_inline_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        _ibtn("💳 خرید حجم اضافه", callback_data="menu:buy", style="success"),
        _ibtn("🎟 وارد کردن کد هدیه", callback_data="tool:gift", style="primary"),
    )
    b.row(
        _ibtn("🎁 دعوت دوستان", callback_data="menu:referral"),
        _ibtn("🔙 منوی اصلی", callback_data="menu:main"),
    )
    return b.as_markup()


def referral_inline_kb(link: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    share_text = "این ربات عالی برای تبدیل عکس به PDF، واترمارک، کاهش حجم ویدیو و ابزارهای فایله! 👇"
    share_url = f"https://t.me/share/url?url={quote(link)}&text={quote(share_text)}"
    b.row(_ibtn("📤 اشتراک‌گذاری با دوستان", url=share_url, style="primary"))
    if _SUPPORTS_COPY_TEXT:
        b.row(_ibtn("📋 کپی لینک دعوت", copy_text=link, style="success"))
    b.row(_ibtn("🔙 بازگشت به منوی اصلی", callback_data="menu:main"))
    return b.as_markup()


def buy_packages_kb(price_per_100mb: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        _ibtn(f"📦 ۱۰۰ مگ — {price_per_100mb:,} ت", callback_data="buy_pkg:100"),
        _ibtn(f"📦 ۲۰۰ مگ — {price_per_100mb * 2:,} ت", callback_data="buy_pkg:200"),
    )
    b.row(
        _ibtn(f"📦 ۵۰۰ مگ — {price_per_100mb * 5:,} ت", callback_data="buy_pkg:500", style="primary"),
        _ibtn(f"💎 ۱ گیگ — {price_per_100mb * 10:,} ت", callback_data="buy_pkg:1000", style="success"),
    )
    b.row(_ibtn("✏️ وارد کردن مقدار دلخواه", callback_data="buy_pkg:custom"))
    b.row(_ibtn("🔙 بازگشت به منوی اصلی", callback_data="menu:main"))
    return b.as_markup()


def payment_card_kb(card_number: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    if _SUPPORTS_COPY_TEXT and card_number:
        b.row(_ibtn("📋 کپی شماره کارت", copy_text=card_number, style="primary"))
    b.row(_ibtn("❌ لغو سفارش", callback_data="action:cancel", style="danger"))
    return b.as_markup()


def join_channels_kb(channels: list[dict]) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for ch in channels:
        chat_id = ch["chat_id"]
        url = f"https://t.me/{chat_id.lstrip('@')}" if str(chat_id).startswith("@") else None
        title = ch["title"] or str(chat_id)
        if url:
            b.row(_ibtn(f"📢 عضویت در {title}", url=url, style="primary"))
    b.row(_ibtn("✅ عضو شدم، بررسی کن", callback_data="check_membership", style="success"))
    return b.as_markup()


def image_format_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        _ibtn("🖼 JPG", callback_data="imgfmt:jpg", style="primary"),
        _ibtn("🖼 PNG", callback_data="imgfmt:png", style="primary"),
        _ibtn("🖼 WEBP", callback_data="imgfmt:webp", style="primary"),
    )
    b.row(_ibtn("❌ لغو عملیات", callback_data="action:cancel", style="danger"))
    return b.as_markup()


def image_quality_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_ibtn("✨ کیفیت بالا (85%)", callback_data="imgq:85", style="success"))
    b.row(_ibtn("⚖️ کیفیت متوسط (60%)", callback_data="imgq:60", style="primary"))
    b.row(_ibtn("🗜 کمترین حجم (35%)", callback_data="imgq:35"))
    b.row(_ibtn("❌ لغو عملیات", callback_data="action:cancel", style="danger"))
    return b.as_markup()


def zip_progress_inline_kb(count: int = 0) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    if count > 0:
        b.row(_ibtn(f"✅ ساخت فایل ZIP ({count} فایل)", callback_data="zip:finish", style="success"))
        b.row(
            _ibtn("🗑 پاک کردن لیست", callback_data="zip:clear"),
            _ibtn("❌ لغو عملیات", callback_data="action:cancel", style="danger"),
        )
    else:
        b.row(_ibtn("❌ لغو و بازگشت به منو", callback_data="action:cancel", style="danger"))
    return b.as_markup()


def image_effect_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        _ibtn("↪️ چرخش ۹۰° راست", callback_data="imgefx:rot_r"),
        _ibtn("↩️ چرخش ۹۰° چپ", callback_data="imgefx:rot_l"),
    )
    b.row(
        _ibtn("🔃 چرخش ۱۸۰°", callback_data="imgefx:rot_180"),
        _ibtn("✨ بهبود رنگ و وضوح", callback_data="imgefx:enhance", style="primary"),
    )
    b.row(
        _ibtn("🖤 سیاه‌وسفید", callback_data="imgefx:gray"),
        _ibtn("🌫 تار کردن (Blur)", callback_data="imgefx:blur"),
    )
    b.row(_ibtn("❌ لغو عملیات", callback_data="action:cancel", style="danger"))
    return b.as_markup()


def image_resize_dim_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_ibtn("📱 پست اینستاگرام (1080×1080)", callback_data="imgdim:1080x1080_crop", style="primary"))
    b.row(
        _ibtn("📲 استوری (1080×1920)", callback_data="imgdim:1080x1920_crop"),
        _ibtn("🖥 یوتیوب (1280×720)", callback_data="imgdim:1280x720_crop"),
    )
    b.row(
        _ibtn("🔽 نصف سایز (50%)", callback_data="imgdim:scale50"),
        _ibtn("✏️ ابعاد دلخواه", callback_data="imgdim:custom", style="success"),
    )
    b.row(_ibtn("❌ لغو عملیات", callback_data="action:cancel", style="danger"))
    return b.as_markup()


def collage_progress_inline_kb(count: int = 0) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    if count >= 2:
        b.row(_ibtn(f"▦ کلاژ شبکه‌ای ({count} عکس)", callback_data="collage:grid", style="success"))
        b.row(
            _ibtn("➡️ افقی (کنار هم)", callback_data="collage:horizontal", style="primary"),
            _ibtn("⬇️ عمودی (زیر هم)", callback_data="collage:vertical", style="primary"),
        )
        b.row(
            _ibtn("🗑 پاک کردن لیست", callback_data="collage:clear"),
            _ibtn("❌ لغو", callback_data="action:cancel", style="danger"),
        )
    elif count == 1:
        b.row(
            _ibtn("🗑 پاک کردن", callback_data="collage:clear"),
            _ibtn("❌ لغو عملیات", callback_data="action:cancel", style="danger"),
        )
    else:
        b.row(_ibtn("❌ لغو و بازگشت به منو", callback_data="action:cancel", style="danger"))
    return b.as_markup()


def watermark_style_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_ibtn("↘️ گوشه پایین راست (کادردار)", callback_data="wmstyle:bottom_right", style="primary"))
    b.row(
        _ibtn("🎯 وسط عکس (مورب)", callback_data="wmstyle:center"),
        _ibtn("🔁 سراسری (تکراری)", callback_data="wmstyle:tiled"),
    )
    b.row(_ibtn("❌ لغو عملیات", callback_data="action:cancel", style="danger"))
    return b.as_markup()


def order_decision_kb(order_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        _ibtn("✅ تایید سفارش", callback_data=f"order_approve:{order_id}", style="success"),
        _ibtn("❌ رد سفارش", callback_data=f"order_reject:{order_id}", style="danger"),
    )
    return b.as_markup()


def admin_panel_inline_kb(pending_orders: int = 0, open_tickets: int = 0) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        _ibtn(
            f"🧾 سفارش‌های در انتظار ({pending_orders})",
            callback_data="admin:orders",
            style="primary" if pending_orders > 0 else None,
        ),
        _ibtn(
            f"🎫 تیکت‌های باز ({open_tickets})",
            callback_data="admin:tickets",
            style="primary" if open_tickets > 0 else None,
        ),
    )
    b.row(_ibtn("🎟 مدیریت کدهای هدیه", callback_data="admin:gifts", style="success"))
    b.row(
        _ibtn("📢 لیست کانال‌ها", callback_data="admin:listchannels"),
        _ibtn("➕ افزودن کانال", callback_data="admin:addchannel"),
    )
    b.row(
        _ibtn("📣 ارسال همگانی", callback_data="admin:broadcast"),
        _ibtn("🔄 بروزرسانی آمار", callback_data="admin:panel"),
    )
    b.row(_ibtn("🏠 بازگشت به منوی کاربر", callback_data="menu:main"))
    return b.as_markup()


def admin_orders_list_kb(orders: list[dict]) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for o in orders:
        label = f"🧾 سفارش #{o['order_id']} — {o['mb_amount']:.0f}MB ({o['price_toman']:,} ت)"
        b.row(_ibtn(label, callback_data=f"admin:view_order:{o['order_id']}", style="primary"))
    b.row(_ibtn("🔙 بازگشت به پنل مدیریت", callback_data="admin:panel"))
    return b.as_markup()


def admin_tickets_list_kb(tickets: list[dict]) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for t in tickets:
        snippet = (t["message"] or "").replace("\n", " ")[:22]
        label = f"💬 تیکت #{t['ticket_id']}: {snippet}"
        b.row(_ibtn(label, callback_data=f"admin:reply_ticket:{t['ticket_id']}", style="primary"))
    b.row(_ibtn("🔙 بازگشت به پنل مدیریت", callback_data="admin:panel"))
    return b.as_markup()


def admin_gifts_kb(gifts: list[dict]) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(_ibtn("➕ ساخت کد هدیه جدید", callback_data="admin:new_gift", style="success"))
    for g in gifts[:10]:
        rem = max(0, g["max_uses"] - g["used_count"])
        b.row(
            _ibtn(
                f"🗑 حذف {g['code']} ({g['mb_amount']:.0f}MB | باقیمانده: {rem})",
                callback_data=f"admin:del_gift:{g['code']}",
                style="danger",
            )
        )
    b.row(_ibtn("🔙 بازگشت به پنل مدیریت", callback_data="admin:panel"))
    return b.as_markup()
