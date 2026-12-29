import os
import re
import math
import html
import asyncio

from aiogram import Router, Bot, F
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, FSInputFile

import database as db
from config import (
    INITIAL_FREE_MB,
    PRICE_PER_100MB,
    CARD_NUMBER,
    CARD_OWNER,
    ADMIN_IDS,
    REFERRAL_BONUS_MB,
)
from keyboards import (
    main_menu_kb,
    main_menu_inline_kb,
    image_tools_kb,
    video_tools_kb,
    file_tools_kb,
    cancel_inline_kb,
    after_task_kb,
    pdf_progress_inline_kb,
    zip_progress_inline_kb,
    collage_progress_inline_kb,
    account_inline_kb,
    referral_inline_kb,
    buy_packages_kb,
    payment_card_kb,
    join_channels_kb,
    order_decision_kb,
    image_format_kb,
    image_quality_kb,
    image_effect_kb,
    image_resize_dim_kb,
    watermark_style_kb,
)
from states import (
    PdfStates,
    RenameStates,
    CompressStates,
    UnzipStates,
    BuyStates,
    ImageConvertStates,
    ImageResizeStates,
    ImageStickerStates,
    ImageEditStates,
    ImageDimStates,
    CollageStates,
    WatermarkStates,
    VideoToAudioStates,
    VideoCompressStates,
    VideoMuteStates,
    VideoNoteStates,
    VideoToGifStates,
    AudioToVoiceStates,
    GiftRedeemStates,
    TicketStates,
)
from membership import get_not_joined_channels
from common import (
    ensure_access,
    bytes_to_mb,
    check_quota,
    quota_exceeded_text,
    make_progress_bar,
)
from file_utils import (
    new_tmp_path,
    build_pdf_from_images,
    compress_files_to_zip,
    extract_zip_archive,
    rename_file,
    cleanup,
    sanitize_filename,
    convert_image_format,
    resize_compress_image,
    resize_image_dimensions,
    build_collage,
    image_to_telegram_sticker,
    edit_image_effect,
    add_watermark_to_image,
    extract_audio_from_video,
    convert_to_voice_note,
    compress_video,
    mute_video,
    video_to_video_note,
    video_to_gif,
)

router = Router(name="user")

CANCEL_TEXT = "❌ لغو عملیات"

# قفل جداگانه برای هر کاربر تا وقتی چند عکس همزمان (آلبوم) ارسال می‌شود،
# race condition روی خواندن/نوشتن state باعث گم شدن عکس‌های قبلی نشود.
_user_locks: dict[int, asyncio.Lock] = {}

# مدیریت دانلودهای همزمان و جمع‌بندی پیام آلبوم‌ها در بخش PDF
_pdf_inflight: dict[int, int] = {}
_pdf_idle_events: dict[int, asyncio.Event] = {}
_pdf_album_tasks: dict[tuple[int, str], asyncio.Task] = {}
_pdf_album_counts: dict[tuple[int, str], int] = {}
_pdf_checked_groups: set[tuple[int, str]] = set()

_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


def _get_user_lock(user_id: int) -> asyncio.Lock:
    lock = _user_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _user_locks[user_id] = lock
    return lock


def _is_image_document(doc) -> bool:
    if not doc:
        return False
    mime = (doc.mime_type or "").lower()
    if mime.startswith("image/"):
        return True
    ext = os.path.splitext(doc.file_name or "")[1].lower()
    return ext in _IMAGE_EXTENSIONS


def _extract_photo_paths(items: list) -> list[str]:
    """مسیر عکس‌ها را با حفظ ترتیب اصلی ارسال (بر اساس message_id) برمی‌گرداند."""
    if not items:
        return []
    if isinstance(items[0], (list, tuple)) and len(items[0]) == 2:
        ordered = sorted(items, key=lambda x: x[0])
        return [p for _, p in ordered]
    return list(items)


def _cancel_user_album_tasks(user_id: int):
    for key in [k for k in list(_pdf_album_tasks.keys()) if k[0] == user_id]:
        task = _pdf_album_tasks.pop(key, None)
        if task and not task.done():
            task.cancel()
        _pdf_album_counts.pop(key, None)
    for key in [k for k in list(_pdf_checked_groups) if k[0] == user_id]:
        _pdf_checked_groups.discard(key)


async def _wait_for_pdf_downloads(user_id: int, timeout: float = 20.0):
    ev = _pdf_idle_events.get(user_id)
    if ev and not ev.is_set():
        try:
            await asyncio.wait_for(ev.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass


async def _cleanup_state_files(user_id: int, state: FSMContext):
    _cancel_user_album_tasks(user_id)
    await _wait_for_pdf_downloads(user_id, timeout=5.0)
    _cancel_user_album_tasks(user_id)
    data = await state.get_data()
    for p in _extract_photo_paths(data.get("photo_paths", [])):
        cleanup(p)
    for p in _extract_photo_paths(data.get("collage_paths", [])):
        cleanup(p)
    for item in data.get("zip_files", []):
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            cleanup(item[1])
    if data.get("file_path"):
        cleanup(data["file_path"])
    await state.clear()


async def _show_or_edit(event: Message | CallbackQuery, text: str, reply_markup=None):
    """در CallbackQuery پیام فعلی را شیک و درجا ویرایش می‌کند و در Message پیام جدید می‌فرستد."""
    if isinstance(event, CallbackQuery):
        try:
            await event.message.edit_text(text, reply_markup=reply_markup)
        except Exception:
            await event.message.answer(text, reply_markup=reply_markup)
        try:
            await event.answer()
        except Exception:
            pass
    else:
        await event.answer(text, reply_markup=reply_markup)


async def _main_menu_text(user_id: int, full_name: str = "") -> str:
    remaining = await db.get_remaining_mb(user_id, INITIAL_FREE_MB)
    name = html.escape(full_name) if full_name else "دوست عزیز"
    return (
        f"✨ <b>سلام {name}، خوش آمدید!</b>\n\n"
        "<blockquote>"
        "🧰 <b>جعبه ابزار هوشمند فایل، عکس و ویدیو</b>\n"
        "• تبدیل چند عکس به PDF • واترمارک، کلاژ و استیکرساز\n"
        "• تغییر سایز، فیلتر، تغییر فرمت و کاهش حجم عکس\n"
        "• تبدیل به ویس تلگرام، ویدیو گرد، GIF، بی‌صدا و MP3\n"
        "• تغییر نام، ساخت ZIP چندفایلی و استخراج ZIP"
        "</blockquote>\n\n"
        f"⚡ حجم قابل استفاده شما: <b>{remaining:.1f} مگابایت</b>\n"
        "👇 یکی از بخش‌های زیر را انتخاب کنید:"
    )


async def _send_main_menu(event: Message | CallbackQuery, state: FSMContext | None = None):
    uid = event.from_user.id
    if state is not None:
        await _cleanup_state_files(uid, state)
    is_admin = await db.is_admin(uid)
    text = await _main_menu_text(uid, event.from_user.first_name or "")
    await _show_or_edit(event, text, reply_markup=main_menu_inline_kb(is_admin=is_admin))


# ----------------------------------------------------------- start & menu ----

@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot, state: FSMContext, command: CommandObject = None):
    await _cleanup_state_files(message.from_user.id, state)

    referred_by = None
    if command and command.args and command.args.isdigit():
        referred_by = int(command.args)

    is_new = await db.ensure_user(
        message.from_user.id, message.from_user.username, message.from_user.full_name, referred_by
    )

    if is_new and referred_by and referred_by != message.from_user.id:
        await db.add_bonus_mb(referred_by, REFERRAL_BONUS_MB)
        try:
            await bot.send_message(
                referred_by,
                f"🎁 یک نفر با لینک دعوت شما وارد ربات شد و <b>{REFERRAL_BONUS_MB:.0f} مگابایت</b> به حساب شما اضافه شد!",
            )
        except Exception:
            pass

    not_joined = await get_not_joined_channels(bot, message.from_user.id)
    if not_joined:
        await message.answer(
            "👋 <b>سلام! خوش آمدید</b>\n\n"
            "برای استفاده از امکانات ربات، ابتدا در کانال‌های زیر عضو شوید و سپس دکمه بررسی را بزنید:",
            reply_markup=join_channels_kb(not_joined),
        )
        return

    # نمایش نوار سریع کوچک پایین صفحه
    await message.answer("🌟 ربات آماده خدمت‌رسانی است.", reply_markup=main_menu_kb())
    await _send_main_menu(message)


