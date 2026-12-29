import html
import secrets
import string

from aiogram import Router, Bot, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery

import database as db
from keyboards import (
    admin_panel_inline_kb,
    admin_orders_list_kb,
    admin_tickets_list_kb,
    admin_gifts_kb,
    order_decision_kb,
    cancel_inline_kb,
)
from states import AdminStates

router = Router(name="admin")


async def _is_admin(user_id: int) -> bool:
    return await db.is_admin(user_id)


async def _admin_panel_data() -> tuple[str, object]:
    stats = await db.get_stats()
    text = (
        "🛠 <b>پنل مدیریت ربات</b>\n\n"
        "<blockquote>"
        f"👥 تعداد کاربران: <b>{stats['users_count']}</b>\n"
        f"📢 کانال‌های اجباری: <b>{stats['channels_count']}</b>\n"
        f"🧾 سفارش‌های در انتظار: <b>{stats['pending_orders']}</b>\n"
        f"🎫 تیکت‌های باز: <b>{stats['open_tickets']}</b>\n"
        f"🎟 کدهای هدیه فعال: <b>{stats.get('active_gifts', 0)}</b>"
        "</blockquote>\n\n"
        "دستورات متنی سریع:\n"
        "<code>/addcreditall 5</code> — هدیه حجم به همه کاربران\n"
        "<code>/newgift CODE 50 10</code> — ساخت کد هدیه\n"
        "<code>/removechannel @channel</code> — حذف کانال\n"
        "<code>/addcredit user_id mb</code> — افزودن حجم دستی\n"
        "<code>/ban user_id</code> | <code>/unban user_id</code>\n"
        "<code>/addadmin user_id</code> — افزودن ادمین\n"
        "<code>/reply ticket_id متن</code> — پاسخ به تیکت"
    )
    kb = admin_panel_inline_kb(
        pending_orders=stats["pending_orders"],
        open_tickets=stats["open_tickets"],
    )
    return text, kb


@router.message(Command("admin"))
async def admin_panel(message: Message):
    if not await _is_admin(message.from_user.id):
        return
    text, kb = await _admin_panel_data()
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "admin:panel")
async def cb_admin_panel(callback: CallbackQuery, state: FSMContext):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    await state.clear()
    text, kb = await _admin_panel_data()
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except Exception:
        await callback.message.answer(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "admin:orders")
async def cb_admin_orders(callback: CallbackQuery):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    orders = await db.list_pending_orders(limit=10)
    if not orders:
        text = "🧾 <b>سفارش‌های در انتظار</b>\n\n✅ هیچ سفارش در انتظاری وجود ندارد."
    else:
        text = (
            f"🧾 <b>سفارش‌های در انتظار ({len(orders)} مورد)</b>\n\n"
            "روی هر سفارش بزنید تا تصویر رسید و دکمه‌های تایید/رد نمایش داده شود:"
        )
    try:
        await callback.message.edit_text(text, reply_markup=admin_orders_list_kb(orders))
    except Exception:
        await callback.message.answer(text, reply_markup=admin_orders_list_kb(orders))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:view_order:"))
async def cb_admin_view_order(callback: CallbackQuery, bot: Bot):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    order_id = int(callback.data.split(":")[2])
    order = await db.get_order(order_id)
    if not order or order["status"] != "pending":
        await callback.answer("این سفارش قبلاً بررسی شده است.", show_alert=True)
        return

    user = await db.get_user(order["user_id"])
    uname = f"@{user['username']}" if (user and user.get("username")) else "-"
    fname = html.escape(user["full_name"] or "") if user else str(order["user_id"])
    caption = (
        f"🧾 <b>بررسی سفارش #{order['order_id']}</b>\n"
        f"👤 کاربر: {fname} ({uname})\n"
        f"🆔 آیدی: <code>{order['user_id']}</code>\n"
        f"📦 مقدار: <b>{order['mb_amount']:.0f} مگابایت</b>\n"
        f"💰 مبلغ: <b>{order['price_toman']:,} تومان</b>"
    )
    await callback.answer()
    try:
        await bot.send_photo(
            callback.from_user.id,
            order["receipt_file_id"],
            caption=caption,
            reply_markup=order_decision_kb(order_id),
        )
    except Exception:
        try:
            await bot.send_document(
                callback.from_user.id,
                order["receipt_file_id"],
                caption=caption,
                reply_markup=order_decision_kb(order_id),
            )
        except Exception:
            await callback.message.answer(caption, reply_markup=order_decision_kb(order_id))


