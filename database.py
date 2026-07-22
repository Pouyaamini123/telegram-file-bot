import datetime
import aiosqlite

from config import DB_PATH, ADMIN_IDS

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    full_name TEXT,
    joined_at TEXT,
    is_admin INTEGER DEFAULT 0,
    is_banned INTEGER DEFAULT 0,
    bonus_mb REAL DEFAULT 0,      -- حجم خریداری‌شده باقی‌مانده (مگابایت)
    used_today_mb REAL DEFAULT 0, -- مصرف امروز از سهمیه رایگان + حجم خریداری شده
    usage_date TEXT,              -- تاریخ آخرین ریست مصرف روزانه (YYYY-MM-DD)
    referred_by INTEGER,          -- آیدی کاربری که این کاربر را دعوت کرده
    referral_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    message TEXT,
    status TEXT DEFAULT 'open',   -- open / answered
    admin_reply TEXT,
    created_at TEXT,
    answered_at TEXT,
    answered_by INTEGER
);

CREATE TABLE IF NOT EXISTS channels (
    chat_id TEXT PRIMARY KEY,     -- می‌تواند @username یا آیدی عددی باشد
    title TEXT,
    added_by INTEGER,
    added_at TEXT
);

CREATE TABLE IF NOT EXISTS orders (
    order_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    mb_amount REAL,
    price_toman INTEGER,
    receipt_file_id TEXT,
    status TEXT DEFAULT 'pending', -- pending / approved / rejected
    created_at TEXT,
    decided_at TEXT,
    decided_by INTEGER
);
"""


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(_SCHEMA)
        await db.commit()


def _today() -> str:
    return datetime.date.today().isoformat()


async def ensure_user(user_id: int, username: str | None, full_name: str | None,
                       referred_by: int | None = None) -> bool:
    """کاربر را ثبت می‌کند. اگر کاربر تازه ساخته شود True برمی‌گرداند (برای تشخیص کاربر جدید)."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT user_id FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        is_new = row is None
        if is_new:
            is_admin = 1 if user_id in ADMIN_IDS else 0
            valid_referrer = referred_by if (referred_by and referred_by != user_id) else None
            await db.execute(
                "INSERT INTO users (user_id, username, full_name, joined_at, is_admin, usage_date, referred_by) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, username, full_name, datetime.datetime.now().isoformat(), is_admin, _today(), valid_referrer),
            )
            if valid_referrer:
                await db.execute(
                    "UPDATE users SET referral_count = referral_count + 1 WHERE user_id=?",
                    (valid_referrer,),
                )
        else:
            await db.execute(
                "UPDATE users SET username=?, full_name=? WHERE user_id=?",
                (username, full_name, user_id),
            )
        await db.commit()
        return is_new


async def get_user(user_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def _reset_if_new_day(db, user_id: int, user_row: dict):
    if user_row["usage_date"] != _today():
        await db.execute(
            "UPDATE users SET used_today_mb=0, usage_date=? WHERE user_id=?",
            (_today(), user_id),
        )
        user_row["used_today_mb"] = 0
        user_row["usage_date"] = _today()


async def get_remaining_mb(user_id: int, daily_free_mb: float) -> float:
    """مقدار مگابایت باقی‌مانده قابل استفاده امروز (رایگان + خریداری‌شده)."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        if row is None:
            return daily_free_mb
        row = dict(row)
        await _reset_if_new_day(db, user_id, row)
        await db.commit()
        total_quota = daily_free_mb + row["bonus_mb"]
        remaining = total_quota - row["used_today_mb"]
        return max(0.0, remaining)


async def consume_mb(user_id: int, mb: float, daily_free_mb: float):
    """مصرف مگابایت را ثبت می‌کند؛ اول از سهمیه رایگان بعد از حجم خریداری‌شده کم می‌کند."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
        row = dict(await cur.fetchone())
        await _reset_if_new_day(db, user_id, row)

        new_used = row["used_today_mb"] + mb
        # اگر مصرف از سهمیه رایگان عبور کرد، از bonus_mb کم می‌شود (به صورت حسابداری ساده)
        bonus_mb = row["bonus_mb"]
        if new_used > daily_free_mb:
            over = new_used - daily_free_mb
            prev_over = max(0.0, row["used_today_mb"] - daily_free_mb)
            extra_from_bonus = over - prev_over
            bonus_mb = max(0.0, bonus_mb - extra_from_bonus)

        await db.execute(
            "UPDATE users SET used_today_mb=?, bonus_mb=?, usage_date=? WHERE user_id=?",
            (new_used, bonus_mb, _today(), user_id),
        )
        await db.commit()


async def add_bonus_mb(user_id: int, mb: float):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET bonus_mb = bonus_mb + ? WHERE user_id=?", (mb, user_id)
        )
        await db.commit()


