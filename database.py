import datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import aiosqlite

from config import DB_PATH, DATABASE_URL, ADMIN_IDS

_SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    full_name TEXT,
    joined_at TEXT,
    is_admin INTEGER DEFAULT 0,
    is_banned INTEGER DEFAULT 0,
    bonus_mb REAL DEFAULT 0,
    used_today_mb REAL DEFAULT 0,
    usage_date TEXT,
    referred_by INTEGER,
    referral_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    message TEXT,
    status TEXT DEFAULT 'open',
    admin_reply TEXT,
    created_at TEXT,
    answered_at TEXT,
    answered_by INTEGER
);

CREATE TABLE IF NOT EXISTS channels (
    chat_id TEXT PRIMARY KEY,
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
    status TEXT DEFAULT 'pending',
    created_at TEXT,
    decided_at TEXT,
    decided_by INTEGER
);

CREATE TABLE IF NOT EXISTS gift_codes (
    code TEXT PRIMARY KEY,
    mb_amount REAL NOT NULL,
    max_uses INTEGER NOT NULL DEFAULT 1,
    used_count INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS gift_redemptions (
    code TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    redeemed_at TEXT,
    PRIMARY KEY (code, user_id)
);
"""

_PG_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS users (
        user_id BIGINT PRIMARY KEY,
        username TEXT,
        full_name TEXT,
        joined_at TEXT,
        is_admin INTEGER DEFAULT 0,
        is_banned INTEGER DEFAULT 0,
        bonus_mb DOUBLE PRECISION DEFAULT 0,
        used_today_mb DOUBLE PRECISION DEFAULT 0,
        usage_date TEXT,
        referred_by BIGINT,
        referral_count INTEGER DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tickets (
        ticket_id SERIAL PRIMARY KEY,
        user_id BIGINT,
        message TEXT,
        status TEXT DEFAULT 'open',
        admin_reply TEXT,
        created_at TEXT,
        answered_at TEXT,
        answered_by BIGINT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS channels (
        chat_id TEXT PRIMARY KEY,
        title TEXT,
        added_by BIGINT,
        added_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orders (
        order_id SERIAL PRIMARY KEY,
        user_id BIGINT,
        mb_amount DOUBLE PRECISION,
        price_toman BIGINT,
        receipt_file_id TEXT,
        status TEXT DEFAULT 'pending',
        created_at TEXT,
        decided_at TEXT,
        decided_by BIGINT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS gift_codes (
        code TEXT PRIMARY KEY,
        mb_amount DOUBLE PRECISION NOT NULL,
        max_uses INTEGER NOT NULL DEFAULT 1,
        used_count INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_by BIGINT,
        created_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS gift_redemptions (
        code TEXT NOT NULL,
        user_id BIGINT NOT NULL,
        redeemed_at TEXT,
        PRIMARY KEY (code, user_id)
    )
    """,
]

_pool = None


def _use_pg() -> bool:
    return DATABASE_URL.startswith(("postgres://", "postgresql://"))