@router.callback_query(F.data == "admin:tickets")
async def cb_admin_tickets(callback: CallbackQuery):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    tickets = await db.list_open_tickets(limit=10)
    if not tickets:
        text = "🎫 <b>تیکت‌های باز پشتیبانی</b>\n\n✅ هیچ تیکت بازی وجود ندارد."
    else:
        text = (
            f"🎫 <b>تیکت‌های باز پشتیبانی ({len(tickets)} مورد)</b>\n\n"
            "روی هر تیکت بزنید تا متن کامل نمایش داده شود و مستقیماً پاسخ دهید:"
        )
    try:
        await callback.message.edit_text(text, reply_markup=admin_tickets_list_kb(tickets))
    except Exception:
        await callback.message.answer(text, reply_markup=admin_tickets_list_kb(tickets))
    await callback.answer()


@router.callback_query(F.data.startswith("admin:reply_ticket:"))
async def cb_admin_reply_ticket_start(callback: CallbackQuery, state: FSMContext):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    ticket_id = int(callback.data.split(":")[2])
    ticket = await db.get_ticket(ticket_id)
    if not ticket or ticket["status"] != "open":
        await callback.answer("این تیکت قبلاً پاسخ داده شده است.", show_alert=True)
        return

    user = await db.get_user(ticket["user_id"])
    uname = f"@{user['username']}" if (user and user.get("username")) else "-"
    fname = html.escape(user["full_name"] or "") if user else str(ticket["user_id"])

    await state.set_state(AdminStates.waiting_ticket_reply)
    await state.update_data(reply_ticket_id=ticket_id)
    text = (
        f"🎫 <b>تیکت #{ticket_id}</b>\n"
        f"👤 کاربر: {fname} ({uname}) | <code>{ticket['user_id']}</code>\n\n"
        f"<blockquote>{html.escape(ticket['message'] or '')}</blockquote>\n\n"
        "✍️ متن پاسخ خود را ارسال کنید تا مستقیماً برای کاربر فرستاده شود:"
    )
    try:
        await callback.message.edit_text(text, reply_markup=cancel_inline_kb("❌ لغو"))
    except Exception:
        await callback.message.answer(text, reply_markup=cancel_inline_kb("❌ لغو"))
    await callback.answer()


@router.message(AdminStates.waiting_ticket_reply, F.text)
async def admin_ticket_reply_receive(message: Message, bot: Bot, state: FSMContext):
    if not await _is_admin(message.from_user.id):
        await state.clear()
        return
    data = await state.get_data()
    ticket_id = data.get("reply_ticket_id")
    ticket = await db.get_ticket(ticket_id) if ticket_id else None
    await state.clear()
    if not ticket:
        await message.answer("تیکت مورد نظر پیدا نشد.")
        return

    reply_text = message.text.strip()
    await db.answer_ticket(ticket_id, reply_text, message.from_user.id)
    try:
        await bot.send_message(
            ticket["user_id"],
            f"🎫 <b>پاسخ پشتیبانی به پیام شما (#{ticket_id}):</b>\n\n"
            f"<blockquote>{html.escape(reply_text)}</blockquote>",
        )
    except Exception:
        pass
    text, kb = await _admin_panel_data()
    await message.answer(f"✅ پاسخ به تیکت #{ticket_id} ارسال شد.")
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "admin:gifts")
async def cb_admin_gifts(callback: CallbackQuery):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    gifts = await db.list_gift_codes()
    if not gifts:
        text = "🎟 <b>مدیریت کدهای هدیه</b>\n\nهنوز کد هدیه فعالی ساخته نشده است."
    else:
        lines = []
        for g in gifts[:10]:
            lines.append(
                f"• <code>{html.escape(g['code'])}</code> — <b>{g['mb_amount']:.0f}MB</b> "
                f"(استفاده‌شده: {g['used_count']}/{g['max_uses']})"
            )
        text = "🎟 <b>کدهای هدیه فعال:</b>\n\n<blockquote>" + "\n".join(lines) + "</blockquote>"
    try:
        await callback.message.edit_text(text, reply_markup=admin_gifts_kb(gifts))
    except Exception:
        await callback.message.answer(text, reply_markup=admin_gifts_kb(gifts))
    await callback.answer()


