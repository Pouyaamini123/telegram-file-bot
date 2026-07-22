from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest

import database as db

NOT_MEMBER_STATUSES = {"left", "kicked"}


async def get_not_joined_channels(bot: Bot, user_id: int) -> list[dict]:
    """کانال‌هایی که کاربر عضو آن‌ها نیست را برمی‌گرداند."""
    channels = await db.list_channels()
    not_joined = []
    for ch in channels:
        try:
            member = await bot.get_chat_member(chat_id=ch["chat_id"], user_id=user_id)
            if member.status in NOT_MEMBER_STATUSES:
                not_joined.append(ch)
        except TelegramBadRequest:
            # اگر ربات ادمین کانال نباشد یا کانال نامعتبر باشد، از بررسی آن صرف‌نظر می‌شود
            continue
    return not_joined