def _prepare_pg_dsn(url: str) -> tuple[str, str | None]:
    """DSN را برای asyncpg نرمال‌سازی می‌کند (سازگار با Neon، Supabase و Render)."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    parts = urlsplit(url)
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    ssl_mode = params.pop("sslmode", None)
    params.pop("channel_binding", None)
    clean_url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))

    need_ssl = (
        (ssl_mode and ssl_mode.lower() in ("require", "verify-ca", "verify-full"))
        or (parts.hostname and (
            parts.hostname.endswith(".neon.tech")
            or parts.hostname.endswith(".supabase.co")
            or parts.hostname.endswith(".render.com")
        ))
    )
    return clean_url, ("require" if need_ssl else None)


async def _get_pool():
    global _pool
    if _pool is None:
        import asyncpg

        dsn, ssl_opt = _prepare_pg_dsn(DATABASE_URL)
        kwargs = {
            "min_size": 0,
            "max_size": 5,
            "command_timeout": 30,
            "max_inactive_connection_lifetime": 240,
        }
        if ssl_opt:
            kwargs["ssl"] = ssl_opt
        _pool = await asyncpg.create_pool(dsn, **kwargs)
    return _pool


async def close_db():
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


async def init_db():
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            for stmt in _PG_STATEMENTS:
                await conn.execute(stmt)
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(_SQLITE_SCHEMA)
        await db.commit()


def _today() -> str:
    return datetime.date.today().isoformat()


async def ensure_user(
    user_id: int,
    username: str | None,
    full_name: str | None,
    referred_by: int | None = None,
) -> bool:
    """کاربر را ثبت می‌کند. اگر کاربر تازه ساخته شود True برمی‌گرداند (برای تشخیص کاربر جدید)."""
    now_iso = datetime.datetime.now().isoformat()
    today_iso = _today()
    is_admin_val = 1 if user_id in ADMIN_IDS else 0
    valid_referrer = referred_by if (referred_by and referred_by != user_id) else None

    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("SELECT user_id FROM users WHERE user_id=$1", user_id)
                is_new = row is None
                if is_new:
                    await conn.execute(
                        "INSERT INTO users (user_id, username, full_name, joined_at, is_admin, usage_date, referred_by) "
                        "VALUES ($1, $2, $3, $4, $5, $6, $7)",
                        user_id, username, full_name, now_iso, is_admin_val, today_iso, valid_referrer,
                    )
                    if valid_referrer:
                        await conn.execute(
                            "UPDATE users SET referral_count = referral_count + 1 WHERE user_id=$1",
                            valid_referrer,
                        )
                else:
                    await conn.execute(
                        "UPDATE users SET username=$1, full_name=$2 WHERE user_id=$3",
                        username, full_name, user_id,
                    )
                return is_new

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT user_id FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        is_new = row is None
        if is_new:
            await db.execute(
                "INSERT INTO users (user_id, username, full_name, joined_at, is_admin, usage_date, referred_by) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, username, full_name, now_iso, is_admin_val, today_iso, valid_referrer),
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
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM users WHERE user_id=$1", user_id)
            return dict(row) if row else None

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def get_remaining_mb(user_id: int, initial_free_mb: float) -> float:
    """مقدار مگابایت باقی‌مانده قابل استفاده (حجم رایگان یک‌بارمصرف + حجم خریداری/هدیه، بدون ریست روزانه)."""
    row = await get_user(user_id)
    if row is None:
        return float(initial_free_mb)
    free_left = max(0.0, float(initial_free_mb) - float(row["used_today_mb"] or 0.0))
    bonus_mb = max(0.0, float(row["bonus_mb"] or 0.0))
    return free_left + bonus_mb


async def consume_mb(user_id: int, mb: float, initial_free_mb: float):
    """مصرف مگابایت را ثبت می‌کند (بدون ریست روزانه)؛ اول از سهمیه رایگان اولیه بعد از حجم خریداری/هدیه کم می‌کند."""
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("SELECT used_today_mb, bonus_mb FROM users WHERE user_id=$1 FOR UPDATE", user_id)
                if row is None:
                    return
                used_total = float(row["used_today_mb"] or 0.0)
                bonus_mb = max(0.0, float(row["bonus_mb"] or 0.0))
                free_left = max(0.0, float(initial_free_mb) - used_total)
                take_from_free = min(mb, free_left)
                take_from_bonus = max(0.0, mb - take_from_free)
                await conn.execute(
                    "UPDATE users SET used_today_mb=$1, bonus_mb=$2 WHERE user_id=$3",
                    used_total + mb, max(0.0, bonus_mb - take_from_bonus), user_id,
                )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        if row is None:
            return
        row = dict(row)
        used_total = float(row["used_today_mb"] or 0.0)
        bonus_mb = max(0.0, float(row["bonus_mb"] or 0.0))

        free_left = max(0.0, float(initial_free_mb) - used_total)
        take_from_free = min(mb, free_left)
        take_from_bonus = max(0.0, mb - take_from_free)

        new_used_total = used_total + mb
        new_bonus = max(0.0, bonus_mb - take_from_bonus)

        await db.execute(
            "UPDATE users SET used_today_mb=?, bonus_mb=? WHERE user_id=?",
            (new_used_total, new_bonus, user_id),
        )
        await db.commit()


async def add_bonus_mb(user_id: int, mb: float):
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE users SET bonus_mb = bonus_mb + $1 WHERE user_id=$2",
                float(mb), user_id,
            )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET bonus_mb = bonus_mb + ? WHERE user_id=?", (mb, user_id)
        )
        await db.commit()


async def list_active_user_ids() -> list[int]:
    """لیست آیدی تمام کاربران غیرمسدود را برمی‌گرداند."""
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT user_id FROM users WHERE is_banned=0")
            return [int(r["user_id"]) for r in rows]

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT user_id FROM users WHERE is_banned=0")
        return [row[0] for row in await cur.fetchall()]


async def add_bonus_mb_all(mb: float) -> list[int]:
    """به همه کاربران (غیرمسدود) حجم اضافه می‌دهد و لیست آیدی آن‌ها را برمی‌گرداند."""
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                rows = await conn.fetch("SELECT user_id FROM users WHERE is_banned=0")
                user_ids = [int(r["user_id"]) for r in rows]
                await conn.execute(
                    "UPDATE users SET bonus_mb = bonus_mb + $1 WHERE is_banned=0",
                    float(mb),
                )
                return user_ids

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT user_id FROM users WHERE is_banned=0")
        user_ids = [row[0] for row in await cur.fetchall()]
        await db.execute(
            "UPDATE users SET bonus_mb = bonus_mb + ? WHERE is_banned=0", (mb,)
        )
        await db.commit()
        return user_ids


async def set_admin(user_id: int, is_admin: bool = True):
    val = 1 if is_admin else 0
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await conn.execute("UPDATE users SET is_admin=$1 WHERE user_id=$2", val, user_id)
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE users SET is_admin=? WHERE user_id=?", (val, user_id))
        await db.commit()


async def is_admin(user_id: int) -> bool:
    if user_id in ADMIN_IDS:
        return True
    user = await get_user(user_id)
    return bool(user and user["is_admin"])


async def set_ban(user_id: int, banned: bool):
    val = 1 if banned else 0
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await conn.execute("UPDATE users SET is_banned=$1 WHERE user_id=$2", val, user_id)
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE users SET is_banned=? WHERE user_id=?", (val, user_id))
        await db.commit()


# ---------- کانال‌های اجباری ----------

async def add_channel(chat_id: str, title: str, added_by: int):
    now_iso = datetime.datetime.now().isoformat()
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO channels (chat_id, title, added_by, added_at)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (chat_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    added_by = EXCLUDED.added_by,
                    added_at = EXCLUDED.added_at
                """,
                chat_id, title, added_by, now_iso,
            )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO channels (chat_id, title, added_by, added_at) VALUES (?, ?, ?, ?)",
            (chat_id, title, added_by, now_iso),
        )
        await db.commit()