@router.message(Command("menu"))
@router.message(F.text == "🏠 منوی اصلی")
async def cmd_menu(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    await _send_main_menu(message, state)


@router.callback_query(F.data == "menu:main")
async def cb_main_menu(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _send_main_menu(callback, state)


@router.callback_query(F.data == "menu:cat_image")
async def cb_cat_image(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await _show_or_edit(
        callback,
        "🖼 <b>ابزارهای ویرایش و تبدیل عکس</b>\n\n"
        "<blockquote>"
        "• <b>واترمارک حرفه‌ای:</b> متن فارسی/انگلیسی در ۳ حالت مختلف\n"
        "• <b>تغییر سایز و کادر:</b> پست و استوری اینستاگرام، یوتیوب، ۵۰٪ یا دلخواه\n"
        "• <b>کلاژ:</b> چسباندن ۲ تا ۹ عکس کنار هم (شبکه‌ای، افقی، عمودی)\n"
        "• <b>تبدیل فرمت و کاهش حجم:</b> JPG / PNG / WEBP و فشرده‌سازی\n"
        "• <b>استیکرساز و فیلتر:</b> استیکر 512px، چرخش، سیاه‌وسفید و Blur"
        "</blockquote>\n\n"
        "👇 ابزار مورد نظر را انتخاب کنید:",
        reply_markup=image_tools_kb(),
    )


@router.callback_query(F.data == "menu:cat_video")
async def cb_cat_video(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await _show_or_edit(
        callback,
        "🎬 <b>ابزارهای ویدیو و صدا</b>\n\n"
        "<blockquote>"
        "• <b>تبدیل به ویس تلگرام:</b> تبدیل فایل صوتی یا ویدیو به ویس واقعی (OGG)\n"
        "• <b>استخراج صدا:</b> تبدیل ویدیو به فایل صوتی MP3\n"
        "• <b>ویدیو مسیج گرد:</b> تبدیل ویدیو به پیام ویدیویی دایره‌ای تلگرام\n"
        "• <b>ویدیو به GIF:</b> ساخت گیف باکیفیت از ویدیو (تا ۱۲ ثانیه)\n"
        "• <b>کاهش حجم و بی‌صدا کردن:</b> فشرده‌سازی یا حذف کامل صدای ویدیو"
        "</blockquote>\n\n"
        "👇 ابزار مورد نظر را انتخاب کنید:",
        reply_markup=video_tools_kb(),
    )


@router.callback_query(F.data == "menu:cat_file")
async def cb_cat_file(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await _show_or_edit(
        callback,
        "📁 <b>ابزارهای مدیریت فایل</b>\n\n"
        "<blockquote>"
        "• <b>تغییر نام فایل:</b> تغییر نام فایل با حفظ خودکار پسوند\n"
        "• <b>ساخت ZIP چندفایلی:</b> فشرده‌سازی یک یا چند فایل در یک آرشیو ZIP\n"
        "• <b>استخراج ZIP:</b> باز کردن فایل ZIP و ارسال فایل‌های داخل آن"
        "</blockquote>\n\n"
        "👇 ابزار مورد نظر را انتخاب کنید:",
        reply_markup=file_tools_kb(),
    )


@router.callback_query(F.data == "check_membership")
async def cb_check_membership(callback: CallbackQuery, bot: Bot):
    not_joined = await get_not_joined_channels(bot, callback.from_user.id)
    if not_joined:
        await callback.answer("هنوز در همه کانال‌ها عضو نشده‌اید!", show_alert=True)
        return
    await callback.answer("✅ عضویت شما تایید شد!")
    await _send_main_menu(callback)


@router.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery):
    await callback.answer()


@router.message(Command("cancel"))
@router.message(F.text == CANCEL_TEXT)
async def cmd_cancel(message: Message, state: FSMContext):
    await _cleanup_state_files(message.from_user.id, state)
    is_admin = await db.is_admin(message.from_user.id)
    text = await _main_menu_text(message.from_user.id, message.from_user.first_name or "")
    await message.answer("✖️ عملیات لغو شد.", reply_markup=main_menu_kb())
    await message.answer(text, reply_markup=main_menu_inline_kb(is_admin=is_admin))


@router.callback_query(F.data == "action:cancel")
async def cb_cancel(callback: CallbackQuery, state: FSMContext):
    await _cleanup_state_files(callback.from_user.id, state)
    await callback.answer("عملیات لغو شد.")
    await _send_main_menu(callback)


# ------------------------------------------------------------- referral ----

async def _show_referral(event: Message | CallbackQuery, bot: Bot):
    if not await ensure_access(event, bot):
        return
    uid = event.from_user.id
    user = await db.get_user(uid)
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start={uid}"
    text = (
        "🎁 <b>دعوت دوستان و دریافت حجم رایگان</b>\n\n"
        f"به ازای هر دوستی که با لینک اختصاصی شما وارد ربات شود، "
        f"<b>{REFERRAL_BONUS_MB:.0f} مگابایت</b> حجم هدیه (دائمی) می‌گیرید!\n\n"
        f"<blockquote>🔗 لینک اختصاصی شما:\n<code>{link}</code></blockquote>\n\n"
        f"👥 تعداد دعوت‌های موفق شما: <b>{user['referral_count']} نفر</b>"
    )
    await _show_or_edit(event, text, reply_markup=referral_inline_kb(link))


@router.message(F.text == "🎁 دعوت دوستان")
async def referral_info(message: Message, bot: Bot):
    await _show_referral(message, bot)


@router.callback_query(F.data == "menu:referral")
async def cb_referral_info(callback: CallbackQuery, bot: Bot):
    await _show_referral(callback, bot)


# ---------------------------------------------------------- gift code ----

@router.callback_query(F.data == "tool:gift")
async def cb_gift_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await state.set_state(GiftRedeemStates.waiting_code)
    await _show_or_edit(
        callback,
        "🎟 <b>استفاده از کد هدیه</b>\n\n"
        "<blockquote>"
        "کد هدیه‌ای که از ادمین یا کانال دریافت کرده‌اید را ارسال کنید تا حجم هدیه بلافاصله به حساب شما اضافه شود."
        "</blockquote>",
        reply_markup=cancel_inline_kb(),
    )


@router.message(GiftRedeemStates.waiting_code, F.text)
async def gift_got_code(message: Message, state: FSMContext):
    code = message.text.strip().upper()
    ok, mb_amount, err_msg = await db.redeem_gift_code(code, message.from_user.id)
    if not ok:
        await message.answer(
            f"{err_msg}\n\nاگر کد دیگری دارید ارسال کنید:",
            reply_markup=cancel_inline_kb(),
        )
        return

    await state.clear()
    remaining = await db.get_remaining_mb(message.from_user.id, INITIAL_FREE_MB)
    await message.answer(
        f"🎉 <b>تبریک! کد هدیه <code>{html.escape(code)}</code> با موفقیت اعمال شد.</b>\n\n"
        f"<blockquote>"
        f"🎁 حجم اضافه‌شده: <b>+{mb_amount:.0f} مگابایت</b>\n"
        f"⚡ حجم قابل استفاده فعلی شما: <b>{remaining:.1f} مگابایت</b>"
        f"</blockquote>",
        reply_markup=after_task_kb("gift"),
    )


@router.message(GiftRedeemStates.waiting_code)
async def gift_need_text(message: Message):
    await message.answer("لطفاً کد هدیه را به‌صورت متنی ارسال کنید.", reply_markup=cancel_inline_kb())


# --------------------------------------------------------------- ticket ----

async def _start_ticket(event: Message | CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(event, bot):
        return
    await _cleanup_state_files(event.from_user.id, state)
    await state.set_state(TicketStates.waiting_message)
    await _show_or_edit(
        event,
        "🎫 <b>پشتیبانی و ارتباط با مدیریت</b>\n\n"
        "پیام، سوال یا گزارش مشکل خود را بنویسید و ارسال کنید؛ پاسخ به‌زودی در همین چت برایتان ارسال می‌شود:",
        reply_markup=cancel_inline_kb(),
    )


@router.message(F.text == "🎫 پشتیبانی")
async def ticket_start(message: Message, bot: Bot, state: FSMContext):
    await _start_ticket(message, bot, state)


@router.callback_query(F.data == "tool:ticket")
async def cb_ticket_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    await _start_ticket(callback, bot, state)


@router.message(TicketStates.waiting_message, F.text)
async def ticket_got_message(message: Message, bot: Bot, state: FSMContext):
    await state.clear()
    ticket_id = await db.create_ticket(message.from_user.id, message.text)
    await message.answer(
        f"✅ <b>پیام شما با شماره پیگیری #{ticket_id} ثبت شد.</b>\n"
        "پشتیبانی به‌زودی به شما پاسخ می‌دهد.",
        reply_markup=after_task_kb(),
    )

    caption = (
        f"🎫 <b>تیکت جدید #{ticket_id}</b>\n"
        f"👤 کاربر: {html.escape(message.from_user.full_name)} (@{message.from_user.username or '-'})\n"
        f"🆔 آیدی: <code>{message.from_user.id}</code>\n\n"
        f"<blockquote>{html.escape(message.text)}</blockquote>\n\n"
        f"برای پاسخ: <code>/reply {ticket_id} متن پاسخ</code>"
    )
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(admin_id, caption)
        except Exception:
            continue


# -------------------------------------------------------------- account ----

async def _show_account(event: Message | CallbackQuery, bot: Bot):
    if not await ensure_access(event, bot):
        return
    uid = event.from_user.id
    user = await db.get_user(uid)
    remaining = await db.get_remaining_mb(uid, INITIAL_FREE_MB)
    used = float(user["used_today_mb"] or 0.0)
    free_left = max(0.0, INITIAL_FREE_MB - used)
    free_ratio = (free_left / INITIAL_FREE_MB) if INITIAL_FREE_MB > 0 else 0.0
    bar = make_progress_bar(free_ratio)

    text = (
        "👤 <b>حساب کاربری شما</b>\n\n"
        "<blockquote>"
        f"🆔 شناسه کاربری: <code>{uid}</code>\n"
        f"🎁 حجم رایگان اولیه (یک‌بار): <b>{INITIAL_FREE_MB:.0f} مگابایت</b>\n"
        f"🔋 باقیمانده از حجم رایگان: <b>{free_left:.1f} مگابایت</b>\n"
        f"{bar}\n\n"
        f"💎 حجم خریداری/هدیه باقیمانده: <b>{user['bonus_mb']:.1f} مگابایت</b>\n"
        f"📊 کل مصرف شما تاکنون: <b>{used:.1f} مگابایت</b>\n"
        f"⚡ <b>کل حجم قابل استفاده شما: {remaining:.1f} مگابایت</b>"
        "</blockquote>"
    )
    await _show_or_edit(event, text, reply_markup=account_inline_kb())


@router.message(Command("account"))
@router.message(F.text == "👤 حساب من")
async def account_info(message: Message, bot: Bot):
    await _show_account(message, bot)


@router.callback_query(F.data == "menu:account")
async def cb_account_info(callback: CallbackQuery, bot: Bot):
    await _show_account(callback, bot)


# ---------------------------------------------------------------- PDF ----

async def _start_pdf(event: Message | CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(event, bot):
        return
    uid = event.from_user.id
    await _cleanup_state_files(uid, state)
    await state.set_state(PdfStates.collecting_photos)
    await state.update_data(photo_paths=[])
    await _show_or_edit(
        event,
        "📄 <b>تبدیل عکس به PDF</b>\n\n"
        "<blockquote>"
        "📸 عکس‌های خود را <b>یکی‌یکی</b> یا <b>چندتایی (به‌صورت آلبوم)</b> ارسال کنید.\n"
        "🔢 ترتیب صفحات PDF دقیقاً مطابق ترتیب ارسال شما خواهد بود."
        "</blockquote>\n\n"
        "پس از ارسال عکس‌ها، دکمه سبز <b>«✅ ساخت PDF»</b> را بزنید.",
        reply_markup=pdf_progress_inline_kb(0),
    )


@router.message(F.text == "📄 عکس به PDF")
async def pdf_start(message: Message, bot: Bot, state: FSMContext):
    await _start_pdf(message, bot, state)


@router.callback_query(F.data == "tool:pdf")
async def cb_pdf_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    await _start_pdf(callback, bot, state)


async def _notify_album_received(message: Message, state: FSMContext, user_id: int, media_group_id: str):
    key = (user_id, media_group_id)
    try:
        await asyncio.sleep(0.8)
        await _wait_for_pdf_downloads(user_id, timeout=15.0)
        if await state.get_state() != PdfStates.collecting_photos.state:
            return
        batch_count = _pdf_album_counts.pop(key, 0)
        if batch_count <= 0:
            return
        data = await state.get_data()
        total_count = len(data.get("photo_paths", []))
        await message.answer(
            f"✅ <b>{batch_count} عکس</b> به‌صورت یکجا دریافت شد (مجموع: <b>{total_count} عکس</b>).\n"
            "می‌توانید عکس‌های بیشتری بفرستید یا دکمه ساخت PDF را بزنید:",
            reply_markup=pdf_progress_inline_kb(total_count),
        )
    except asyncio.CancelledError:
        return
    finally:
        if _pdf_album_tasks.get(key) is asyncio.current_task():
            _pdf_album_tasks.pop(key, None)
        _pdf_checked_groups.discard(key)


async def _collect_pdf_image(message: Message, bot: Bot, state: FSMContext, file_obj, ext: str):
    uid = message.from_user.id
    mgid = str(message.media_group_id) if message.media_group_id else None
    group_key = (uid, mgid) if mgid else None

    if not group_key or group_key not in _pdf_checked_groups:
        if not await ensure_access(message, bot):
            return
        if group_key:
            _pdf_checked_groups.add(group_key)

    ev = _pdf_idle_events.setdefault(uid, asyncio.Event())
    _pdf_inflight[uid] = _pdf_inflight.get(uid, 0) + 1
    ev.clear()

    path = new_tmp_path(ext)
    try:
        await bot.download(file_obj, destination=path)

        async with _get_user_lock(uid):
            if await state.get_state() != PdfStates.collecting_photos.state:
                cleanup(path)
                return
            data = await state.get_data()
            items = list(data.get("photo_paths", []))
            items.append([message.message_id, path])
            await state.update_data(photo_paths=items)
            total_count = len(items)

            if group_key:
                _pdf_album_counts[group_key] = _pdf_album_counts.get(group_key, 0) + 1
                old_task = _pdf_album_tasks.get(group_key)
                if old_task and not old_task.done():
                    old_task.cancel()
                _pdf_album_tasks[group_key] = asyncio.create_task(
                    _notify_album_received(message, state, uid, mgid)
                )

        if not group_key:
            await message.answer(
                f"✅ عکس شماره <b>{total_count}</b> دریافت شد.\n"
                "عکس بعدی را بفرستید (تکی یا چندتایی) یا دکمه ساخت PDF را بزنید:",
                reply_markup=pdf_progress_inline_kb(total_count),
            )
    except Exception:
        cleanup(path)
        raise
    finally:
        remaining = _pdf_inflight.get(uid, 1) - 1
        if remaining <= 0:
            _pdf_inflight.pop(uid, None)
            ev.set()
        else:
            _pdf_inflight[uid] = remaining


@router.message(PdfStates.collecting_photos, F.photo)
async def pdf_collect_photo(message: Message, bot: Bot, state: FSMContext):
    await _collect_pdf_image(message, bot, state, message.photo[-1], ".jpg")


@router.message(PdfStates.collecting_photos, F.document)
async def pdf_collect_photo_as_doc(message: Message, bot: Bot, state: FSMContext):
    if not _is_image_document(message.document):
        await message.answer("این فایل تصویر نیست. لطفاً عکس ارسال کنید.")
        return
    ext = os.path.splitext(message.document.file_name or ".jpg")[1] or ".jpg"
    await _collect_pdf_image(message, bot, state, message.document, ext)


async def _do_pdf_clear(event: Message | CallbackQuery, state: FSMContext):
    uid = event.from_user.id
    _cancel_user_album_tasks(uid)
    await _wait_for_pdf_downloads(uid)
    _cancel_user_album_tasks(uid)
    async with _get_user_lock(uid):
        data = await state.get_data()
        for p in _extract_photo_paths(data.get("photo_paths", [])):
            cleanup(p)
        await state.update_data(photo_paths=[])
    await _show_or_edit(
        event,
        "🗑 <b>لیست عکس‌ها پاک شد.</b>\n\n"
        "می‌توانید عکس‌های جدید را تکی یا چندتایی ارسال کنید:",
        reply_markup=pdf_progress_inline_kb(0),
    )


@router.message(PdfStates.collecting_photos, F.text == "🗑 پاک کردن عکس‌ها")
async def pdf_clear_photos(message: Message, state: FSMContext):
    await _do_pdf_clear(message, state)


@router.callback_query(PdfStates.collecting_photos, F.data == "pdf:clear")
async def cb_pdf_clear_photos(callback: CallbackQuery, state: FSMContext):
    await _do_pdf_clear(callback, state)


async def _do_pdf_finish(event: Message | CallbackQuery, state: FSMContext):
    uid = event.from_user.id
    _cancel_user_album_tasks(uid)
    await _wait_for_pdf_downloads(uid)
    _cancel_user_album_tasks(uid)

    async with _get_user_lock(uid):
        data = await state.get_data()
        paths = _extract_photo_paths(data.get("photo_paths", []))
        if not paths:
            if isinstance(event, CallbackQuery):
                await event.answer("هنوز عکسی نفرستاده‌اید!", show_alert=True)
            else:
                await event.answer("هنوز عکسی نفرستاده‌اید!")
            return
        await state.update_data(photo_paths=[])

    target_msg = event.message if isinstance(event, CallbackQuery) else event
    if isinstance(event, CallbackQuery):
        try:
            await event.answer("⏳ در حال ساخت PDF...")
        except Exception:
            pass

    total_mb = sum(bytes_to_mb(os.path.getsize(p)) for p in paths if os.path.exists(p))
    ok, remaining = await check_quota(uid, total_mb)
    if not ok:
        for p in paths:
            cleanup(p)
        await state.clear()
        await target_msg.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    status_msg = await target_msg.answer(f"⏳ در حال ساخت فایل PDF از <b>{len(paths)} عکس</b>...")
    pdf_path = ""
    try:
        pdf_path = build_pdf_from_images(paths)
        await target_msg.answer_document(
            FSInputFile(pdf_path, filename="output.pdf"),
            caption=f"📄 <b>فایل PDF شما با {len(paths)} صفحه آماده شد.</b>",
            reply_markup=after_task_kb("pdf"),
        )
        await db.consume_mb(uid, total_mb, INITIAL_FREE_MB)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(f"❌ خطا در ساخت PDF: {e}", reply_markup=after_task_kb("pdf"))
    finally:
        for p in paths:
            cleanup(p)
        cleanup(pdf_path)
        await state.clear()


@router.message(PdfStates.collecting_photos, F.text == "✅ پایان و ساخت PDF")
async def pdf_finish(message: Message, state: FSMContext):
    await _do_pdf_finish(message, state)


@router.callback_query(PdfStates.collecting_photos, F.data == "pdf:finish")
async def cb_pdf_finish(callback: CallbackQuery, state: FSMContext):
    await _do_pdf_finish(callback, state)


@router.message(PdfStates.collecting_photos)
async def pdf_invalid_input(message: Message, state: FSMContext):
    data = await state.get_data()
    count = len(data.get("photo_paths", []))
    await message.answer(
        "لطفاً عکس ارسال کنید (تکی یا چندتایی) یا روی دکمه ساخت PDF بزنید:",
        reply_markup=pdf_progress_inline_kb(count),
    )


# ------------------------------------------------------------- rename ----

async def _start_rename(event: Message | CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(event, bot):
        return
    await _cleanup_state_files(event.from_user.id, state)
    await state.set_state(RenameStates.waiting_file)
    await _show_or_edit(
        event,
        "✏️ <b>تغییر نام فایل</b>\n\n"
        "فایلی که می‌خواهید نامش تغییر کند را (به‌صورت Document) ارسال کنید:",
        reply_markup=cancel_inline_kb(),
    )


@router.message(F.text == "✏️ تغییر نام فایل")
async def rename_start(message: Message, bot: Bot, state: FSMContext):
    await _start_rename(message, bot, state)


@router.callback_query(F.data == "tool:rename")
async def cb_rename_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    await _start_rename(callback, bot, state)


@router.message(RenameStates.waiting_file, F.document)
async def rename_got_file(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    size_mb = bytes_to_mb(message.document.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    orig_name = message.document.file_name or "file"
    path = new_tmp_path(os.path.splitext(orig_name)[1])
    await bot.download(message.document, destination=path)
    await state.update_data(file_path=path, size_mb=size_mb, orig_name=orig_name)
    await state.set_state(RenameStates.waiting_new_name)
    await message.answer(
        f"📎 فایل <code>{html.escape(orig_name)}</code> دریافت شد.\n\n"
        "✏️ نام جدید فایل را ارسال کنید (پسوند فایل به‌صورت خودکار حفظ می‌شود):",
        reply_markup=cancel_inline_kb(),
    )


@router.message(RenameStates.waiting_file)
async def rename_need_file(message: Message):
    await message.answer("لطفاً یک فایل (به‌صورت Document) ارسال کنید.", reply_markup=cancel_inline_kb())


@router.message(RenameStates.waiting_new_name, F.text)
async def rename_got_name(message: Message, state: FSMContext):
    data = await state.get_data()
    file_path = data["file_path"]
    size_mb = data["size_mb"]
    new_name = sanitize_filename(message.text)
    new_path = ""

    try:
        new_path = rename_file(file_path, new_name)
        final_name = os.path.basename(new_path).split("_", 1)[1]
        await message.answer_document(
            FSInputFile(new_path, filename=final_name),
            caption=f"✅ نام فایل به <code>{html.escape(final_name)}</code> تغییر کرد.",
            reply_markup=after_task_kb("rename"),
        )
        await db.consume_mb(message.from_user.id, size_mb, INITIAL_FREE_MB)
    except Exception as e:
        await message.answer(f"❌ خطا: {e}", reply_markup=after_task_kb("rename"))
    finally:
        cleanup(file_path, new_path)
        await state.clear()


# ------------------------------------------------------------ compress ----

async def _start_compress(event: Message | CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(event, bot):
        return
    await _cleanup_state_files(event.from_user.id, state)
    await state.set_state(CompressStates.collecting_files)
    await state.update_data(zip_files=[])
    await _show_or_edit(
        event,
        "🗜 <b>ساخت آرشیو فشرده ZIP</b>\n\n"
        "<blockquote>"
        "📎 یک یا چند فایل (سند، عکس، ویدیو یا صوت) را یکی‌یکی یا چندتایی ارسال کنید.\n"
        "پس از پایان ارسال، دکمه سبز <b>«✅ ساخت فایل ZIP»</b> را بزنید."
        "</blockquote>",
        reply_markup=zip_progress_inline_kb(0),
    )


@router.message(F.text == "🗜 فشرده‌سازی فایل")
async def compress_start(message: Message, bot: Bot, state: FSMContext):
    await _start_compress(message, bot, state)


@router.callback_query(F.data == "tool:compress")
async def cb_compress_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    await _start_compress(callback, bot, state)


async def _notify_zip_album_received(message: Message, state: FSMContext, user_id: int, media_group_id: str):
    key = (user_id, f"zip:{media_group_id}")
    try:
        await asyncio.sleep(0.8)
        await _wait_for_pdf_downloads(user_id, timeout=15.0)
        if await state.get_state() != CompressStates.collecting_files.state:
            return
        batch_count = _pdf_album_counts.pop(key, 0)
        if batch_count <= 0:
            return
        data = await state.get_data()
        total_count = len(data.get("zip_files", []))
        await message.answer(
            f"✅ <b>{batch_count} فایل</b> دریافت شد (مجموع: <b>{total_count} فایل</b>).\n"
            "فایل‌های بیشتری بفرستید یا دکمه ساخت ZIP را بزنید:",
            reply_markup=zip_progress_inline_kb(total_count),
        )
    except asyncio.CancelledError:
        return
    finally:
        if _pdf_album_tasks.get(key) is asyncio.current_task():
            _pdf_album_tasks.pop(key, None)
        _pdf_checked_groups.discard(key)


@router.message(CompressStates.collecting_files, F.document | F.photo | F.video | F.audio)
async def compress_collect_file(message: Message, bot: Bot, state: FSMContext):
    uid = message.from_user.id
    mgid = str(message.media_group_id) if message.media_group_id else None
    group_key = (uid, f"zip:{mgid}") if mgid else None

    if not group_key or group_key not in _pdf_checked_groups:
        if not await ensure_access(message, bot):
            return
        if group_key:
            _pdf_checked_groups.add(group_key)

    if message.document:
        file_obj = message.document
        orig_name = message.document.file_name or f"file_{message.message_id}"
    elif message.photo:
        file_obj = message.photo[-1]
        orig_name = f"photo_{message.message_id}.jpg"
    elif message.video:
        file_obj = message.video
        orig_name = message.video.file_name or f"video_{message.message_id}.mp4"
    else:
        file_obj = message.audio
        orig_name = message.audio.file_name or f"audio_{message.message_id}.mp3"

    ev = _pdf_idle_events.setdefault(uid, asyncio.Event())
    _pdf_inflight[uid] = _pdf_inflight.get(uid, 0) + 1
    ev.clear()

    path = new_tmp_path(os.path.splitext(orig_name)[1] or ".bin")
    try:
        await bot.download(file_obj, destination=path)
        async with _get_user_lock(uid):
            if await state.get_state() != CompressStates.collecting_files.state:
                cleanup(path)
                return
            data = await state.get_data()
            items = list(data.get("zip_files", []))
            items.append([message.message_id, path, orig_name])
            await state.update_data(zip_files=items)
            total_count = len(items)

            if group_key:
                _pdf_album_counts[group_key] = _pdf_album_counts.get(group_key, 0) + 1
                old_task = _pdf_album_tasks.get(group_key)
                if old_task and not old_task.done():
                    old_task.cancel()
                _pdf_album_tasks[group_key] = asyncio.create_task(
                    _notify_zip_album_received(message, state, uid, mgid)
                )

        if not group_key:
            await message.answer(
                f"✅ فایل <code>{html.escape(orig_name)}</code> دریافت شد (مجموع: <b>{total_count} فایل</b>).\n"
                "فایل بعدی را بفرستید یا دکمه ساخت ZIP را بزنید:",
                reply_markup=zip_progress_inline_kb(total_count),
            )
    except Exception:
        cleanup(path)
        raise
    finally:
        remaining = _pdf_inflight.get(uid, 1) - 1
        if remaining <= 0:
            _pdf_inflight.pop(uid, None)
            ev.set()
        else:
            _pdf_inflight[uid] = remaining


@router.callback_query(CompressStates.collecting_files, F.data == "zip:clear")
async def cb_zip_clear(callback: CallbackQuery, state: FSMContext):
    uid = callback.from_user.id
    _cancel_user_album_tasks(uid)
    await _wait_for_pdf_downloads(uid)
    _cancel_user_album_tasks(uid)
    async with _get_user_lock(uid):
        data = await state.get_data()
        for item in data.get("zip_files", []):
            cleanup(item[1])
        await state.update_data(zip_files=[])
    await _show_or_edit(
        callback,
        "🗑 <b>لیست فایل‌ها پاک شد.</b>\n\nفایل‌های جدید را ارسال کنید:",
        reply_markup=zip_progress_inline_kb(0),
    )


@router.callback_query(CompressStates.collecting_files, F.data == "zip:finish")
async def cb_zip_finish(callback: CallbackQuery, state: FSMContext):
    uid = callback.from_user.id
    _cancel_user_album_tasks(uid)
    await _wait_for_pdf_downloads(uid)
    _cancel_user_album_tasks(uid)

    async with _get_user_lock(uid):
        data = await state.get_data()
        items = sorted(data.get("zip_files", []), key=lambda x: x[0])
        if not items:
            await callback.answer("هنوز فایلی نفرستاده‌اید!", show_alert=True)
            return
        await state.update_data(zip_files=[])

    await callback.answer("⏳ در حال ساخت فایل ZIP...")
    paths = [p for _, p, _ in items]
    total_mb = sum(bytes_to_mb(os.path.getsize(p)) for p in paths if os.path.exists(p))
    ok, remaining = await check_quota(uid, total_mb)
    if not ok:
        for p in paths:
            cleanup(p)
        await state.clear()
        await callback.message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    status_msg = await callback.message.answer(f"⏳ در حال فشرده‌سازی <b>{len(items)} فایل</b>...")
    zip_path = ""
    try:
        zip_path = compress_files_to_zip([(p, name) for _, p, name in items])
        zip_name = (
            os.path.splitext(items[0][2])[0] + ".zip"
            if len(items) == 1
            else f"archive_{len(items)}_files.zip"
        )
        zip_kb = os.path.getsize(zip_path) / 1024
        await callback.message.answer_document(
            FSInputFile(zip_path, filename=zip_name),
            caption=f"✅ فایل ZIP شما شامل <b>{len(items)} فایل</b> آماده شد (حجم: <b>{zip_kb:.0f} کیلوبایت</b>).",
            reply_markup=after_task_kb("compress"),
        )
        await db.consume_mb(uid, total_mb, INITIAL_FREE_MB)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(f"❌ خطا در ساخت ZIP: {e}", reply_markup=after_task_kb("compress"))
    finally:
        for p in paths:
            cleanup(p)
        cleanup(zip_path)
        await state.clear()


@router.message(CompressStates.collecting_files)
async def compress_need_file(message: Message, state: FSMContext):
    data = await state.get_data()
    count = len(data.get("zip_files", []))
    await message.answer(
        "لطفاً فایل (سند، عکس، ویدیو یا صوت) ارسال کنید یا دکمه ساخت ZIP را بزنید.",
        reply_markup=zip_progress_inline_kb(count),
    )


# --------------------------------------------------------------- unzip ----

async def _start_unzip(event: Message | CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(event, bot):
        return
    await _cleanup_state_files(event.from_user.id, state)
    await state.set_state(UnzipStates.waiting_zip)
    await _show_or_edit(
        event,
        "📂 <b>استخراج فایل ZIP</b>\n\n"
        "<blockquote>"
        "فایل <code>.zip</code> خود را ارسال کنید تا فایل‌های داخل آن (حداکثر ۲۰ فایل) استخراج و برایتان ارسال شوند."
        "</blockquote>",
        reply_markup=cancel_inline_kb(),
    )


@router.callback_query(F.data == "tool:unzip")
async def cb_unzip_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    await _start_unzip(callback, bot, state)


@router.message(UnzipStates.waiting_zip, F.document)
async def unzip_got_file(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    orig_name = message.document.file_name or ""
    if not orig_name.lower().endswith(".zip") and "zip" not in (message.document.mime_type or "").lower():
        await message.answer("لطفاً یک فایل با فرمت <code>.zip</code> ارسال کنید.", reply_markup=cancel_inline_kb())
        return

    size_mb = bytes_to_mb(message.document.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    zip_path = new_tmp_path(".zip")
    await bot.download(message.document, destination=zip_path)
    status_msg = await message.answer("⏳ در حال استخراج فایل‌های داخل ZIP...")
    extracted: list[tuple[str, str]] = []
    try:
        max_bytes = min(50 * 1024 * 1024, int(max(remaining, 1.0) * 1024 * 1024))
        extracted = extract_zip_archive(zip_path, max_files=20, max_total_bytes=max_bytes)
        total_out_mb = sum(bytes_to_mb(os.path.getsize(p)) for p, _ in extracted)
        await status_msg.edit_text(f"📂 تعداد <b>{len(extracted)} فایل</b> استخراج شد؛ در حال ارسال...")
        for file_p, display_name in extracted:
            await message.answer_document(FSInputFile(file_p, filename=display_name))
        await db.consume_mb(message.from_user.id, max(size_mb, total_out_mb), INITIAL_FREE_MB)
        await message.answer(
            f"✅ هر <b>{len(extracted)} فایل</b> با موفقیت استخراج و ارسال شدند.",
            reply_markup=after_task_kb("unzip"),
        )
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(f"❌ خطا در استخراج ZIP: {e}", reply_markup=after_task_kb("unzip"))
    finally:
        cleanup(zip_path)
        for p, _ in extracted:
            cleanup(p)
        await state.clear()


@router.message(UnzipStates.waiting_zip)
async def unzip_need_file(message: Message):
    await message.answer("لطفاً یک فایل ZIP (به‌صورت Document) ارسال کنید.", reply_markup=cancel_inline_kb())


# ---------------------------------------------------------- img convert ----

async def _start_imgconvert(event: Message | CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(event, bot):
        return
    await _cleanup_state_files(event.from_user.id, state)
    await state.set_state(ImageConvertStates.waiting_image)
    await _show_or_edit(
        event,
        "🔄 <b>تبدیل فرمت عکس</b>\n\n"
        "عکسی که می‌خواهید فرمتش (JPG / PNG / WEBP) تغییر کند را ارسال کنید:",
        reply_markup=cancel_inline_kb(),
    )


@router.message(F.text == "🔄 تبدیل فرمت عکس")
async def imgconvert_start(message: Message, bot: Bot, state: FSMContext):
    await _start_imgconvert(message, bot, state)


@router.callback_query(F.data == "tool:imgconvert")
async def cb_imgconvert_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    await _start_imgconvert(callback, bot, state)


@router.message(ImageConvertStates.waiting_image, F.photo | F.document)
async def imgconvert_got_image(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    if message.document and not _is_image_document(message.document):
        await message.answer("این فایل تصویر نیست.", reply_markup=cancel_inline_kb())
        return

    file_obj = message.photo[-1] if message.photo else message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".img")
    await bot.download(file_obj, destination=path)
    await state.update_data(file_path=path, size_mb=size_mb)
    await state.set_state(ImageConvertStates.waiting_format)
    await message.answer("🔄 فرمت مقصد را انتخاب کنید:", reply_markup=image_format_kb())


@router.callback_query(ImageConvertStates.waiting_format, F.data.startswith("imgfmt:"))
async def imgconvert_got_format(callback: CallbackQuery, state: FSMContext):
    target_ext = callback.data.split(":")[1]
    data = await state.get_data()
    file_path = data.get("file_path", "")
    size_mb = data.get("size_mb", 0.0)
    if not file_path or not os.path.exists(file_path):
        await state.clear()
        await callback.answer("فایل موقت پیدا نشد!", show_alert=True)
        await _send_main_menu(callback)
        return

    await callback.answer("⏳ در حال تبدیل فرمت...")
    out_path = ""
    try:
        out_path = convert_image_format(file_path, target_ext)
        await callback.message.answer_document(
            FSInputFile(out_path, filename=f"converted.{target_ext}"),
            caption=f"✅ فرمت عکس با موفقیت به <b>{target_ext.upper()}</b> تبدیل شد.",
            reply_markup=after_task_kb("imgconvert"),
        )
        await db.consume_mb(callback.from_user.id, size_mb, INITIAL_FREE_MB)
        try:
            await callback.message.delete()
        except Exception:
            pass
    except Exception as e:
        await callback.message.answer(f"❌ خطا: {e}", reply_markup=after_task_kb("imgconvert"))
    finally:
        cleanup(file_path, out_path)
        await state.clear()


# ------------------------------------------------------------ img resize ----

async def _start_imgresize(event: Message | CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(event, bot):
        return
    await _cleanup_state_files(event.from_user.id, state)
    await state.set_state(ImageResizeStates.waiting_image)
    await _show_or_edit(
        event,
        "📉 <b>کاهش حجم عکس</b>\n\n"
        "عکسی که می‌خواهید حجمش کاهش یابد را ارسال کنید:",
        reply_markup=cancel_inline_kb(),
    )


@router.message(F.text == "📉 کاهش حجم عکس")
async def imgresize_start(message: Message, bot: Bot, state: FSMContext):
    await _start_imgresize(message, bot, state)


@router.callback_query(F.data == "tool:imgresize")
async def cb_imgresize_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    await _start_imgresize(callback, bot, state)


@router.message(ImageResizeStates.waiting_image, F.photo | F.document)
async def imgresize_got_image(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    if message.document and not _is_image_document(message.document):
        await message.answer("این فایل تصویر نیست.", reply_markup=cancel_inline_kb())
        return

    file_obj = message.photo[-1] if message.photo else message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".img")
    await bot.download(file_obj, destination=path)
    await state.update_data(file_path=path, size_mb=size_mb)
    await state.set_state(ImageResizeStates.waiting_quality)
    await message.answer("📉 سطح کیفیت و کاهش حجم را انتخاب کنید:", reply_markup=image_quality_kb())


@router.callback_query(ImageResizeStates.waiting_quality, F.data.startswith("imgq:"))
async def imgresize_got_quality(callback: CallbackQuery, state: FSMContext):
    quality = int(callback.data.split(":")[1])
    data = await state.get_data()
    file_path = data.get("file_path", "")
    size_mb = data.get("size_mb", 0.0)
    if not file_path or not os.path.exists(file_path):
        await state.clear()
        await callback.answer("فایل موقت پیدا نشد!", show_alert=True)
        await _send_main_menu(callback)
        return

    await callback.answer("⏳ در حال کاهش حجم...")
    out_path = ""
    try:
        out_path = resize_compress_image(file_path, quality=quality)
        new_kb = os.path.getsize(out_path) / 1024
        await callback.message.answer_document(
            FSInputFile(out_path, filename="compressed.jpg"),
            caption=f"✅ حجم عکس با کیفیت <b>{quality}%</b> کاهش یافت (حجم جدید: <b>{new_kb:.0f} کیلوبایت</b>).",
            reply_markup=after_task_kb("imgresize"),
        )
        await db.consume_mb(callback.from_user.id, size_mb, INITIAL_FREE_MB)
        try:
            await callback.message.delete()
        except Exception:
            pass
    except Exception as e:
        await callback.message.answer(f"❌ خطا: {e}", reply_markup=after_task_kb("imgresize"))
    finally:
        cleanup(file_path, out_path)
        await state.clear()


# ---------------------------------------------------------- img dim resize ----

_DIM_LABELS = {
    "1080x1080_crop": "پست اینستاگرام (1080×1080)",
    "1080x1920_crop": "استوری (1080×1920)",
    "1280x720_crop": "کاور یوتیوب (1280×720)",
    "scale50": "نصف سایز (50%)",
}


@router.callback_query(F.data == "tool:imgdim")
async def cb_imgdim_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await state.set_state(ImageDimStates.waiting_image)
    await _show_or_edit(
        callback,
        "📐 <b>تغییر سایز و کادربندی عکس</b>\n\n"
        "<blockquote>"
        "تبدیل سریع به سایز پست/استوری اینستاگرام، یوتیوب، نصف سایز یا ابعاد دلخواه (مثل 800x600)."
        "</blockquote>\n\n"
        "📸 عکسی که می‌خواهید سایزش تغییر کند را ارسال کنید:",
        reply_markup=cancel_inline_kb(),
    )


@router.message(ImageDimStates.waiting_image, F.photo | F.document)
async def imgdim_got_image(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    if message.document and not _is_image_document(message.document):
        await message.answer("این فایل تصویر نیست.", reply_markup=cancel_inline_kb())
        return

    file_obj = message.photo[-1] if message.photo else message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".img")
    await bot.download(file_obj, destination=path)
    await state.update_data(file_path=path, size_mb=size_mb, send_as_doc=bool(message.document))
    await state.set_state(ImageDimStates.waiting_dim)
    await message.answer("📐 ابعاد مورد نظر را انتخاب کنید:", reply_markup=image_resize_dim_kb())


@router.message(ImageDimStates.waiting_image)
async def imgdim_need_image(message: Message):
    await message.answer("لطفاً یک عکس ارسال کنید.", reply_markup=cancel_inline_kb())


async def _finish_imgdim(
    target_msg: Message,
    user_id: int,
    state: FSMContext,
    mode: str,
    custom_size: tuple[int, int] | None = None,
):
    data = await state.get_data()
    file_path = data.get("file_path", "")
    size_mb = data.get("size_mb", 0.0)
    send_as_doc = data.get("send_as_doc", False)
    if not file_path or not os.path.exists(file_path):
        await state.clear()
        await target_msg.answer("❌ فایل موقت پیدا نشد. لطفاً دوباره تلاش کنید.", reply_markup=after_task_kb("imgdim"))
        return

    out_path = ""
    try:
        out_path, (fw, fh) = resize_image_dimensions(file_path, mode, custom_size=custom_size)
        label = _DIM_LABELS.get(mode, f"{fw}×{fh}")
        caption = f"✅ عکس به ابعاد <b>{fw}×{fh}</b> ({label}) تغییر سایز یافت."
        kb = after_task_kb("imgdim")
        if send_as_doc:
            await target_msg.answer_document(
                FSInputFile(out_path, filename=f"resized_{fw}x{fh}.jpg"),
                caption=caption,
                reply_markup=kb,
            )
        else:
            try:
                await target_msg.answer_photo(
                    FSInputFile(out_path, filename=f"resized_{fw}x{fh}.jpg"),
                    caption=caption,
                    reply_markup=kb,
                )
            except Exception:
                await target_msg.answer_document(
                    FSInputFile(out_path, filename=f"resized_{fw}x{fh}.jpg"),
                    caption=caption,
                    reply_markup=kb,
                )
        await db.consume_mb(user_id, size_mb, INITIAL_FREE_MB)
    except Exception as e:
        await target_msg.answer(f"❌ خطا در تغییر سایز: {e}", reply_markup=after_task_kb("imgdim"))
    finally:
        cleanup(file_path, out_path)
        await state.clear()


@router.callback_query(ImageDimStates.waiting_dim, F.data.startswith("imgdim:"))
async def cb_imgdim_choice(callback: CallbackQuery, state: FSMContext):
    mode = callback.data.split(":", 1)[1]
    if mode == "custom":
        await state.set_state(ImageDimStates.waiting_custom_dim)
        await _show_or_edit(
            callback,
            "✏️ <b>ابعاد دلخواه</b>\n\n"
            "عرض و ارتفاع را به پیکسل ارسال کنید (بین ۱۶ تا ۴۰۹۶).\n"
            "مثال: <code>800x600</code> یا <code>1200*800</code>",
            reply_markup=cancel_inline_kb(),
        )
        return

    await callback.answer("⏳ در حال تغییر سایز...")
    await _finish_imgdim(callback.message, callback.from_user.id, state, mode)
    try:
        await callback.message.delete()
    except Exception:
        pass


@router.message(ImageDimStates.waiting_custom_dim, F.text)
async def imgdim_got_custom(message: Message, state: FSMContext):
    # پشتیبانی از اعداد فارسی و انگلیسی و جداکننده‌های x / * / × / فاصله
    persian_digits = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    raw = message.text.translate(persian_digits).strip()
    m = re.match(r"^(\d{2,4})\s*[xX*×,\s]\s*(\d{2,4})$", raw)
    if not m:
        await message.answer(
            "فرمت نامعتبر است! لطفاً به شکل <code>800x600</code> ارسال کنید:",
            reply_markup=cancel_inline_kb(),
        )
        return
    w, h = int(m.group(1)), int(m.group(2))
    await _finish_imgdim(message, message.from_user.id, state, "custom", custom_size=(w, h))


# -------------------------------------------------------------- collage ----

@router.callback_query(F.data == "tool:collage")
async def cb_collage_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await state.set_state(CollageStates.collecting_photos)
    await state.update_data(collage_paths=[])
    await _show_or_edit(
        callback,
        "🖼 <b>ساخت کلاژ (چسباندن چند عکس کنار هم)</b>\n\n"
        "<blockquote>"
        "📸 بین <b>۲ تا ۹ عکس</b> را یکی‌یکی یا چندتایی (به‌صورت آلبوم) ارسال کنید.\n"
        "سپس چیدمان دلخواه (شبکه‌ای، افقی یا عمودی) را با دکمه شیشه‌ای انتخاب کنید."
        "</blockquote>",
        reply_markup=collage_progress_inline_kb(0),
    )


async def _notify_collage_album(message: Message, state: FSMContext, user_id: int, media_group_id: str):
    key = (user_id, f"col:{media_group_id}")
    try:
        await asyncio.sleep(0.8)
        await _wait_for_pdf_downloads(user_id, timeout=15.0)
        if await state.get_state() != CollageStates.collecting_photos.state:
            return
        batch_count = _pdf_album_counts.pop(key, 0)
        if batch_count <= 0:
            return
        data = await state.get_data()
        total_count = len(data.get("collage_paths", []))
        note = " (حداکثر ۹ عکس استفاده می‌شود)" if total_count >= 9 else ""
        await message.answer(
            f"✅ <b>{batch_count} عکس</b> برای کلاژ دریافت شد (مجموع: <b>{total_count} عکس</b>){note}.\n"
            "چیدمان کلاژ را انتخاب کنید یا عکس بیشتری بفرستید:",
            reply_markup=collage_progress_inline_kb(total_count),
        )
    except asyncio.CancelledError:
        return
    finally:
        if _pdf_album_tasks.get(key) is asyncio.current_task():
            _pdf_album_tasks.pop(key, None)
        _pdf_checked_groups.discard(key)


@router.message(CollageStates.collecting_photos, F.photo | F.document)
async def collage_collect_photo(message: Message, bot: Bot, state: FSMContext):
    if message.document and not _is_image_document(message.document):
        await message.answer("این فایل تصویر نیست. لطفاً عکس ارسال کنید.")
        return
    uid = message.from_user.id
    mgid = str(message.media_group_id) if message.media_group_id else None
    group_key = (uid, f"col:{mgid}") if mgid else None

    if not group_key or group_key not in _pdf_checked_groups:
        if not await ensure_access(message, bot):
            return
        if group_key:
            _pdf_checked_groups.add(group_key)

    file_obj = message.photo[-1] if message.photo else message.document
    ext = ".jpg" if message.photo else (os.path.splitext(message.document.file_name or ".jpg")[1] or ".jpg")

    ev = _pdf_idle_events.setdefault(uid, asyncio.Event())
    _pdf_inflight[uid] = _pdf_inflight.get(uid, 0) + 1
    ev.clear()

    path = new_tmp_path(ext)
    try:
        await bot.download(file_obj, destination=path)
        async with _get_user_lock(uid):
            if await state.get_state() != CollageStates.collecting_photos.state:
                cleanup(path)
                return
            data = await state.get_data()
            items = list(data.get("collage_paths", []))
            if len(items) >= 9:
                cleanup(path)
                total_count = len(items)
            else:
                items.append([message.message_id, path])
                await state.update_data(collage_paths=items)
                total_count = len(items)

            if group_key:
                _pdf_album_counts[group_key] = _pdf_album_counts.get(group_key, 0) + 1
                old_task = _pdf_album_tasks.get(group_key)
                if old_task and not old_task.done():
                    old_task.cancel()
                _pdf_album_tasks[group_key] = asyncio.create_task(
                    _notify_collage_album(message, state, uid, mgid)
                )

        if not group_key:
            if total_count < 2:
                await message.answer(
                    "✅ عکس اول دریافت شد. حداقل یک عکس دیگر ارسال کنید:",
                    reply_markup=collage_progress_inline_kb(total_count),
                )
            else:
                await message.answer(
                    f"✅ عکس شماره <b>{total_count}</b> دریافت شد.\n"
                    "چیدمان کلاژ را انتخاب کنید یا عکس بیشتری بفرستید:",
                    reply_markup=collage_progress_inline_kb(total_count),
                )
    except Exception:
        cleanup(path)
        raise
    finally:
        remaining = _pdf_inflight.get(uid, 1) - 1
        if remaining <= 0:
            _pdf_inflight.pop(uid, None)
            ev.set()
        else:
            _pdf_inflight[uid] = remaining


@router.callback_query(CollageStates.collecting_photos, F.data == "collage:clear")
async def cb_collage_clear(callback: CallbackQuery, state: FSMContext):
    uid = callback.from_user.id
    _cancel_user_album_tasks(uid)
    await _wait_for_pdf_downloads(uid)
    _cancel_user_album_tasks(uid)
    async with _get_user_lock(uid):
        data = await state.get_data()
        for p in _extract_photo_paths(data.get("collage_paths", [])):
            cleanup(p)
        await state.update_data(collage_paths=[])
    await _show_or_edit(
        callback,
        "🗑 <b>لیست عکس‌های کلاژ پاک شد.</b>\n\nعکس‌های جدید را ارسال کنید:",
        reply_markup=collage_progress_inline_kb(0),
    )


@router.callback_query(CollageStates.collecting_photos, F.data.in_({"collage:grid", "collage:horizontal", "collage:vertical"}))
async def cb_collage_build(callback: CallbackQuery, state: FSMContext):
    layout = callback.data.split(":", 1)[1]
    uid = callback.from_user.id
    _cancel_user_album_tasks(uid)
    await _wait_for_pdf_downloads(uid)
    _cancel_user_album_tasks(uid)

    async with _get_user_lock(uid):
        data = await state.get_data()
        paths = _extract_photo_paths(data.get("collage_paths", []))
        if len(paths) < 2:
            await callback.answer("برای کلاژ حداقل ۲ عکس ارسال کنید!", show_alert=True)
            return
        await state.update_data(collage_paths=[])

    await callback.answer("⏳ در حال ساخت کلاژ...")
    total_mb = sum(bytes_to_mb(os.path.getsize(p)) for p in paths if os.path.exists(p))
    ok, remaining = await check_quota(uid, total_mb)
    if not ok:
        for p in paths:
            cleanup(p)
        await state.clear()
        await callback.message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    status_msg = await callback.message.answer(f"⏳ در حال ساخت کلاژ از <b>{len(paths)} عکس</b>...")
    out_path = ""
    try:
        out_path = build_collage(paths, layout=layout)
        layout_fa = {"grid": "شبکه‌ای", "horizontal": "افقی", "vertical": "عمودی"}.get(layout, layout)
        caption = f"🖼 کلاژ {layout_fa} شما از <b>{len(paths)} عکس</b> آماده شد!"
        try:
            await callback.message.answer_photo(
                FSInputFile(out_path, filename="collage.jpg"),
                caption=caption,
                reply_markup=after_task_kb("collage"),
            )
        except Exception:
            await callback.message.answer_document(
                FSInputFile(out_path, filename="collage.jpg"),
                caption=caption,
                reply_markup=after_task_kb("collage"),
            )
        await db.consume_mb(uid, total_mb, INITIAL_FREE_MB)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(f"❌ خطا در ساخت کلاژ: {e}", reply_markup=after_task_kb("collage"))
    finally:
        for p in paths:
            cleanup(p)
        cleanup(out_path)
        await state.clear()


@router.message(CollageStates.collecting_photos)
async def collage_invalid_input(message: Message, state: FSMContext):
    data = await state.get_data()
    count = len(data.get("collage_paths", []))
    await message.answer(
        "لطفاً عکس ارسال کنید (۲ تا ۹ عکس) یا یکی از دکمه‌های چیدمان کلاژ را بزنید:",
        reply_markup=collage_progress_inline_kb(count),
    )


# ------------------------------------------------------------ sticker ----

@router.callback_query(F.data == "tool:sticker")
async def cb_sticker_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await state.set_state(ImageStickerStates.waiting_image)
    await _show_or_edit(
        callback,
        "🧩 <b>تبدیل عکس به استیکر تلگرام</b>\n\n"
        "<blockquote>"
        "عکس (یا PNG بدون پس‌زمینه) را ارسال کنید تا با ابعاد استاندارد تلگرام (512px WEBP) به استیکر آماده تبدیل شود."
        "</blockquote>",
        reply_markup=cancel_inline_kb(),
    )


@router.message(ImageStickerStates.waiting_image, F.photo | F.document)
async def sticker_got_image(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    if message.document and not _is_image_document(message.document):
        await message.answer("این فایل تصویر نیست.", reply_markup=cancel_inline_kb())
        return

    file_obj = message.photo[-1] if message.photo else message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".img")
    await bot.download(file_obj, destination=path)
    out_path = ""
    try:
        out_path = image_to_telegram_sticker(path)
        await message.answer_sticker(FSInputFile(out_path, filename="sticker.webp"))
        await message.answer(
            "✅ استیکر شما آماده شد! می‌توانید آن را ذخیره یا فوروارد کنید.",
            reply_markup=after_task_kb("sticker"),
        )
        await db.consume_mb(message.from_user.id, size_mb, INITIAL_FREE_MB)
    except Exception as e:
        await message.answer(f"❌ خطا در ساخت استیکر: {e}", reply_markup=after_task_kb("sticker"))
    finally:
        cleanup(path, out_path)
        await state.clear()


@router.message(ImageStickerStates.waiting_image)
async def sticker_need_image(message: Message):
    await message.answer("لطفاً یک عکس (Photo یا Document) ارسال کنید.", reply_markup=cancel_inline_kb())


# ---------------------------------------------------------- img effects ----

_EFFECT_LABELS = {
    "rot_r": "چرخش ۹۰° راست",
    "rot_l": "چرخش ۹۰° چپ",
    "rot_180": "چرخش ۱۸۰°",
    "gray": "سیاه‌وسفید",
    "blur": "تار کردن (Blur)",
    "enhance": "بهبود رنگ و وضوح",
}


@router.callback_query(F.data == "tool:imgedit")
async def cb_imgedit_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await state.set_state(ImageEditStates.waiting_image)
    await _show_or_edit(
        callback,
        "🎨 <b>فیلتر و چرخش سریع عکس</b>\n\n"
        "عکسی که می‌خواهید ویرایش شود را ارسال کنید:",
        reply_markup=cancel_inline_kb(),
    )


@router.message(ImageEditStates.waiting_image, F.photo | F.document)
async def imgedit_got_image(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    if message.document and not _is_image_document(message.document):
        await message.answer("این فایل تصویر نیست.", reply_markup=cancel_inline_kb())
        return

    file_obj = message.photo[-1] if message.photo else message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".img")
    await bot.download(file_obj, destination=path)
    await state.update_data(file_path=path, size_mb=size_mb, send_as_doc=bool(message.document))
    await state.set_state(ImageEditStates.waiting_effect)
    await message.answer("🎨 فیلتر یا چرخش مورد نظر را انتخاب کنید:", reply_markup=image_effect_kb())


@router.message(ImageEditStates.waiting_image)
async def imgedit_need_image(message: Message):
    await message.answer("لطفاً یک عکس ارسال کنید.", reply_markup=cancel_inline_kb())


@router.callback_query(ImageEditStates.waiting_effect, F.data.startswith("imgefx:"))
async def imgedit_got_effect(callback: CallbackQuery, state: FSMContext):
    effect = callback.data.split(":", 1)[1]
    data = await state.get_data()
    file_path = data.get("file_path", "")
    size_mb = data.get("size_mb", 0.0)
    send_as_doc = data.get("send_as_doc", False)

    if not file_path or not os.path.exists(file_path):
        await state.clear()
        await callback.answer("فایل موقت پیدا نشد!", show_alert=True)
        await _send_main_menu(callback)
        return

    await callback.answer("⏳ در حال اعمال ویرایش...")
    out_path = ""
    try:
        out_path = edit_image_effect(file_path, effect)
        label = _EFFECT_LABELS.get(effect, effect)
        caption = f"✅ ویرایش <b>«{label}»</b> با موفقیت روی عکس اعمال شد."
        kb = after_task_kb("imgedit")
        if send_as_doc:
            await callback.message.answer_document(
                FSInputFile(out_path, filename="edited.jpg"),
                caption=caption,
                reply_markup=kb,
            )
        else:
            try:
                await callback.message.answer_photo(
                    FSInputFile(out_path, filename="edited.jpg"),
                    caption=caption,
                    reply_markup=kb,
                )
            except Exception:
                await callback.message.answer_document(
                    FSInputFile(out_path, filename="edited.jpg"),
                    caption=caption,
                    reply_markup=kb,
                )
        await db.consume_mb(callback.from_user.id, size_mb, INITIAL_FREE_MB)
        try:
            await callback.message.delete()
        except Exception:
            pass
    except Exception as e:
        await callback.message.answer(f"❌ خطا: {e}", reply_markup=after_task_kb("imgedit"))
    finally:
        cleanup(file_path, out_path)
        await state.clear()


# ------------------------------------------------------------ watermark ----

async def _start_watermark(event: Message | CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(event, bot):
        return
    await _cleanup_state_files(event.from_user.id, state)
    await state.set_state(WatermarkStates.waiting_image)
    await _show_or_edit(
        event,
        "🏷 <b>واترمارک حرفه‌ای عکس</b>\n\n"
        "<blockquote>"
        "پشتیبانی کامل از متن فارسی و انگلیسی با خوانایی بالا روی پس‌زمینه‌های روشن و تیره."
        "</blockquote>\n\n"
        "📸 عکسی که می‌خواهید واترمارک شود را ارسال کنید:",
        reply_markup=cancel_inline_kb(),
    )


@router.message(F.text == "🏷 واترمارک عکس")
async def watermark_start(message: Message, bot: Bot, state: FSMContext):
    await _start_watermark(message, bot, state)


@router.callback_query(F.data == "tool:watermark")
async def cb_watermark_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    await _start_watermark(callback, bot, state)


@router.message(WatermarkStates.waiting_image, F.photo | F.document)
async def watermark_got_image(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    if message.document and not _is_image_document(message.document):
        await message.answer("این فایل تصویر نیست.", reply_markup=cancel_inline_kb())
        return

    file_obj = message.photo[-1] if message.photo else message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".img")
    await bot.download(file_obj, destination=path)
    await state.update_data(file_path=path, size_mb=size_mb, send_as_doc=bool(message.document))
    await state.set_state(WatermarkStates.waiting_text)
    await message.answer(
        "✍️ متن واترمارک را ارسال کنید (فارسی یا انگلیسی):",
        reply_markup=cancel_inline_kb(),
    )


@router.message(WatermarkStates.waiting_image)
async def watermark_need_image(message: Message):
    await message.answer("لطفاً یک عکس (به‌صورت Photo یا Document) ارسال کنید.", reply_markup=cancel_inline_kb())


@router.message(WatermarkStates.waiting_text, F.text)
async def watermark_got_text(message: Message, state: FSMContext):
    wm_text = message.text.strip()[:60]
    if not wm_text:
        await message.answer("متن واترمارک نمی‌تواند خالی باشد. لطفاً متن معتبری ارسال کنید:", reply_markup=cancel_inline_kb())
        return

    await state.update_data(watermark_text=wm_text)
    await state.set_state(WatermarkStates.waiting_style)
    await message.answer(
        f"🎨 متن انتخاب‌شده: <b>«{html.escape(wm_text)}»</b>\n\n"
        "حالت و محل قرارگیری واترمارک را انتخاب کنید:",
        reply_markup=watermark_style_kb(),
    )


@router.message(WatermarkStates.waiting_text)
async def watermark_need_text(message: Message):
    await message.answer("لطفاً متن واترمارک را به‌صورت پیام متنی ارسال کنید.", reply_markup=cancel_inline_kb())


@router.callback_query(WatermarkStates.waiting_style, F.data.startswith("wmstyle:"))
async def watermark_got_style(callback: CallbackQuery, state: FSMContext):
    style = callback.data.split(":", 1)[1]
    data = await state.get_data()
    file_path = data.get("file_path", "")
    size_mb = data.get("size_mb", 0.0)
    wm_text = data.get("watermark_text", "")
    send_as_doc = data.get("send_as_doc", False)

    if not file_path or not os.path.exists(file_path):
        await state.clear()
        await callback.answer("❌ تصویر موقت پیدا نشد!", show_alert=True)
        await _send_main_menu(callback)
        return

    await callback.answer("⏳ در حال اعمال واترمارک...")
    out_path = ""
    try:
        out_path = add_watermark_to_image(file_path, wm_text, style=style)
        caption = f"✅ واترمارک <b>«{html.escape(wm_text)}»</b> روی عکس اعمال شد."
        kb = after_task_kb("watermark")
        if send_as_doc:
            await callback.message.answer_document(
                FSInputFile(out_path, filename="watermarked.jpg"),
                caption=caption,
                reply_markup=kb,
            )
        else:
            try:
                await callback.message.answer_photo(
                    FSInputFile(out_path, filename="watermarked.jpg"),
                    caption=caption,
                    reply_markup=kb,
                )
            except Exception:
                await callback.message.answer_document(
                    FSInputFile(out_path, filename="watermarked.jpg"),
                    caption=caption,
                    reply_markup=kb,
                )
        await db.consume_mb(callback.from_user.id, size_mb, INITIAL_FREE_MB)
        try:
            await callback.message.delete()
        except Exception:
            pass
    except Exception as e:
        await callback.message.answer(f"❌ خطا در اعمال واترمارک: {e}", reply_markup=after_task_kb("watermark"))
    finally:
        cleanup(file_path, out_path)
        await state.clear()


# ---------------------------------------------------------- audio -> voice ----

@router.callback_query(F.data == "tool:to_voice")
async def cb_to_voice_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await state.set_state(AudioToVoiceStates.waiting_media)
    await _show_or_edit(
        callback,
        "🎤 <b>تبدیل صوت یا ویدیو به ویس تلگرام</b>\n\n"
        "<blockquote>"
        "فایل صوتی (MP3، M4A، WAV...) یا ویدیو را ارسال کنید تا به <b>ویس واقعی تلگرام</b> با نمایش موج صدا تبدیل شود."
        "</blockquote>",
        reply_markup=cancel_inline_kb(),
    )


@router.message(AudioToVoiceStates.waiting_media, F.audio | F.voice | F.video | F.document)
async def to_voice_got_media(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    file_obj = message.audio or message.voice or message.video or message.document
    if message.document:
        mime = (message.document.mime_type or "").lower()
        ext = os.path.splitext(message.document.file_name or "")[1].lower()
        if not (mime.startswith(("audio/", "video/")) or ext in {".mp3", ".m4a", ".wav", ".ogg", ".flac", ".aac", ".mp4", ".mkv", ".mov"}):
            await message.answer("لطفاً یک فایل صوتی یا ویدیویی ارسال کنید.", reply_markup=cancel_inline_kb())
            return

    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".media")
    await bot.download(file_obj, destination=path)
    status_msg = await message.answer("⏳ در حال تبدیل به ویس تلگرام...")
    out_path = ""
    try:
        out_path = convert_to_voice_note(path)
        await message.answer_voice(
            FSInputFile(out_path, filename="voice.ogg"),
            caption="🎤 ویس شما آماده شد!",
            reply_markup=after_task_kb("to_voice"),
        )
        await db.consume_mb(message.from_user.id, size_mb, INITIAL_FREE_MB)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(f"❌ خطا در تبدیل به ویس: {e}", reply_markup=after_task_kb("to_voice"))
    finally:
        cleanup(path, out_path)
        await state.clear()


@router.message(AudioToVoiceStates.waiting_media)
async def to_voice_need_media(message: Message):
    await message.answer("لطفاً یک فایل صوتی یا ویدیویی ارسال کنید.", reply_markup=cancel_inline_kb())


# ------------------------------------------------------------- video->audio

async def _start_v2a(event: Message | CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(event, bot):
        return
    await _cleanup_state_files(event.from_user.id, state)
    await state.set_state(VideoToAudioStates.waiting_video)
    await _show_or_edit(
        event,
        "🎵 <b>استخراج صدا از ویدیو (MP3)</b>\n\n"
        "فایل ویدیویی خود را ارسال کنید تا صدای آن با فرمت MP3 استخراج شود:",
        reply_markup=cancel_inline_kb(),
    )


@router.message(F.text == "🎵 ویدیو به صوت")
async def v2a_start(message: Message, bot: Bot, state: FSMContext):
    await _start_v2a(message, bot, state)


@router.callback_query(F.data == "tool:v2a")
async def cb_v2a_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    await _start_v2a(callback, bot, state)


@router.message(VideoToAudioStates.waiting_video, F.video | F.document)
async def v2a_got_video(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    file_obj = message.video or message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".mp4")
    await bot.download(file_obj, destination=path)
    status_msg = await message.answer("⏳ در حال استخراج صدا از ویدیو...")
    out_path = ""
    try:
        out_path = extract_audio_from_video(path)
        await message.answer_audio(
            FSInputFile(out_path, filename="audio.mp3"),
            caption="🎵 فایل صوتی با موفقیت استخراج شد.",
            reply_markup=after_task_kb("v2a"),
        )
        await db.consume_mb(message.from_user.id, size_mb, INITIAL_FREE_MB)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(
            f"❌ خطا: {e}\n(مطمئن شوید ffmpeg روی سرور نصب است)",
            reply_markup=after_task_kb("v2a"),
        )
    finally:
        cleanup(path, out_path)
        await state.clear()


@router.message(VideoToAudioStates.waiting_video)
async def v2a_need_video(message: Message):
    await message.answer("لطفاً یک فایل ویدیویی ارسال کنید.", reply_markup=cancel_inline_kb())


# ----------------------------------------------------------- video compress

async def _start_vcompress(event: Message | CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(event, bot):
        return
    await _cleanup_state_files(event.from_user.id, state)
    await state.set_state(VideoCompressStates.waiting_video)
    await _show_or_edit(
        event,
        "📹 <b>کاهش حجم ویدیو</b>\n\n"
        "فایل ویدیویی که می‌خواهید حجمش کاهش یابد را ارسال کنید:",
        reply_markup=cancel_inline_kb(),
    )


@router.message(F.text == "📹 کاهش حجم ویدیو")
async def vcompress_start(message: Message, bot: Bot, state: FSMContext):
    await _start_vcompress(message, bot, state)


@router.callback_query(F.data == "tool:vcompress")
async def cb_vcompress_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    await _start_vcompress(callback, bot, state)


@router.message(VideoCompressStates.waiting_video, F.video | F.document)
async def vcompress_got_video(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    file_obj = message.video or message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".mp4")
    await bot.download(file_obj, destination=path)
    status_msg = await message.answer("⏳ در حال فشرده‌سازی ویدیو... (ممکن است کمی طول بکشد)")
    out_path = ""
    try:
        out_path = compress_video(path)
        new_mb = bytes_to_mb(os.path.getsize(out_path))
        await message.answer_video(
            FSInputFile(out_path, filename="compressed.mp4"),
            caption=f"✅ حجم ویدیو کاهش یافت (حجم جدید: <b>{new_mb:.1f} مگابایت</b>).",
            reply_markup=after_task_kb("vcompress"),
        )
        await db.consume_mb(message.from_user.id, size_mb, INITIAL_FREE_MB)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(
            f"❌ خطا: {e}\n(مطمئن شوید ffmpeg روی سرور نصب است)",
            reply_markup=after_task_kb("vcompress"),
        )
    finally:
        cleanup(path, out_path)
        await state.clear()


@router.message(VideoCompressStates.waiting_video)
async def vcompress_need_video(message: Message):
    await message.answer("لطفاً یک فایل ویدیویی ارسال کنید.", reply_markup=cancel_inline_kb())


# ------------------------------------------------------------- video note ----

@router.callback_query(F.data == "tool:vnote")
async def cb_vnote_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await state.set_state(VideoNoteStates.waiting_video)
    await _show_or_edit(
        callback,
        "⭕️ <b>تبدیل ویدیو به پیام ویدیویی گرد (Video Note)</b>\n\n"
        "<blockquote>"
        "ویدیوی خود را ارسال کنید تا به‌صورت مربعی برش خورده و به پیام ویدیویی گرد تلگرام (حداکثر ۶۰ ثانیه) تبدیل شود."
        "</blockquote>",
        reply_markup=cancel_inline_kb(),
    )


@router.message(VideoNoteStates.waiting_video, F.video | F.document)
async def vnote_got_video(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    file_obj = message.video or message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".mp4")
    await bot.download(file_obj, destination=path)
    status_msg = await message.answer("⏳ در حال ساخت پیام ویدیویی گرد...")
    out_path = ""
    try:
        out_path = video_to_video_note(path)
        await message.answer_video_note(FSInputFile(out_path, filename="video_note.mp4"), length=384)
        await message.answer(
            "⭕️ پیام ویدیویی گرد شما آماده شد!",
            reply_markup=after_task_kb("vnote"),
        )
        await db.consume_mb(message.from_user.id, size_mb, INITIAL_FREE_MB)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(f"❌ خطا در ساخت ویدیو مسیج گرد: {e}", reply_markup=after_task_kb("vnote"))
    finally:
        cleanup(path, out_path)
        await state.clear()


@router.message(VideoNoteStates.waiting_video)
async def vnote_need_video(message: Message):
    await message.answer("لطفاً یک فایل ویدیویی ارسال کنید.", reply_markup=cancel_inline_kb())


# ------------------------------------------------------------ video -> gif ----

@router.callback_query(F.data == "tool:vgif")
async def cb_vgif_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await state.set_state(VideoToGifStates.waiting_video)
    await _show_or_edit(
        callback,
        "🎞 <b>تبدیل ویدیو به GIF</b>\n\n"
        "<blockquote>"
        "ویدیوی خود را ارسال کنید تا (حداکثر ۱۲ ثانیه اول آن) به GIF باکیفیت تبدیل شود."
        "</blockquote>",
        reply_markup=cancel_inline_kb(),
    )


@router.message(VideoToGifStates.waiting_video, F.video | F.document)
async def vgif_got_video(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    file_obj = message.video or message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".mp4")
    await bot.download(file_obj, destination=path)
    status_msg = await message.answer("⏳ در حال تبدیل ویدیو به GIF...")
    out_path = ""
    try:
        out_path = video_to_gif(path)
        await message.answer_animation(
            FSInputFile(out_path, filename="animation.gif"),
            caption="🎞 گیف شما آماده شد!",
            reply_markup=after_task_kb("vgif"),
        )
        await db.consume_mb(message.from_user.id, size_mb, INITIAL_FREE_MB)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(f"❌ خطا در ساخت GIF: {e}", reply_markup=after_task_kb("vgif"))
    finally:
        cleanup(path, out_path)
        await state.clear()


@router.message(VideoToGifStates.waiting_video)
async def vgif_need_video(message: Message):
    await message.answer("لطفاً یک فایل ویدیویی ارسال کنید.", reply_markup=cancel_inline_kb())


# ------------------------------------------------------------ mute video ----

@router.callback_query(F.data == "tool:vmute")
async def cb_vmute_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    await _cleanup_state_files(callback.from_user.id, state)
    await state.set_state(VideoMuteStates.waiting_video)
    await _show_or_edit(
        callback,
        "🔇 <b>حذف صدای ویدیو (بی‌صدا کردن)</b>\n\n"
        "ویدیوی خود را ارسال کنید تا بدون افت کیفیت، صدای آن به‌طور کامل حذف شود:",
        reply_markup=cancel_inline_kb(),
    )


@router.message(VideoMuteStates.waiting_video, F.video | F.document)
async def vmute_got_video(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    file_obj = message.video or message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=account_inline_kb())
        return

    path = new_tmp_path(".mp4")
    await bot.download(file_obj, destination=path)
    status_msg = await message.answer("⏳ در حال حذف صدای ویدیو...")
    out_path = ""
    try:
        out_path = mute_video(path)
        await message.answer_video(
            FSInputFile(out_path, filename="muted.mp4"),
            caption="🔇 صدای ویدیو با موفقیت حذف شد.",
            reply_markup=after_task_kb("vmute"),
        )
        await db.consume_mb(message.from_user.id, size_mb, INITIAL_FREE_MB)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(f"❌ خطا در بی‌صدا کردن ویدیو: {e}", reply_markup=after_task_kb("vmute"))
    finally:
        cleanup(path, out_path)
        await state.clear()


@router.message(VideoMuteStates.waiting_video)
async def vmute_need_video(message: Message):
    await message.answer("لطفاً یک فایل ویدیویی ارسال کنید.", reply_markup=cancel_inline_kb())


# --------------------------------------------------------------- buy ----

async def _start_buy(event: Message | CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(event, bot):
        return
    await _cleanup_state_files(event.from_user.id, state)
    await state.set_state(BuyStates.waiting_amount)
    text = (
        "💳 <b>خرید حجم اضافه (دائمی)</b>\n\n"
        f"<blockquote>💰 تعرفه: هر ۱۰۰ مگابایت <b>{PRICE_PER_100MB:,} تومان</b></blockquote>\n\n"
        "یکی از بسته‌های آماده زیر را انتخاب کنید یا مقدار دلخواه را وارد نمایید:"
    )
    await _show_or_edit(event, text, reply_markup=buy_packages_kb(PRICE_PER_100MB))


async def _show_payment_card(event: Message | CallbackQuery, state: FSMContext, mb_amount: int):
    price = math.ceil(mb_amount / 100 * PRICE_PER_100MB)
    await state.update_data(mb_amount=mb_amount, price=price)
    await state.set_state(BuyStates.waiting_receipt)

    owner_line = f"\n👤 به نام: <b>{html.escape(CARD_OWNER)}</b>" if CARD_OWNER else ""
    text = (
        "🧾 <b>فاکتور خرید حجم</b>\n\n"
        "<blockquote>"
        f"📦 مقدار حجم: <b>{mb_amount} مگابایت</b>\n"
        f"💰 مبلغ قابل پرداخت: <b>{price:,} تومان</b>\n\n"
        f"💳 شماره کارت:\n<code>{CARD_NUMBER}</code>{owner_line}"
        "</blockquote>\n\n"
        "پس از واریز، <b>تصویر رسید پرداخت</b> را همینجا ارسال کنید:"
    )
    await _show_or_edit(event, text, reply_markup=payment_card_kb(CARD_NUMBER))


@router.message(F.text == "💳 خرید حجم")
async def buy_start(message: Message, bot: Bot, state: FSMContext):
    await _start_buy(message, bot, state)


@router.callback_query(F.data == "menu:buy")
async def cb_buy_start(callback: CallbackQuery, bot: Bot, state: FSMContext):
    await _start_buy(callback, bot, state)


@router.callback_query(F.data.startswith("buy_pkg:"))
async def cb_buy_package(callback: CallbackQuery, bot: Bot, state: FSMContext):
    if not await ensure_access(callback, bot):
        return
    val = callback.data.split(":", 1)[1]
    if val == "custom":
        await state.set_state(BuyStates.waiting_amount)
        await _show_or_edit(
            callback,
            "✏️ <b>مقدار دلخواه حجم</b>\n\n"
            f"تعداد مگابایت مورد نظر را به‌صورت عدد ارسال کنید (مثلاً <code>250</code>).\n"
            f"تعرفه: هر ۱۰۰ مگابایت <b>{PRICE_PER_100MB:,} تومان</b>",
            reply_markup=cancel_inline_kb(),
        )
        return

    if val.isdigit() and int(val) > 0:
        await _show_payment_card(callback, state, int(val))


@router.message(BuyStates.waiting_amount, F.text)
async def buy_got_amount(message: Message, state: FSMContext):
    text = message.text.strip()
    if not text.isdigit() or int(text) <= 0:
        await message.answer(
            "لطفاً یک عدد معتبر (مثلاً <code>200</code>) ارسال کنید.",
            reply_markup=cancel_inline_kb(),
        )
        return
    await _show_payment_card(message, state, int(text))


@router.message(BuyStates.waiting_receipt, F.photo | F.document)
async def buy_got_receipt(message: Message, bot: Bot, state: FSMContext):
    data = await state.get_data()
    mb_amount = data["mb_amount"]
    price = data["price"]

    file_id = message.photo[-1].file_id if message.photo else message.document.file_id
    order_id = await db.create_order(message.from_user.id, mb_amount, price, file_id)

    await message.answer(
        f"✅ <b>رسید شما با شماره سفارش #{order_id} ثبت شد.</b>\n"
        "پس از بررسی و تایید ادمین، حجم به‌صورت خودکار به حساب شما اضافه می‌شود.",
        reply_markup=after_task_kb(),
    )
    await state.clear()

    caption = (
        f"🧾 <b>درخواست خرید حجم جدید #{order_id}</b>\n"
        f"👤 کاربر: {html.escape(message.from_user.full_name)} (@{message.from_user.username or '-'})\n"
        f"🆔 آیدی: <code>{message.from_user.id}</code>\n"
        f"📦 مقدار: <b>{mb_amount} مگابایت</b>\n"
        f"💰 مبلغ: <b>{price:,} تومان</b>"
    )

    admins = ADMIN_IDS or set()
    for admin_id in admins:
        try:
            if message.photo:
                await bot.send_photo(admin_id, file_id, caption=caption, reply_markup=order_decision_kb(order_id))
            else:
                await bot.send_document(admin_id, file_id, caption=caption, reply_markup=order_decision_kb(order_id))
        except Exception:
            continue


@router.message(BuyStates.waiting_receipt)
async def buy_need_receipt(message: Message):
    await message.answer("لطفاً تصویر یا فایل رسید پرداخت را ارسال کنید.", reply_markup=cancel_inline_kb())
