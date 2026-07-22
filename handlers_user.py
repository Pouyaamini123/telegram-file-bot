import os
import math
import asyncio

from aiogram import Router, Bot, F
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, FSInputFile

import database as db
from config import DAILY_FREE_MB, PRICE_PER_100MB, CARD_NUMBER, CARD_OWNER, ADMIN_IDS, REFERRAL_BONUS_MB
from keyboards import (
    main_menu_kb,
    cancel_kb,
    pdf_progress_kb,
    join_channels_kb,
    order_decision_kb,
    image_format_kb,
    image_quality_kb,
)
from states import (
    PdfStates,
    RenameStates,
    CompressStates,
    BuyStates,
    ImageConvertStates,
    ImageResizeStates,
    WatermarkStates,
    VideoToAudioStates,
    VideoCompressStates,
    TicketStates,
)
from membership import get_not_joined_channels
from common import ensure_access, bytes_to_mb, check_quota, quota_exceeded_text
from file_utils import (
    new_tmp_path,
    build_pdf_from_images,
    compress_file_to_zip,
    rename_file,
    cleanup,
    sanitize_filename,
    convert_image_format,
    resize_compress_image,
    add_watermark_to_image,
    extract_audio_from_video,
    compress_video,
)

router = Router(name="user")

CANCEL_TEXT = "❌ لغو عملیات"

# قفل جداگانه برای هر کاربر تا وقتی چند عکس همزمان (آلبوم) ارسال می‌شود،
# race condition روی خواندن/نوشتن state باعث گم شدن عکس‌های قبلی نشود.
_user_locks: dict[int, asyncio.Lock] = {}


def _get_user_lock(user_id: int) -> asyncio.Lock:
    lock = _user_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _user_locks[user_id] = lock
    return lock


# ---------------------------------------------------------------- start ----

@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot, state: FSMContext, command: CommandObject = None):
    await state.clear()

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
                f"🎁 یک نفر با لینک دعوت شما وارد ربات شد و {REFERRAL_BONUS_MB:.0f} مگابایت به حساب شما اضافه شد!",
            )
        except Exception:
            pass

    not_joined = await get_not_joined_channels(bot, message.from_user.id)
    if not_joined:
        await message.answer(
            "👋 سلام! برای استفاده از ربات ابتدا باید عضو کانال‌های زیر شوید:",
            reply_markup=join_channels_kb(not_joined),
        )
        return

    await message.answer(
        "👋 سلام! به ربات خوش آمدید.\n\n"
        "امکانات ربات:\n"
        "📄 تبدیل چند عکس به یک فایل PDF\n"
        "✏️ تغییر نام فایل\n"
        "🗜 فشرده‌سازی فایل (zip)\n"
        "🔄 تبدیل فرمت عکس (jpg/png/webp)\n"
        "📉 کاهش حجم/کیفیت عکس\n"
        "🏷 اضافه کردن واترمارک به عکس\n"
        "🎵 استخراج صدا از ویدیو\n"
        "📹 کاهش حجم ویدیو\n\n"
        f"هر کاربر روزانه {DAILY_FREE_MB} مگابایت حجم رایگان دارد.",
        reply_markup=main_menu_kb(),
    )


@router.callback_query(F.data == "check_membership")
async def cb_check_membership(callback: CallbackQuery, bot: Bot):
    not_joined = await get_not_joined_channels(bot, callback.from_user.id)
    if not_joined:
        await callback.answer("هنوز در همه کانال‌ها عضو نشده‌اید!", show_alert=True)
        return
    await callback.message.edit_text("✅ عضویت شما تایید شد.")
    await callback.message.answer("می‌توانید از منوی زیر استفاده کنید:", reply_markup=main_menu_kb())
    await callback.answer()


@router.message(Command("cancel"))
@router.message(F.text == CANCEL_TEXT)
async def cmd_cancel(message: Message, state: FSMContext):
    data = await state.get_data()
    for key in ("photo_paths",):
        for p in data.get(key, []):
            cleanup(p)
    await state.clear()
    await message.answer("عملیات لغو شد.", reply_markup=main_menu_kb())