@router.callback_query(F.data == "admin:new_gift")
async def cb_admin_new_gift(callback: CallbackQuery, state: FSMContext):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    await state.set_state(AdminStates.waiting_gift_code)
    text = (
        "➕ <b>ساخت کد هدیه جدید</b>\n\n"
        "مشخصات کد را در یک خط با فاصله ارسال کنید:\n"
        "<code>کد  حجم(مگابایت)  تعداد_کاربر</code>\n\n"
        "مثال‌ها:\n"
        "• <code>GIFT50 50 20</code> (کد GIFT50، ۵۰ مگابایت برای ۲۰ نفر)\n"
        "• <code>AUTO 30 10</code> (ساخت خودکار کد تصادفی، ۳۰ مگابایت برای ۱۰ نفر)"
    )
    try:
        await callback.message.edit_text(text, reply_markup=cancel_inline_kb("❌ لغو"))
    except Exception:
        await callback.message.answer(text, reply_markup=cancel_inline_kb("❌ لغو"))
    await callback.answer()


def _parse_gift_args(text: str) -> tuple[str, float, int] | None:
    persian_digits = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    parts = text.translate(persian_digits).strip().split()
    if len(parts) != 3:
        return None
    raw_code, mb_str, max_str = parts
    try:
        mb = float(mb_str)
        max_uses = int(max_str)
    except ValueError:
        return None
    if mb <= 0 or max_uses <= 0:
        return None
    if raw_code.upper() == "AUTO":
        alphabet = string.ascii_uppercase + string.digits
        code = "GIFT-" + "".join(secrets.choice(alphabet) for _ in range(6))
    else:
        code = raw_code.upper()[:30]
    return code, mb, max_uses


@router.message(AdminStates.waiting_gift_code, F.text)
async def admin_gift_code_receive(message: Message, state: FSMContext):
    if not await _is_admin(message.from_user.id):
        await state.clear()
        return
    parsed = _parse_gift_args(message.text)
    if not parsed:
        await message.answer(
            "فرمت نامعتبر است! مثال صحیح:\n<code>GIFT50 50 20</code> یا <code>AUTO 30 10</code>",
            reply_markup=cancel_inline_kb("❌ لغو"),
        )
        return
    code, mb, max_uses = parsed
    await db.create_gift_code(code, mb, max_uses, message.from_user.id)
    await state.clear()
    gifts = await db.list_gift_codes()
    await message.answer(
        f"✅ <b>کد هدیه ساخته شد!</b>\n\n"
        f"<blockquote>"
        f"🎟 کد: <code>{html.escape(code)}</code>\n"
        f"📦 حجم: <b>{mb:.0f} مگابایت</b>\n"
        f"👥 ظرفیت: <b>{max_uses} نفر</b>"
        f"</blockquote>",
        reply_markup=admin_gifts_kb(gifts),
    )


