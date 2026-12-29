import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")

_admin_ids_raw = os.getenv("ADMIN_IDS", "")
ADMIN_IDS = set(
    int(x.strip()) for x in _admin_ids_raw.split(",") if x.strip().isdigit()
)

CARD_NUMBER = os.getenv("CARD_NUMBER", "5022291071961450")
CARD_OWNER = os.getenv("CARD_OWNER", "")

# حجم رایگان یک‌بارمصرف برای هر کاربر (مگابایت) - بدون ریست روزانه
INITIAL_FREE_MB = float(os.getenv("INITIAL_FREE_MB", os.getenv("DAILY_FREE_MB", "10")))
# نگهداشت نام قبلی برای سازگاری
DAILY_FREE_MB = INITIAL_FREE_MB
PRICE_PER_100MB = int(os.getenv("PRICE_PER_100MB", "1000"))

# مقدار حجم هدیه (مگابایت) که به ازای هر دعوت موفق به دعوت‌کننده داده می‌شود
REFERRAL_BONUS_MB = float(os.getenv("REFERRAL_BONUS_MB", "20"))

# حداقل فاصله زمانی (ثانیه) بین دو درخواست هر کاربر، برای جلوگیری از اسپم
MIN_REQUEST_INTERVAL_SEC = float(os.getenv("MIN_REQUEST_INTERVAL_SEC", "1.5"))

DB_PATH = os.getenv("DB_PATH", "bot.db")
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

# تنظیمات استقرار ابری (Webhook روی سرویس‌هایی مثل Render)
WEBHOOK_URL = (
    os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL") or ""
).strip().rstrip("/")
WEBHOOK_PATH = os.getenv("WEBHOOK_PATH", "/webhook").strip() or "/webhook"
if not WEBHOOK_PATH.startswith("/"):
    WEBHOOK_PATH = "/" + WEBHOOK_PATH
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
PORT = int(os.getenv("PORT", "8080"))
BOT_MODE = os.getenv("BOT_MODE", "").strip().lower()  # webhook | polling | auto

# پوشه موقت برای فایل‌ها
TMP_DIR = os.getenv("TMP_DIR", "tmp_files")
os.makedirs(TMP_DIR, exist_ok=True)