async def remove_channel(chat_id: str):
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM channels WHERE chat_id=$1", chat_id)
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM channels WHERE chat_id=?", (chat_id,))
        await db.commit()


async def list_channels() -> list[dict]:
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM channels")
            return [dict(r) for r in rows]

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM channels")
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


# ---------- سفارش‌های خرید حجم ----------

async def create_order(user_id: int, mb_amount: float, price_toman: int, receipt_file_id: str) -> int:
    now_iso = datetime.datetime.now().isoformat()
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            order_id = await conn.fetchval(
                "INSERT INTO orders (user_id, mb_amount, price_toman, receipt_file_id, created_at) "
                "VALUES ($1, $2, $3, $4, $5) RETURNING order_id",
                user_id, float(mb_amount), int(price_toman), receipt_file_id, now_iso,
            )
            return int(order_id)

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT INTO orders (user_id, mb_amount, price_toman, receipt_file_id, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, mb_amount, price_toman, receipt_file_id, now_iso),
        )
        await db.commit()
        return cur.lastrowid


async def get_order(order_id: int) -> dict | None:
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM orders WHERE order_id=$1", order_id)
            return dict(row) if row else None

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM orders WHERE order_id=?", (order_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def list_pending_orders(limit: int = 10) -> list[dict]:
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT o.*, u.username, u.full_name
                FROM orders o
                LEFT JOIN users u ON u.user_id = o.user_id
                WHERE o.status='pending'
                ORDER BY o.order_id ASC
                LIMIT $1
                """,
                limit,
            )
            return [dict(r) for r in rows]

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT o.*, u.username, u.full_name
            FROM orders o
            LEFT JOIN users u ON u.user_id = o.user_id
            WHERE o.status='pending'
            ORDER BY o.order_id ASC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def decide_order(order_id: int, approve: bool, decided_by: int):
    status = "approved" if approve else "rejected"
    now_iso = datetime.datetime.now().isoformat()
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE orders SET status=$1, decided_at=$2, decided_by=$3 WHERE order_id=$4",
                status, now_iso, decided_by, order_id,
            )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE orders SET status=?, decided_at=?, decided_by=? WHERE order_id=?",
            (status, now_iso, decided_by, order_id),
        )
        await db.commit()


# ---------- تیکت پشتیبانی ----------

async def create_ticket(user_id: int, message: str) -> int:
    now_iso = datetime.datetime.now().isoformat()
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            ticket_id = await conn.fetchval(
                "INSERT INTO tickets (user_id, message, created_at) VALUES ($1, $2, $3) RETURNING ticket_id",
                user_id, message, now_iso,
            )
            return int(ticket_id)

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT INTO tickets (user_id, message, created_at) VALUES (?, ?, ?)",
            (user_id, message, now_iso),
        )
        await db.commit()
        return cur.lastrowid


async def get_ticket(ticket_id: int) -> dict | None:
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM tickets WHERE ticket_id=$1", ticket_id)
            return dict(row) if row else None

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM tickets WHERE ticket_id=?", (ticket_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def list_open_tickets(limit: int = 10) -> list[dict]:
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT t.*, u.username, u.full_name
                FROM tickets t
                LEFT JOIN users u ON u.user_id = t.user_id
                WHERE t.status='open'
                ORDER BY t.ticket_id ASC
                LIMIT $1
                """,
                limit,
            )
            return [dict(r) for r in rows]

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT t.*, u.username, u.full_name
            FROM tickets t
            LEFT JOIN users u ON u.user_id = t.user_id
            WHERE t.status='open'
            ORDER BY t.ticket_id ASC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def answer_ticket(ticket_id: int, reply: str, admin_id: int):
    now_iso = datetime.datetime.now().isoformat()
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE tickets SET status='answered', admin_reply=$1, answered_at=$2, answered_by=$3 WHERE ticket_id=$4",
                reply, now_iso, admin_id, ticket_id,
            )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE tickets SET status='answered', admin_reply=?, answered_at=?, answered_by=? WHERE ticket_id=?",
            (reply, now_iso, admin_id, ticket_id),
        )
        await db.commit()