@router.message(Command("newgift"))
async def newgift_cmd(message: Message):
    if not await _is_admin(message.from_user.id):
        return
    parts = message.text.split(maxsplit=1)
    parsed = _parse_gift_args(parts[1]) if len(parts) == 2 else None
    if not parsed:
        await message.answer("استفاده: <code>/newgift CODE 50 10</code> یا <code>/newgift AUTO 30 15</code>")
        return
    code, mb, max_uses = parsed
    await db.create_gift_code(code, mb, max_uses, message.from_user.id)
    await message.answer(
        f"✅ کد هدیه <code>{html.escape(code)}</code> ({mb:.0f} مگابایت، {max_uses} نفر) ساخته شد."
    )


@router.callback_query(F.data.startswith("admin:del_gift:"))
async def cb_admin_del_gift(callback: CallbackQuery):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    code = callback.data.split(":", 2)[2]
    await db.delete_gift_code(code)
    await callback.answer(f"کد {code} حذف شد.")
    gifts = await db.list_gift_codes()
    if not gifts:
        text = "🎟 <b>مدیریت کدهای هدیه</b>\n\nهنوز کد هدیه فعالی ساخته نشده است."
    else:
        lines = [
            f"• <code>{html.escape(g['code'])}</code> — <b>{g['mb_amount']:.0f}MB</b> (استفاده‌شده: {g['used_count']}/{g['max_uses']})"
            for g in gifts[:10]
        ]
        text = "🎟 <b>کدهای هدیه فعال:</b>\n\n<blockquote>" + "\n".join(lines) + "</blockquote>"
    try:
        await callback.message.edit_text(text, reply_markup=admin_gifts_kb(gifts))
    except Exception:
        await callback.message.answer(text, reply_markup=admin_gifts_kb(gifts))


@router.callback_query(F.data == "admin:listchannels")
async def cb_admin_listchannels(callback: CallbackQuery):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    channels = await db.list_channels()
    if not channels:
        text = "📢 <b>کانال‌های اجباری</b>\n\nهیچ کانالی ثبت نشده است."
    else:
        lines = "\n".join(
            f"• {html.escape(c['title'] or '')} (<code>{html.escape(str(c['chat_id']))}</code>)"
            for c in channels
        )
        text = f"📢 <b>کانال‌های اجباری:</b>\n\n<blockquote>{lines}</blockquote>"
    _, kb = await _admin_panel_data()
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except Exception:
        await callback.message.answer(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "admin:addchannel")
async def cb_admin_addchannel(callback: CallbackQuery, state: FSMContext):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    await state.set_state(AdminStates.waiting_channel)
    text = (
        "➕ <b>افزودن کانال اجباری</b>\n\n"
        "آیدی یا یوزرنیم کانال را ارسال کنید (مثلاً <code>@mychannel</code>).\n"
        "⚠️ توجه: ربات باید ادمین آن کانال باشد."
    )
    try:
        await callback.message.edit_text(text, reply_markup=cancel_inline_kb("❌ لغو"))
    except Exception:
        await callback.message.answer(text, reply_markup=cancel_inline_kb("❌ لغو"))
    await callback.answer()


@router.callback_query(F.data == "admin:broadcast")
async def cb_admin_broadcast(callback: CallbackQuery, state: FSMContext):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    await state.set_state(AdminStates.waiting_broadcast)
    text = "📣 <b>ارسال پیام همگانی</b>\n\nپیامی که می‌خواهید برای همه کاربران ارسال شود را بفرستید:"
    try:
        await callback.message.edit_text(text, reply_markup=cancel_inline_kb("❌ لغو"))
    except Exception:
        await callback.message.answer(text, reply_markup=cancel_inline_kb("❌ لغو"))
    await callback.answer()


# ------------------------------------------------------------ channels ----

@router.message(Command("addchannel"))
async def add_channel_cmd(message: Message, state: FSMContext):
    if not await _is_admin(message.from_user.id):
        return
    await state.set_state(AdminStates.waiting_channel)
    await message.answer(
        "آیدی یا یوزرنیم کانال را ارسال کنید (مثلاً @mychannel).\n"
        "⚠️ توجه: ربات باید ادمین آن کانال باشد."
    )