async def set_admin(user_id: int, is_admin: bool = True):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE users SET is_admin=? WHERE user_id=?", (1 if is_admin else 0, user_id))
        await db.commit()


async def is_admin(user_id: int) -> bool:
    if user_id in ADMIN_IDS:
        return True
    user = await get_user(user_id)
    return bool(user and user["is_admin"])


async def set_ban(user_id: int, banned: bool):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE users SET is_banned=? WHERE user_id=?", (1 if banned else 0, user_id))
        await db.commit()


# ---------- کانال‌های اجباری ----------

async def add_channel(chat_id: str, title: str, added_by: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO channels (chat_id, title, added_by, added_at) VALUES (?, ?, ?, ?)",
            (chat_id, title, added_by, datetime.datetime.now().isoformat()),
        )
        await db.commit()


async def remove_channel(chat_id: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM channels WHERE chat_id=?", (chat_id,))
        await db.commit()


async def list_channels() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM channels")
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


# ---------- سفارش‌های خرید حجم ----------

async def create_order(user_id: int, mb_amount: float, price_toman: int, receipt_file_id: str) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT INTO orders (user_id, mb_amount, price_toman, receipt_file_id, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, mb_amount, price_toman, receipt_file_id, datetime.datetime.now().isoformat()),
        )
        await db.commit()
        return cur.lastrowid


async def get_order(order_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM orders WHERE order_id=?", (order_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def decide_order(order_id: int, approve: bool, decided_by: int):
    async with aiosqlite.connect(DB_PATH) as db:
        status = "approved" if approve else "rejected"
        await db.execute(
            "UPDATE orders SET status=?, decided_at=?, decided_by=? WHERE order_id=?",
            (status, datetime.datetime.now().isoformat(), decided_by, order_id),
        )
        await db.commit()


# ---------- تیکت پشتیبانی ----------

async def create_ticket(user_id: int, message: str) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT INTO tickets (user_id, message, created_at) VALUES (?, ?, ?)",
            (user_id, message, datetime.datetime.now().isoformat()),
        )
        await db.commit()
        return cur.lastrowid


async def get_ticket(ticket_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM tickets WHERE ticket_id=?", (ticket_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def answer_ticket(ticket_id: int, reply: str, admin_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE tickets SET status='answered', admin_reply=?, answered_at=?, answered_by=? WHERE ticket_id=?",
            (reply, datetime.datetime.now().isoformat(), admin_id, ticket_id),
        )
        await db.commit()


async def get_stats() -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT COUNT(*) FROM users")
        users_count = (await cur.fetchone())[0]
        cur = await db.execute("SELECT COUNT(*) FROM orders WHERE status='pending'")
        pending_orders = (await cur.fetchone())[0]
        cur = await db.execute("SELECT COUNT(*) FROM channels")
        channels_count = (await cur.fetchone())[0]
        cur = await db.execute("SELECT COUNT(*) FROM tickets WHERE status='open'")
        open_tickets = (await cur.fetchone())[0]
        return {
            "users_count": users_count,
            "pending_orders": pending_orders,
            "channels_count": channels_count,
            "open_tickets": open_tickets,
        }