# ---------- کدهای هدیه ----------

async def create_gift_code(code: str, mb_amount: float, max_uses: int, created_by: int):
    code = code.strip().upper()
    now_iso = datetime.datetime.now().isoformat()
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO gift_codes (code, mb_amount, max_uses, used_count, is_active, created_by, created_at)
                VALUES ($1, $2, $3, 0, 1, $4, $5)
                ON CONFLICT (code) DO UPDATE SET
                    mb_amount = EXCLUDED.mb_amount,
                    max_uses = EXCLUDED.max_uses,
                    used_count = 0,
                    is_active = 1,
                    created_by = EXCLUDED.created_by,
                    created_at = EXCLUDED.created_at
                """,
                code, float(mb_amount), int(max_uses), created_by, now_iso,
            )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO gift_codes (code, mb_amount, max_uses, used_count, is_active, created_by, created_at) "
            "VALUES (?, ?, ?, 0, 1, ?, ?)",
            (code, mb_amount, max_uses, created_by, now_iso),
        )
        await db.commit()


async def list_gift_codes() -> list[dict]:
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM gift_codes WHERE is_active=1 ORDER BY created_at DESC"
            )
            return [dict(r) for r in rows]

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM gift_codes WHERE is_active=1 ORDER BY created_at DESC"
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def delete_gift_code(code: str):
    code = code.strip().upper()
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await conn.execute("UPDATE gift_codes SET is_active=0 WHERE code=$1", code)
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE gift_codes SET is_active=0 WHERE code=?", (code,))
        await db.commit()


async def redeem_gift_code(code: str, user_id: int) -> tuple[bool, float, str]:
    """کد هدیه را برای کاربر اعمال می‌کند. خروجی: (موفقیت، حجم اضافه‌شده، پیام)."""
    code = code.strip().upper()
    if not code:
        return False, 0.0, "کد هدیه نامعتبر است."

    now_iso = datetime.datetime.now().isoformat()

    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                gift = await conn.fetchrow(
                    "SELECT * FROM gift_codes WHERE code=$1 AND is_active=1 FOR UPDATE",
                    code,
                )
                if not gift:
                    return False, 0.0, "❌ این کد هدیه وجود ندارد یا غیرفعال شده است."
                if gift["used_count"] >= gift["max_uses"]:
                    return False, 0.0, "⛔️ ظرفیت استفاده از این کد هدیه به پایان رسیده است."
                already = await conn.fetchval(
                    "SELECT 1 FROM gift_redemptions WHERE code=$1 AND user_id=$2",
                    code, user_id,
                )
                if already:
                    return False, 0.0, "⚠️ شما قبلاً از این کد هدیه استفاده کرده‌اید."
                mb_amount = float(gift["mb_amount"])
                await conn.execute(
                    "INSERT INTO gift_redemptions (code, user_id, redeemed_at) VALUES ($1, $2, $3)",
                    code, user_id, now_iso,
                )
                await conn.execute(
                    "UPDATE gift_codes SET used_count = used_count + 1 WHERE code=$1",
                    code,
                )
                await conn.execute(
                    "UPDATE users SET bonus_mb = bonus_mb + $1 WHERE user_id=$2",
                    mb_amount, user_id,
                )
                return True, mb_amount, ""

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM gift_codes WHERE code=? AND is_active=1", (code,))
        gift = await cur.fetchone()
        if not gift:
            return False, 0.0, "❌ این کد هدیه وجود ندارد یا غیرفعال شده است."

        if gift["used_count"] >= gift["max_uses"]:
            return False, 0.0, "⛔️ ظرفیت استفاده از این کد هدیه به پایان رسیده است."

        cur2 = await db.execute(
            "SELECT 1 FROM gift_redemptions WHERE code=? AND user_id=?", (code, user_id)
        )
        if await cur2.fetchone():
            return False, 0.0, "⚠️ شما قبلاً از این کد هدیه استفاده کرده‌اید."

        mb_amount = float(gift["mb_amount"])
        await db.execute(
            "INSERT INTO gift_redemptions (code, user_id, redeemed_at) VALUES (?, ?, ?)",
            (code, user_id, now_iso),
        )
        await db.execute(
            "UPDATE gift_codes SET used_count = used_count + 1 WHERE code=?",
            (code,),
        )
        await db.execute(
            "UPDATE users SET bonus_mb = bonus_mb + ? WHERE user_id=?",
            (mb_amount, user_id),
        )
        await db.commit()
        return True, mb_amount, ""


async def get_stats() -> dict:
    if _use_pg():
        pool = await _get_pool()
        async with pool.acquire() as conn:
            users_count = await conn.fetchval("SELECT COUNT(*) FROM users")
            pending_orders = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE status='pending'")
            channels_count = await conn.fetchval("SELECT COUNT(*) FROM channels")
            open_tickets = await conn.fetchval("SELECT COUNT(*) FROM tickets WHERE status='open'")
            active_gifts = await conn.fetchval(
                "SELECT COUNT(*) FROM gift_codes WHERE is_active=1 AND used_count < max_uses"
            )
            return {
                "users_count": int(users_count),
                "pending_orders": int(pending_orders),
                "channels_count": int(channels_count),
                "open_tickets": int(open_tickets),
                "active_gifts": int(active_gifts),
            }

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT COUNT(*) FROM users")
        users_count = (await cur.fetchone())[0]
        cur = await db.execute("SELECT COUNT(*) FROM orders WHERE status='pending'")
        pending_orders = (await cur.fetchone())[0]
        cur = await db.execute("SELECT COUNT(*) FROM channels")
        channels_count = (await cur.fetchone())[0]
        cur = await db.execute("SELECT COUNT(*) FROM tickets WHERE status='open'")
        open_tickets = (await cur.fetchone())[0]
        cur = await db.execute(
            "SELECT COUNT(*) FROM gift_codes WHERE is_active=1 AND used_count < max_uses"
        )
        active_gifts = (await cur.fetchone())[0]
        return {
            "users_count": users_count,
            "pending_orders": pending_orders,
            "channels_count": channels_count,
            "open_tickets": open_tickets,
            "active_gifts": active_gifts,
        }