@router.message(AdminStates.waiting_channel, F.text)
async def add_channel_receive(message: Message, bot: Bot, state: FSMContext):
    chat_id_input = message.text.strip()
    if not chat_id_input.startswith("@") and not chat_id_input.lstrip("-").isdigit():
        await message.answer("فرمت نامعتبر است. یوزرنیم باید با @ شروع شود یا آیدی عددی باشد.")
        return

    try:
        chat = await bot.get_chat(chat_id_input)
        member = await bot.get_chat_member(chat_id_input, bot.id)
        if member.status not in ("administrator", "creator"):
            await message.answer("⚠️ ربات باید ادمین این کانال باشد. لطفاً ابتدا ربات را ادمین کنید و دوباره تلاش کنید.")
            return
        title = chat.title or chat_id_input
    except Exception as e:
        await message.answer(f"❌ خطا در دریافت اطلاعات کانال: {e}")
        return

    await db.add_channel(chat_id_input, title, message.from_user.id)
    await state.clear()
    await message.answer(f"✅ کانال «{title}» به لیست کانال‌های اجباری اضافه شد.")


@router.message(Command("listchannels"))
async def list_channels_cmd(message: Message):
    if not await _is_admin(message.from_user.id):
        return
    channels = await db.list_channels()
    if not channels:
        await message.answer("هیچ کانالی ثبت نشده است.")
        return
    text = "📢 کانال‌های اجباری:\n\n" + "\n".join(f"- {c['title']} ({c['chat_id']})" for c in channels)
    await message.answer(text)


@router.message(Command("removechannel"))
async def remove_channel_cmd(message: Message):
    if not await _is_admin(message.from_user.id):
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("استفاده: /removechannel @channel_username")
        return
    await db.remove_channel(parts[1].strip())
    await message.answer("✅ کانال حذف شد.")


# --------------------------------------------------------------- users ----

@router.message(Command("addcredit"))
async def add_credit_cmd(message: Message):
    if not await _is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) != 3 or not parts[1].isdigit():
        await message.answer("استفاده: <code>/addcredit user_id mb</code>")
        return
    user_id, mb = int(parts[1]), float(parts[2])
    await db.add_bonus_mb(user_id, mb)
    await message.answer(f"✅ {mb} مگابایت به حساب کاربر {user_id} اضافه شد.")


@router.message(Command("addcreditall"))
async def add_credit_all_cmd(message: Message, bot: Bot):
    if not await _is_admin(message.from_user.id):
        return
    persian_digits = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    parts = message.text.translate(persian_digits).split()
    if len(parts) != 2:
        await message.answer("استفاده: <code>/addcreditall 5</code> (مقدار به مگابایت)")
        return
    try:
        mb = float(parts[1])
    except ValueError:
        await message.answer("لطفاً یک عدد معتبر وارد کنید. مثال: <code>/addcreditall 5</code>")
        return
    if mb <= 0:
        await message.answer("مقدار حجم باید بزرگ‌تر از صفر باشد.")
        return

    user_ids = await db.add_bonus_mb_all(mb)
    notified = 0
    for uid in user_ids:
        try:
            await bot.send_message(
                uid,
                f"🎁 <b>هدیه از طرف مدیریت!</b>\n\n"
                f"<b>{mb:g} مگابایت</b> حجم هدیه به حساب شما اضافه شد.",
            )
            notified += 1
        except Exception:
            continue

    await message.answer(
        f"✅ <b>{mb:g} مگابایت</b> به حساب همه کاربران فعال (<b>{len(user_ids)} نفر</b>) اضافه شد.\n"
        f"📩 اطلاع‌رسانی موفق به <b>{notified} نفر</b>."
    )


@router.message(Command("ban"))
async def ban_cmd(message: Message):
    if not await _is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("استفاده: /ban <user_id>")
        return
    await db.set_ban(int(parts[1]), True)
    await message.answer("✅ کاربر مسدود شد.")