# ------------------------------------------------------------- referral ----

@router.message(F.text == "🎁 دعوت دوستان")
async def referral_info(message: Message, bot: Bot):
    if not await ensure_access(message, bot):
        return
    user = await db.get_user(message.from_user.id)
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start={message.from_user.id}"
    await message.answer(
        "🎁 دوستان خود را دعوت کنید و حجم رایگان بگیرید!\n\n"
        f"به ازای هر دوست که با لینک شما وارد ربات شود، {REFERRAL_BONUS_MB:.0f} مگابایت هدیه می‌گیرید.\n\n"
        f"لینک اختصاصی شما:\n{link}\n\n"
        f"تعداد دعوت‌های موفق شما: {user['referral_count']}"
    )


# --------------------------------------------------------------- ticket ----

@router.message(F.text == "🎫 پشتیبانی")
async def ticket_start(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    await state.set_state(TicketStates.waiting_message)
    await message.answer("پیام خود را برای پشتیبانی بنویسید:", reply_markup=cancel_kb())


@router.message(TicketStates.waiting_message, F.text)
async def ticket_got_message(message: Message, bot: Bot, state: FSMContext):
    await state.clear()
    ticket_id = await db.create_ticket(message.from_user.id, message.text)
    await message.answer("✅ پیام شما ثبت شد و به‌زودی پاسخ داده می‌شود.", reply_markup=main_menu_kb())

    caption = (
        f"🎫 تیکت جدید #{ticket_id}\n"
        f"کاربر: {message.from_user.full_name} (@{message.from_user.username or '-'})\n"
        f"آیدی: {message.from_user.id}\n\n"
        f"متن پیام:\n{message.text}\n\n"
        f"برای پاسخ: /reply {ticket_id} متن پاسخ"
    )
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(admin_id, caption)
        except Exception:
            continue


# -------------------------------------------------------------- account ----

@router.message(F.text == "👤 حساب من")
async def account_info(message: Message, bot: Bot):
    if not await ensure_access(message, bot):
        return
    user = await db.get_user(message.from_user.id)
    remaining = await db.get_remaining_mb(message.from_user.id, DAILY_FREE_MB)
    await message.answer(
        "👤 اطلاعات حساب شما:\n\n"
        f"سهمیه رایگان روزانه: {DAILY_FREE_MB} مگابایت\n"
        f"حجم خریداری‌شده باقیمانده: {user['bonus_mb']:.1f} مگابایت\n"
        f"مصرف امروز: {user['used_today_mb']:.1f} مگابایت\n"
        f"قابل استفاده امروز: {remaining:.1f} مگابایت"
    )


# ---------------------------------------------------------------- PDF ----

@router.message(F.text == "📄 عکس به PDF")
async def pdf_start(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    await state.set_state(PdfStates.collecting_photos)
    await state.update_data(photo_paths=[])
    await message.answer(
        "عکس‌های خود را یکی‌یکی یا چندتایی ارسال کنید.\n"
        "وقتی تمام شد، روی «✅ پایان و ساخت PDF» بزنید.",
        reply_markup=pdf_progress_kb(),
    )


@router.message(PdfStates.collecting_photos, F.photo)
async def pdf_collect_photo(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    photo = message.photo[-1]
    path = new_tmp_path(".jpg")
    await bot.download(photo, destination=path)

    async with _get_user_lock(message.from_user.id):
        data = await state.get_data()
        paths = data.get("photo_paths", [])
        paths.append(path)
        await state.update_data(photo_paths=paths)
        count = len(paths)

    await message.answer(f"✅ عکس {count} دریافت شد. عکس بعدی را بفرستید یا پایان را بزنید.")


@router.message(PdfStates.collecting_photos, F.document)
async def pdf_collect_photo_as_doc(message: Message, bot: Bot, state: FSMContext):
    if not (message.document.mime_type or "").startswith("image/"):
        await message.answer("این فایل تصویر نیست. لطفاً عکس ارسال کنید.")
        return
    if not await ensure_access(message, bot):
        return
    path = new_tmp_path(os.path.splitext(message.document.file_name or ".jpg")[1] or ".jpg")
    await bot.download(message.document, destination=path)

    async with _get_user_lock(message.from_user.id):
        data = await state.get_data()
        paths = data.get("photo_paths", [])
        paths.append(path)
        await state.update_data(photo_paths=paths)
        count = len(paths)

    await message.answer(f"✅ عکس {count} دریافت شد. عکس بعدی را بفرستید یا پایان را بزنید.")


@router.message(PdfStates.collecting_photos, F.text == "✅ پایان و ساخت PDF")
async def pdf_finish(message: Message, state: FSMContext):
    data = await state.get_data()
    paths = data.get("photo_paths", [])
    if not paths:
        await message.answer("هنوز عکسی نفرستاده‌اید!")
        return

    total_mb = sum(bytes_to_mb(os.path.getsize(p)) for p in paths)
    ok, remaining = await check_quota(message.from_user.id, total_mb)
    if not ok:
        for p in paths:
            cleanup(p)
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=main_menu_kb())
        return

    await message.answer("⏳ در حال ساخت فایل PDF...")
    try:
        pdf_path = build_pdf_from_images(paths)
        pdf_size_mb = bytes_to_mb(os.path.getsize(pdf_path))
        await message.answer_document(FSInputFile(pdf_path, filename="output.pdf"))
        await db.consume_mb(message.from_user.id, total_mb, DAILY_FREE_MB)
    except Exception as e:
        await message.answer(f"❌ خطا در ساخت PDF: {e}")
    finally:
        for p in paths:
            cleanup(p)
        cleanup(locals().get("pdf_path", ""))
        await state.clear()
        await message.answer("منوی اصلی:", reply_markup=main_menu_kb())


@router.message(PdfStates.collecting_photos)
async def pdf_invalid_input(message: Message):
    await message.answer("لطفاً عکس ارسال کنید یا «✅ پایان و ساخت PDF» را بزنید.")


# ------------------------------------------------------------- rename ----

@router.message(F.text == "✏️ تغییر نام فایل")
async def rename_start(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    await state.set_state(RenameStates.waiting_file)
    await message.answer("فایلی که می‌خواهید نامش تغییر کند را ارسال کنید.", reply_markup=cancel_kb())


@router.message(RenameStates.waiting_file, F.document)
async def rename_got_file(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    size_mb = bytes_to_mb(message.document.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=main_menu_kb())
        return

    orig_name = message.document.file_name or "file"
    path = new_tmp_path(os.path.splitext(orig_name)[1])
    await bot.download(message.document, destination=path)
    await state.update_data(file_path=path, size_mb=size_mb, orig_name=orig_name)
    await state.set_state(RenameStates.waiting_new_name)
    await message.answer("نام جدید فایل را ارسال کنید (بدون نیاز به پسوند، پسوند خودکار حفظ می‌شود).")


@router.message(RenameStates.waiting_file)
async def rename_need_file(message: Message):
    await message.answer("لطفاً یک فایل (به صورت Document) ارسال کنید.")


@router.message(RenameStates.waiting_new_name, F.text)
async def rename_got_name(message: Message, state: FSMContext):
    data = await state.get_data()
    file_path = data["file_path"]
    size_mb = data["size_mb"]
    new_name = sanitize_filename(message.text)

    try:
        new_path = rename_file(file_path, new_name)
        await message.answer_document(FSInputFile(new_path, filename=os.path.basename(new_path).split("_", 1)[1]))
        await db.consume_mb(message.from_user.id, size_mb, DAILY_FREE_MB)
    except Exception as e:
        await message.answer(f"❌ خطا: {e}")
    finally:
        cleanup(file_path, locals().get("new_path", ""))
        await state.clear()
        await message.answer("منوی اصلی:", reply_markup=main_menu_kb())


# ------------------------------------------------------------ compress ----

@router.message(F.text == "🗜 فشرده‌سازی فایل")
async def compress_start(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    await state.set_state(CompressStates.waiting_file)
    await message.answer("فایلی که می‌خواهید فشرده شود را ارسال کنید.", reply_markup=cancel_kb())


@router.message(CompressStates.waiting_file, F.document)
async def compress_got_file(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    size_mb = bytes_to_mb(message.document.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=main_menu_kb())
        return

    orig_name = message.document.file_name or "file"
    path = new_tmp_path(os.path.splitext(orig_name)[1])
    await bot.download(message.document, destination=path)

    await message.answer("⏳ در حال فشرده‌سازی...")
    try:
        zip_path = compress_file_to_zip(path, arcname=orig_name)
        await message.answer_document(FSInputFile(zip_path, filename=os.path.splitext(orig_name)[0] + ".zip"))
        await db.consume_mb(message.from_user.id, size_mb, DAILY_FREE_MB)
    except Exception as e:
        await message.answer(f"❌ خطا: {e}")
    finally:
        cleanup(path, locals().get("zip_path", ""))
        await state.clear()
        await message.answer("منوی اصلی:", reply_markup=main_menu_kb())


@router.message(CompressStates.waiting_file)
async def compress_need_file(message: Message):
    await message.answer("لطفاً یک فایل (به صورت Document) ارسال کنید.")


# ---------------------------------------------------------- img convert ----

@router.message(F.text == "🔄 تبدیل فرمت عکس")
async def imgconvert_start(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    await state.set_state(ImageConvertStates.waiting_image)
    await message.answer("عکسی که می‌خواهید فرمتش تغییر کند را ارسال کنید.", reply_markup=cancel_kb())


@router.message(ImageConvertStates.waiting_image, F.photo | F.document)
async def imgconvert_got_image(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    if message.document and not (message.document.mime_type or "").startswith("image/"):
        await message.answer("این فایل تصویر نیست.")
        return

    file_obj = message.photo[-1] if message.photo else message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=main_menu_kb())
        return

    path = new_tmp_path(".img")
    await bot.download(file_obj, destination=path)
    await state.update_data(file_path=path, size_mb=size_mb)
    await state.set_state(ImageConvertStates.waiting_format)
    await message.answer("فرمت مقصد را انتخاب کنید:", reply_markup=image_format_kb())


@router.callback_query(ImageConvertStates.waiting_format, F.data.startswith("imgfmt:"))
async def imgconvert_got_format(callback: CallbackQuery, state: FSMContext):
    target_ext = callback.data.split(":")[1]
    data = await state.get_data()
    file_path, size_mb = data["file_path"], data["size_mb"]

    try:
        out_path = convert_image_format(file_path, target_ext)
        await callback.message.answer_document(FSInputFile(out_path, filename=f"converted.{target_ext}"))
        await db.consume_mb(callback.from_user.id, size_mb, DAILY_FREE_MB)
    except Exception as e:
        await callback.message.answer(f"❌ خطا: {e}")
    finally:
        cleanup(file_path, locals().get("out_path", ""))
        await state.clear()
        await callback.message.answer("منوی اصلی:", reply_markup=main_menu_kb())
        await callback.answer()


# ------------------------------------------------------------ img resize ----

@router.message(F.text == "📉 کاهش حجم عکس")
async def imgresize_start(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    await state.set_state(ImageResizeStates.waiting_image)
    await message.answer("عکسی که می‌خواهید حجمش کاهش یابد را ارسال کنید.", reply_markup=cancel_kb())


@router.message(ImageResizeStates.waiting_image, F.photo | F.document)
async def imgresize_got_image(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    if message.document and not (message.document.mime_type or "").startswith("image/"):
        await message.answer("این فایل تصویر نیست.")
        return

    file_obj = message.photo[-1] if message.photo else message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=main_menu_kb())
        return

    path = new_tmp_path(".img")
    await bot.download(file_obj, destination=path)
    await state.update_data(file_path=path, size_mb=size_mb)
    await state.set_state(ImageResizeStates.waiting_quality)
    await message.answer("سطح کیفیت/حجم موردنظر را انتخاب کنید:", reply_markup=image_quality_kb())


@router.callback_query(ImageResizeStates.waiting_quality, F.data.startswith("imgq:"))
async def imgresize_got_quality(callback: CallbackQuery, state: FSMContext):
    quality = int(callback.data.split(":")[1])
    data = await state.get_data()
    file_path, size_mb = data["file_path"], data["size_mb"]

    try:
        out_path = resize_compress_image(file_path, quality=quality)
        await callback.message.answer_document(FSInputFile(out_path, filename="compressed.jpg"))
        await db.consume_mb(callback.from_user.id, size_mb, DAILY_FREE_MB)
    except Exception as e:
        await callback.message.answer(f"❌ خطا: {e}")
    finally:
        cleanup(file_path, locals().get("out_path", ""))
        await state.clear()
        await callback.message.answer("منوی اصلی:", reply_markup=main_menu_kb())
        await callback.answer()


# ------------------------------------------------------------ watermark ----

@router.message(F.text == "🏷 واترمارک عکس")
async def watermark_start(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    await state.set_state(WatermarkStates.waiting_image)
    await message.answer("عکسی که می‌خواهید واترمارک شود را ارسال کنید.", reply_markup=cancel_kb())


@router.message(WatermarkStates.waiting_image, F.photo | F.document)
async def watermark_got_image(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    if message.document and not (message.document.mime_type or "").startswith("image/"):
        await message.answer("این فایل تصویر نیست.")
        return

    file_obj = message.photo[-1] if message.photo else message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=main_menu_kb())
        return

    path = new_tmp_path(".img")
    await bot.download(file_obj, destination=path)
    await state.update_data(file_path=path, size_mb=size_mb)
    await state.set_state(WatermarkStates.waiting_text)
    await message.answer("متن واترمارک را ارسال کنید:")


@router.message(WatermarkStates.waiting_text, F.text)
async def watermark_got_text(message: Message, state: FSMContext):
    data = await state.get_data()
    file_path, size_mb = data["file_path"], data["size_mb"]

    try:
        out_path = add_watermark_to_image(file_path, message.text.strip()[:60])
        await message.answer_document(FSInputFile(out_path, filename="watermarked.jpg"))
        await db.consume_mb(message.from_user.id, size_mb, DAILY_FREE_MB)
    except Exception as e:
        await message.answer(f"❌ خطا: {e}")
    finally:
        cleanup(file_path, locals().get("out_path", ""))
        await state.clear()
        await message.answer("منوی اصلی:", reply_markup=main_menu_kb())


# ------------------------------------------------------------- video->audio

@router.message(F.text == "🎵 ویدیو به صوت")
async def v2a_start(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    await state.set_state(VideoToAudioStates.waiting_video)
    await message.answer("فایل ویدیویی را ارسال کنید.", reply_markup=cancel_kb())


@router.message(VideoToAudioStates.waiting_video, F.video | F.document)
async def v2a_got_video(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    file_obj = message.video or message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=main_menu_kb())
        return

    path = new_tmp_path(".mp4")
    await bot.download(file_obj, destination=path)
    await message.answer("⏳ در حال استخراج صدا...")
    try:
        out_path = extract_audio_from_video(path)
        await message.answer_audio(FSInputFile(out_path, filename="audio.mp3"))
        await db.consume_mb(message.from_user.id, size_mb, DAILY_FREE_MB)
    except Exception as e:
        await message.answer(f"❌ خطا: {e}\n(مطمئن شوید ffmpeg روی سرور نصب است)")
    finally:
        cleanup(path, locals().get("out_path", ""))
        await state.clear()
        await message.answer("منوی اصلی:", reply_markup=main_menu_kb())


@router.message(VideoToAudioStates.waiting_video)
async def v2a_need_video(message: Message):
    await message.answer("لطفاً یک فایل ویدیویی ارسال کنید.")


# ----------------------------------------------------------- video compress

@router.message(F.text == "📹 کاهش حجم ویدیو")
async def vcompress_start(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    await state.set_state(VideoCompressStates.waiting_video)
    await message.answer("فایل ویدیویی که می‌خواهید حجمش کاهش یابد را ارسال کنید.", reply_markup=cancel_kb())


@router.message(VideoCompressStates.waiting_video, F.video | F.document)
async def vcompress_got_video(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    file_obj = message.video or message.document
    size_mb = bytes_to_mb(file_obj.file_size or 0)
    ok, remaining = await check_quota(message.from_user.id, size_mb)
    if not ok:
        await state.clear()
        await message.answer(quota_exceeded_text(remaining), reply_markup=main_menu_kb())
        return

    path = new_tmp_path(".mp4")
    await bot.download(file_obj, destination=path)
    await message.answer("⏳ در حال فشرده‌سازی ویدیو... (ممکن است کمی طول بکشد)")
    try:
        out_path = compress_video(path)
        await message.answer_video(FSInputFile(out_path, filename="compressed.mp4"))
        await db.consume_mb(message.from_user.id, size_mb, DAILY_FREE_MB)
    except Exception as e:
        await message.answer(f"❌ خطا: {e}\n(مطمئن شوید ffmpeg روی سرور نصب است)")
    finally:
        cleanup(path, locals().get("out_path", ""))
        await state.clear()
        await message.answer("منوی اصلی:", reply_markup=main_menu_kb())


@router.message(VideoCompressStates.waiting_video)
async def vcompress_need_video(message: Message):
    await message.answer("لطفاً یک فایل ویدیویی ارسال کنید.")


# --------------------------------------------------------------- buy ----

@router.message(F.text == "💳 خرید حجم")
async def buy_start(message: Message, bot: Bot, state: FSMContext):
    if not await ensure_access(message, bot):
        return
    await state.set_state(BuyStates.waiting_amount)
    await message.answer(
        f"چند مگابایت حجم می‌خواهید بخرید؟\n"
        f"قیمت: هر 100 مگابایت {PRICE_PER_100MB:,} تومان\n\n"
        f"عدد مگابایت مورد نظر را ارسال کنید (مثلاً 200):",
        reply_markup=cancel_kb(),
    )


@router.message(BuyStates.waiting_amount, F.text)
async def buy_got_amount(message: Message, state: FSMContext):
    text = message.text.strip()
    if not text.isdigit() or int(text) <= 0:
        await message.answer("لطفاً یک عدد معتبر (مثلاً 200) ارسال کنید.")
        return

    mb_amount = int(text)
    price = math.ceil(mb_amount / 100 * PRICE_PER_100MB)
    await state.update_data(mb_amount=mb_amount, price=price)
    await state.set_state(BuyStates.waiting_receipt)

    owner_line = f"\nبه نام: {CARD_OWNER}" if CARD_OWNER else ""
    await message.answer(
        f"مبلغ قابل پرداخت: {price:,} تومان\n\n"
        f"لطفاً این مبلغ را به شماره کارت زیر واریز کنید:\n"
        f"💳 {CARD_NUMBER}{owner_line}\n\n"
        "پس از واریز، تصویر رسید پرداخت را همینجا ارسال کنید.",
        reply_markup=cancel_kb(),
    )


@router.message(BuyStates.waiting_receipt, F.photo | F.document)
async def buy_got_receipt(message: Message, bot: Bot, state: FSMContext):
    data = await state.get_data()
    mb_amount = data["mb_amount"]
    price = data["price"]

    file_id = message.photo[-1].file_id if message.photo else message.document.file_id
    order_id = await db.create_order(message.from_user.id, mb_amount, price, file_id)

    await message.answer(
        "✅ رسید شما ثبت شد و برای بررسی به ادمین ارسال شد.\n"
        "پس از تایید، حجم به حساب شما اضافه می‌شود.",
        reply_markup=main_menu_kb(),
    )
    await state.clear()

    caption = (
        f"🧾 درخواست خرید حجم جدید\n"
        f"کاربر: {message.from_user.full_name} (@{message.from_user.username or '-'})\n"
        f"آیدی: {message.from_user.id}\n"
        f"مقدار: {mb_amount} مگابایت\n"
        f"مبلغ: {price:,} تومان\n"
        f"شماره سفارش: {order_id}"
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
    await message.answer("لطفاً تصویر یا فایل رسید پرداخت را ارسال کنید.")
