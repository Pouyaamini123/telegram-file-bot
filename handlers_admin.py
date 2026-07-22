from aiogram import Router, Bot, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery

import database as db
from states import AdminStates

router = Router(name="admin")


async def _is_admin(user_id: int) -> bool:
    return await db.is_admin(user_id)


@router.message(Command("admin"))
async def admin_panel(message: Message):
    if not await _is_admin(message.from_user.id):
        return
    stats = await db.get_stats()
    await message.answer(
        "🛠 پنل ادمین\n\n"
        f"👥 تعداد کاربران: {stats['users_count']}\n"
        f"📢 تعداد کانال‌های اجباری: {stats['channels_count']}\n"
        f"🧾 سفارش‌های در انتظار: {stats['pending_orders']}\n"
        f"🎫 تیکت‌های باز: {stats['open_tickets']}\n\n"
        "دستورات:\n"
        "/addchannel - افزودن کانال اجباری\n"
        "/listchannels - لیست کانال‌ها\n"
        "/removechannel <chat_id> - حذف کانال\n"
        "/addcredit <user_id> <mb> - افزودن حجم دستی\n"
        "/ban <user_id> - مسدود کردن کاربر\n"
        "/unban <user_id> - رفع مسدودی\n"
        "/addadmin <user_id> - افزودن ادمین\n"
        "/reply <ticket_id> <متن> - پاسخ به تیکت پشتیبانی\n"
        "/broadcast - ارسال پیام همگانی"
    )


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
        await message.answer("استفاده: /addcredit <user_id> <mb>")
        return
    user_id, mb = int(parts[1]), float(parts[2])
    await db.add_bonus_mb(user_id, mb)
    await message.answer(f"✅ {mb} مگابایت به حساب کاربر {user_id} اضافه شد.")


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
    async with __import__("aiosqlite").connect(db.DB_PATH) as conn:
        cur = await conn.execute("SELECT user_id FROM users WHERE is_banned=0")
        rows = await cur.fetchall()

    sent, failed = 0, 0
    status_msg = await message.answer("در حال ارسال...")
    for (uid,) in rows:
        try:
            await message.copy_to(uid)
            sent += 1
        except Exception:
            failed += 1
    await status_msg.edit_text(f"✅ ارسال شد به {sent} کاربر. ({failed} ناموفق)")