@router.message(Command("unban"))
async def unban_cmd(message: Message):
    if not await _is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("استفاده: /unban <user_id>")
        return
    await db.set_ban(int(parts[1]), False)
    await message.answer("✅ کاربر رفع مسدودی شد.")


@router.message(Command("addadmin"))
async def add_admin_cmd(message: Message):
    if not await _is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("استفاده: /addadmin <user_id>")
        return
    target = int(parts[1])
    await db.ensure_user(target, None, None)
    await db.set_admin(target, True)
    await message.answer("✅ ادمین جدید اضافه شد.")


# -------------------------------------------------------------- orders ----

@router.callback_query(F.data.startswith("order_approve:"))
async def order_approve(callback: CallbackQuery, bot: Bot):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    order_id = int(callback.data.split(":")[1])
    order = await db.get_order(order_id)
    if not order or order["status"] != "pending":
        await callback.answer("این سفارش قبلاً بررسی شده است.", show_alert=True)
        return

    await db.add_bonus_mb(order["user_id"], order["mb_amount"])
    await db.decide_order(order_id, True, callback.from_user.id)

    await callback.message.edit_caption(caption=(callback.message.caption or "") + "\n\n✅ تایید شد.")
    await callback.answer("تایید شد.")
    try:
        await bot.send_message(
            order["user_id"],
            f"✅ سفارش خرید حجم شما تایید شد.\n"
            f"{order['mb_amount']} مگابایت به حساب شما اضافه شد.",
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("order_reject:"))
async def order_reject(callback: CallbackQuery, bot: Bot):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("⛔️ دسترسی ندارید.", show_alert=True)
        return
    order_id = int(callback.data.split(":")[1])
    order = await db.get_order(order_id)
    if not order or order["status"] != "pending":
        await callback.answer("این سفارش قبلاً بررسی شده است.", show_alert=True)
        return

    await db.decide_order(order_id, False, callback.from_user.id)
    await callback.message.edit_caption(caption=(callback.message.caption or "") + "\n\n❌ رد شد.")
    await callback.answer("رد شد.")
    try:
        await bot.send_message(
            order["user_id"],
            "❌ سفارش خرید حجم شما تایید نشد. در صورت اشتباه با ادمین تماس بگیرید.",
        )
    except Exception:
        pass


# -------------------------------------------------------------- tickets ----

@router.message(Command("reply"))
async def reply_ticket_cmd(message: Message, bot: Bot):
    if not await _is_admin(message.from_user.id):
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 3 or not parts[1].isdigit():
        await message.answer("استفاده: /reply <ticket_id> <متن پاسخ>")
        return

    ticket_id, reply_text = int(parts[1]), parts[2]
    ticket = await db.get_ticket(ticket_id)
    if not ticket:
        await message.answer("تیکتی با این شماره پیدا نشد.")
        return

    await db.answer_ticket(ticket_id, reply_text, message.from_user.id)
    await message.answer(f"✅ پاسخ به تیکت #{ticket_id} ارسال شد.")
    try:
        await bot.send_message(
            ticket["user_id"],
            f"🎫 پاسخ پشتیبانی به پیام شما:\n\n{reply_text}",
        )
    except Exception:
        pass


# ------------------------------------------------------------ broadcast ----

@router.message(Command("broadcast"))
async def broadcast_start(message: Message, state: FSMContext):
    if not await _is_admin(message.from_user.id):
        return
    await state.set_state(AdminStates.waiting_broadcast)
    await message.answer("پیامی که می‌خواهید برای همه کاربران ارسال شود را بفرستید.")


@router.message(AdminStates.waiting_broadcast)
async def broadcast_send(message: Message, bot: Bot, state: FSMContext):
    await state.clear()
    user_ids = await db.list_active_user_ids()

    sent, failed = 0, 0
    status_msg = await message.answer("در حال ارسال...")
    for uid in user_ids:
        try:
            await message.copy_to(uid)
            sent += 1
        except Exception:
            failed += 1
    await status_msg.edit_text(f"✅ ارسال شد به {sent} کاربر. ({failed} ناموفق)")
