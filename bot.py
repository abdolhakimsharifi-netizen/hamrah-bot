# bot.py — نسخه نهایی و اصلاح‌شده فنی
import logging
import os
import io
import re
import html
import sqlite3
import unicodedata
import difflib
import urllib.request
import secrets
from datetime import datetime, timedelta
from contextlib import contextmanager
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)

# ---------- تنظیمات ----------
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
if not TOKEN:
    raise SystemExit("متغیر محیطی TELEGRAM_BOT_TOKEN تنظیم نشده است.")

ADMIN_ID = int(os.getenv("ADMIN_ID", "8924875108"))
DB_PATH = Path("/app/data/hamrah.db")
FONT_PATH = Path(__file__).resolve().parent / "Vazirmatn-Regular.ttf"
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "").rstrip("/")
WEBHOOK_PATH = os.getenv("WEBHOOK_PATH", "webhook")
WEBHOOK_PORT = int(os.getenv("PORT", "8443"))
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")

PLATFORM = "telegram"
MAX_SPECIALTIES = 10

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("hamrah")


# ---------- دیتابیس ----------
@contextmanager
def db_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with db_conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT 'worker',
            nationality TEXT NOT NULL DEFAULT '',
            language TEXT NOT NULL DEFAULT 'fa',
            country TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT '',
            city TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            telegram_username TEXT NOT NULL DEFAULT '',
            resume TEXT NOT NULL DEFAULT '',
            phone_public INTEGER NOT NULL DEFAULT 1,
            telegram_public INTEGER NOT NULL DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS admin_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            direction TEXT NOT NULL,
            text TEXT NOT NULL DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_admin_messages_user ON admin_messages(user_id);

        CREATE TABLE IF NOT EXISTS platform_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            platform TEXT NOT NULL,
            platform_uid INTEGER NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(platform, platform_uid)
        );
        CREATE INDEX IF NOT EXISTS idx_platform_uid
            ON platform_accounts(platform, platform_uid);

        CREATE TABLE IF NOT EXISTS link_codes (
            code TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            expires_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS specialties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            position INTEGER NOT NULL,
            UNIQUE(user_id, title)
        );
        CREATE INDEX IF NOT EXISTS idx_specialties_title ON specialties(title);

        CREATE TABLE IF NOT EXISTS catalog_cities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            country TEXT NOT NULL,
            name TEXT NOT NULL,
            UNIQUE(country, name)
        );

        CREATE TABLE IF NOT EXISTS catalog_specialties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            name TEXT NOT NULL,
            UNIQUE(category, name)
        );

        CREATE TABLE IF NOT EXISTS catalog_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            country TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT '',
            value TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employer_id INTEGER NOT NULL REFERENCES users(id),
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            specialty TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '',
            city TEXT NOT NULL,
            headcount INTEGER NOT NULL DEFAULT 1,
            cooperation TEXT NOT NULL DEFAULT '',
            wage TEXT NOT NULL DEFAULT '',
            contact_phone TEXT NOT NULL DEFAULT '',
            contact_telegram TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_search
            ON jobs(city, specialty, status);

        CREATE TABLE IF NOT EXISTS portfolio (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            file_id TEXT NOT NULL,
            caption TEXT NOT NULL DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
            applicant_id INTEGER NOT NULL REFERENCES users(id),
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(job_id, applicant_id)
        );
        CREATE INDEX IF NOT EXISTS idx_applications_applicant
            ON applications(applicant_id);
        CREATE INDEX IF NOT EXISTS idx_applications_job
            ON applications(job_id);

        CREATE TABLE IF NOT EXISTS ads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            category TEXT NOT NULL,
            subcategory TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            price TEXT NOT NULL DEFAULT '',
            city TEXT NOT NULL,
            neighborhood TEXT NOT NULL DEFAULT '',
            contact_phone TEXT NOT NULL DEFAULT '',
            contact_telegram TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_ads_search
            ON ads(category, subcategory, city, status);

        CREATE TABLE IF NOT EXISTS ad_photos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ad_id INTEGER NOT NULL REFERENCES ads(id) ON DELETE CASCADE,
            file_id TEXT NOT NULL,
            position INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_users_city ON users(city);
        """)
        try:
            db.execute("ALTER TABLE ads ADD COLUMN neighborhood TEXT NOT NULL DEFAULT ''")
        except Exception:
            pass
        _seed_catalogs(db)

def _seed_catalogs(db):
    cities = {
        "ایران": "تهران,مشهد,اصفهان,شیراز,تبریز,کرج,اهواز,قم,رشت,کرمانشاه,ارومیه,یزد,همدان,بندرعباس,قزوین,زنجان,سنندج,گرگان,ساری,کاشان,اراک,اردبیل,خرم‌آباد,بوشهر,کرمان,زاهدان,بیرجند,ایلام,شهرکرد,یاسوج,سمنان,بجنورد",
        "افغانستان": "کابل,هرات,مزار شریف,قندهار,جلال‌آباد,کندز,غزنی,بامیان,فراه,لشکرگاه,تالقان,پلخمری,خوست,فیض‌آباد,چاریکار,زرنج,شبرغان,میمنه,نیلی,اسعدآباد",
        "تاجیکستان": "دوشنبه,خجند,کولاب,قرغان‌تپه,پنجکنت,ایستراوشان",
        "پاکستان": "کراچی,لاهور,اسلام‌آباد,راولپندی,پیشاور,کویته,مولتان,حیدرآباد",
        "عراق": "بغداد,بصره,موصل,اربیل,کرکوک,نجف,کربلا,سلیمانیه"
    }
    for country, names in cities.items():
        for name in names.split(","):
            db.execute(
                "INSERT OR IGNORE INTO catalog_cities(country,name) VALUES(?,?)",
                (country, name.strip()),
            )

    catalog = {
        "پزشکی و سلامت": "پزشک عمومی,پزشک متخصص,دندانپزشک,داروساز,پرستار,ماما,بهیار,تکنسین آزمایشگاه,تکنسین رادیولوژی,فیزیوتراپیست,کاردرمانگر,گفتاردرمانگر,شنوایی‌شناس,بینایی‌سنج,روان‌شناس,روان‌پزشک,متخصص تغذیه,دامپزشک,کارشناس بهداشت عمومی,اپتومتریست,پرستار حیوانات,دستیار دندانپزشک,دستیار پزشک,امدادگر,نجات‌غریق",
        "مهندسی و فنی": "مهندس عمران,مهندس معماری,مهندس مکانیک,مهندس برق,مهندس الکترونیک,مهندس کامپیوتر,مهندس نرم‌افزار,مهندس صنایع,مهندس مواد,مهندس متالورژی,مهندس شیمی,مهندس نفت,مهندس معدن,مهندس هوافضا,مهندس خودرو,مهندس نقشه‌برداری,مهندس محیط زیست,مهندس کشاورزی,مهندس آب,مهندس سازه,مهندس تأسیسات,مهندس کنترل,مهندس رباتیک,مهندس ایمنی,مهندس کیفیت,برق‌کار,لوله‌کش,جوشکار,جوشکار آرگون,بنا,کاشی‌کار,نقاش ساختمان,نجار,کابینت‌ساز,آهنگر,تأسیسات‌کار,کولرساز,آسانسورکار,تراشکار,گچ‌کار,سنگ‌کار,شیشه‌بر,آسانسورساز,قالب‌ساز",
        "فناوری اطلاعات و کامپیوتر": "برنامه‌نویس,توسعه‌دهنده وب,توسعه‌دهنده موبایل,مهندس DevOps,تحلیلگر داده,دانشمند داده,مهندس هوش مصنوعی,متخصص یادگیری ماشین,متخصص امنیت سایبری,مدیر شبکه,مدیر سیستم,پشتیبان فنی,طراح پایگاه داده,تحلیلگر سیستم,تست‌کننده نرم‌افزار,طراح رابط کاربری,طراح تجربه کاربری,مدیر محصول,مدیر پروژه,اسکرام مستر,متخصص رایانش ابری,متخصص بلاکچین,بازی‌ساز,کارشناس سئو,تحلیلگر وب,یوتیوبر,ادمین شبکه اجتماعی,اینفلوئنسر",
        "آموزش و تدریس": "معلم ابتدایی,معلم متوسطه,دبیر ریاضی,دبیر فیزیک,دبیر شیمی,دبیر زیست,دبیر ادبیات,دبیر زبان انگلیسی,دبیر تاریخ,دبیر جغرافیا,دبیر تربیت بدنی,مدرس دانشگاه,مدرس آموزشگاه,مربی مهدکودک,مشاور تحصیلی,مدرس زبان خارجی,کارشناس آموزش,طراح آموزشی,پژوهشگر آموزشی,مشاور کنکور",
        "حقوق، مالی و اداری": "وکیل,قاضی,دادستان,کارشناس حقوقی,حسابدار,حسابرس,کارشناس مالی,تحلیلگر مالی,کارشناس بورس,کارشناس بیمه,کارشناس بانک,صندوق‌دار,کارشناس مالیات,مدیر مالی,کارشناس گمرک,کارشناس ارزیابی املاک,کارشناس سرمایه‌گذاری,کارشناس اعتبارات,مشاور مالی,کارشناس خزانه,منشی,دبیر,بایگان,کارشناس دفتری,مسئول دبیرخانه,مدیرعامل,مدیر اجرایی,مدیر منابع انسانی,کارشناس منابع انسانی,کارمند اداری,کارشناس برنامه‌ریزی,کارشناس سازمان,کارشناس کنترل پروژه,کارشناس قراردادها,کارشناس تحقیق و توسعه,کارشناس بهبود کیفیت,کارشناس HSE,کارشناس ISO,مشاور مدیریت,کارمند سازمان,کارمند شهرداری,اپراتور تلفن,کارشناس پشتیبانی,کارشناس فروش تلفنی",
        "هنر، رسانه و طراحی": "نویسنده,شاعر,روزنامه‌نگار,خبرنگار,ویرایشگر,مترجم,عکاس,عکاس خبری,فیلم‌بردار,کارگردان,تهیه‌کننده,تدوینگر,صدابردار,طراح صحنه,طراح لباس,گریمور,بازیگر,خواننده,نوازنده,آهنگساز,طراح گرافیک,طراح گرافیک دیجیتال,انیماتور,تصویرگر,کاریکاتوریست,خطاط,مجسمه‌ساز,نقاش,طراح داخلی,معمار منظر,گوینده رادیو,مجری تلویزیون,مدیر تبلیغات,وبلاگ‌نویس,فریلنسر",
        "فروش، بازاریابی و تجارت": "فروشنده,مدیر فروش,کارشناس بازاریابی,کارشناس تبلیغات,کارشناس روابط عمومی,کارشناس دیجیتال مارکتینگ,مدیر برند,کارشناس فروش,بازاریاب,کارشناس تجارت الکترونیک,مدیر فروشگاه,خریدار,کارشناس تدارکات,کارشناس صادرات و واردات,کارشناس لجستیک,انباردار,کارشناس زنجیره تأمین,نماینده فروش,کارشناس قیمت‌گذاری,مشاور کسب‌وکار,مشاور املاک,کارآفرین,پیمانکار",
        "خدمات و تعمیرات": "تعمیرکار خودرو,تعمیرکار موتور سیکلت,تعمیرکار لوازم خانگی,تعمیرکار موبایل,تعمیرکار کامپیوتر,مکانیک,اپراتور ماشین‌آلات,اپراتور CNC,کارگر خط تولید,کنترل کیفیت,بسته‌بند,انبارگردان,لیفتراک‌ران,جرثقیل‌ران,معدن‌کار,چاه‌کن,خیاط,طراح مد,کفاش,قالیشوی,خشکشویی,نظافتچی,خدمتکار,نگهبان,سرایدار,باغبان,آرایشگر,متخصص زیبایی,مانیکور,پوست‌ساز,ماساژور",
        "حمل‌ونقل": "راننده تاکسی,راننده اتوبوس,راننده کامیون,راننده قطار,راننده,خلبان,مهماندار هواپیما,ملوان,ناخدای کشتی,کنترلر ترافیک هوایی,کارشناس حمل و نقل,پستچی,پیک,راننده اسنپ,کارشناس ترافیک,متخصص باربری",
        "غذا، گردشگری و خدمات": "آشپز,سرآشپز,قناد,نانوا,قصاب,کبابی,باریستا,گارسون,مدیر رستوران,مدیر هتل,کارمند پذیرش هتل,راهنمای تور,آژانس گردشگری,کارشناس گردشگری,کارشناس زیارت",
        "کشاورزی، محیط زیست و دام": "کشاورز,دامدار,مرغدار,زنبوردار,ماهیگیر,پرورش‌دهنده آبزیان,کارشناس کشاورزی,کارشناس دام,کارشناس گیاه‌پزشکی,جنگلبان,کارشناس محیط زیست,کارشناس منابع طبیعی,کارشناس آبخیزداری,کارشناس شیلات",
        "ورزش و تربیت بدنی": "مربی فوتبال,مربی بدنسازی,مربی شنا,ورزشکار حرفه‌ای,داور ورزشی,کارشناس ورزش,مدیر باشگاه,فیزیوتراپیست ورزشی,کارشناس تغذیه ورزشی,مربی کودکان",
        "امنیت و نظامی": "سرباز,افسر ارتش,پلیس,آتش‌نشان,محافظ شخصی,کارشناس امنیت,کارشناس انتظامی,مرزبان,کارشناس اطلاعات,کارشناس دفاعی",
        "مشاوره و روان‌شناسی": "مشاور ازدواج,مشاور روان‌شناختی"
    }
    for category, names in catalog.items():
        for name in names.split(","):
            db.execute(
                "INSERT OR IGNORE INTO catalog_specialties(category,name) VALUES(?,?)",
                (category, name.strip()),
            )


# ---------- لایه دسترسی به کاربر ----------
def get_user_by_platform(platform: str, platform_uid: int):
    with db_conn() as db:
        row = db.execute(
            "SELECT user_id FROM platform_accounts WHERE platform=? AND platform_uid=?",
            (platform, platform_uid),
        ).fetchone()
        if not row:
            return None
        return db.execute("SELECT * FROM users WHERE id=?", (row["user_id"],)).fetchone()


def get_or_create_user(platform: str, platform_uid: int):
    user = get_user_by_platform(platform, platform_uid)
    if user:
        return user
    with db_conn() as db:
        cur = db.execute("INSERT INTO users(name) VALUES('')")
        new_id = cur.lastrowid
        db.execute(
            "INSERT INTO platform_accounts(user_id, platform, platform_uid) VALUES(?,?,?)",
            (new_id, platform, platform_uid),
        )
    return get_user_by_platform(platform, platform_uid)


def link_platform_account(existing_user_id: int, platform: str, platform_uid: int):
    with db_conn() as db:
        exists = db.execute(
            "SELECT user_id FROM platform_accounts WHERE platform=? AND platform_uid=?",
            (platform, platform_uid),
        ).fetchone()
        if exists:
            if exists["user_id"] == existing_user_id:
                return
            raise ValueError("این حساب قبلاً به کاربر دیگری متصل شده است.")
        db.execute(
            "INSERT INTO platform_accounts(user_id, platform, platform_uid) VALUES(?,?,?)",
            (existing_user_id, platform, platform_uid),
        )


def get_specialties(user_id: int):
    with db_conn() as db:
        rows = db.execute(
            "SELECT title FROM specialties WHERE user_id=? ORDER BY position",
            (user_id,),
        ).fetchall()
    return [r["title"] for r in rows]


def save_profile(user_id, name, country, city, category, specialties, phone,
                 telegram_username, resume, phone_public=True, telegram_public=True, role="worker"):
    specialties = specialties[:MAX_SPECIALTIES]
    with db_conn() as db:
        db.execute("""
            UPDATE users SET name=?, role=?, country=?, city=?, category=?, phone=?,
                telegram_username=?, resume=?, phone_public=?, telegram_public=?
            WHERE id=?
        """, (name, role, country, city, category, phone, telegram_username,
              resume, int(phone_public), int(telegram_public), user_id))
        db.execute("DELETE FROM specialties WHERE user_id=?", (user_id,))
        for pos, title in enumerate(specialties, start=1):
            db.execute(
                "INSERT INTO specialties(user_id,title,position) VALUES(?,?,?)",
                (user_id, title, pos),
            )


def create_link_code(user_id: int) -> str:
    code = f"{secrets.randbelow(900000) + 100000:06d}"
    expires = (datetime.utcnow() + timedelta(minutes=10)).isoformat()
    with db_conn() as db:
        db.execute("DELETE FROM link_codes WHERE expires_at < ?",
                   (datetime.utcnow().isoformat(),))
        db.execute(
            "INSERT OR REPLACE INTO link_codes(code,user_id,expires_at) VALUES(?,?,?)",
            (code, user_id, expires),
        )
    return code


def consume_link_code(code: str):
    now = datetime.utcnow().isoformat()
    with db_conn() as db:
        row = db.execute(
            "SELECT user_id FROM link_codes WHERE code=? AND expires_at > ?",
            (code, now),
        ).fetchone()
        if not row:
            return None
        db.execute("DELETE FROM link_codes WHERE code=?", (code,))
        return row["user_id"]


# ---------- توابع کمکی ----------
def fa(text: str) -> str:
    if not text:
        return ""
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(str(text)))
    except Exception:
        return str(text)


def norm(value: str) -> str:
    value = (value or "").replace("ي", "ی").replace("ى", "ی").replace("ك", "ک")
    value = value.replace("ۀ", "ه").replace("ة", "ه").replace("ؤ", "و")
    value = value.replace("\u200c", " ").replace("\u200f", "").replace("\u0640", "")
    value = "".join(ch for ch in value if not unicodedata.category(ch).startswith("M"))
    value = re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE)
    return " ".join(value.casefold().split())


def catalog_matches(table: str, country: str, category: str, query: str, limit: int = 8):
    with db_conn() as db:
        if table == "cities":
            rows = db.execute(
                "SELECT name FROM catalog_cities WHERE country=? ORDER BY name",
                (country,),
            ).fetchall()
        elif category and category not in ("عمومی", ""):
            rows = db.execute(
                "SELECT name FROM catalog_specialties WHERE category=? ORDER BY name",
                (category,),
            ).fetchall()
            if not rows:
                rows = db.execute(
                    "SELECT DISTINCT name FROM catalog_specialties ORDER BY name"
                ).fetchall()
        else:
            rows = db.execute(
                "SELECT DISTINCT name FROM catalog_specialties ORDER BY name"
            ).fetchall()

    q = norm(query)
    if not q:
        return []
    query_words = q.split()
    ranked = []
    for row in rows:
        name = row["name"]
        candidate = norm(name)
        candidate_words = candidate.split()
        score = 0.0
        if candidate == q:
            score = 1.0
        elif candidate.startswith(q):
            score = 0.98
        elif q in candidate:
            score = 0.95
        else:
            best_share = 0.0
            for qw in query_words:
                if len(qw) < 3:
                    continue
                pq = qw[:3]
                for cw in candidate_words:
                    if len(cw) < 3:
                        continue
                    if pq == cw[:3]:
                        sim = difflib.SequenceMatcher(None, qw, cw).ratio()
                        if sim > best_share:
                            best_share = sim
            if best_share > 0:
                score = 0.50 + best_share * 0.40
            else:
                max_sim = max(
                    (difflib.SequenceMatcher(None, q, cw).ratio()
                     for cw in candidate_words),
                    default=0.0,
                )
                if max_sim >= 0.75:
                    score = 0.50 + max_sim * 0.30
                else:
                    continue
        ranked.append((score, name))

    ranked.sort(key=lambda x: (-x[0], len(x[1]), x[1]))
    return [name for _, name in ranked[:limit]]


def _valid_phone(value: str) -> bool:
    return bool(re.fullmatch(r"\+?\d{8,15}", (value or "").strip()))

async def request_catalog_addition(context, uid, kind, value, country="", category="", chat_id=None):
    """
    بررسی می‌کند اگر شهر یا تخصص جدید است، درخواست را برای ادمین ارسال کند.
    kind: 'city' یا 'specialty'
    """
    if not value or not value.strip():
        return
    value = value.strip()
    
    with db_conn() as db:
        if kind == "city":
            exists = db.execute(
                "SELECT 1 FROM catalog_cities WHERE name=?", (value,)
            ).fetchone()
        elif kind == "specialty":
            exists = db.execute(
                "SELECT 1 FROM catalog_specialties WHERE name=?", (value,)
            ).fetchone()
        else:
            return
        
        if exists:
            return  # از قبل در دیتابیس وجود دارد
        
        # ثبت درخواست
        cur = db.execute(
            "INSERT INTO catalog_requests(user_id,kind,country,category,value) VALUES(?,?,?,?,?)",
            (uid, kind, country, category, value),
        )
        req_id = cur.lastrowid
    
    # ارسال به ادمین
    if ADMIN_ID:
        kind_fa = "شهر" if kind == "city" else "تخصص"
        try:
            await context.bot.send_message(
                ADMIN_ID,
                f"📥 درخواست افزودن {kind_fa} جدید:\n"
                f"🔹 مقدار: {value}\n"
                f"🆔 شناسه درخواست: {req_id}",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("✅ تأیید و افزودن", callback_data=f"approve_catalog:{req_id}")
                ]]),
            )
        except Exception:
            logger.exception("admin notify failed")
# ============================================================
# قسمت ۲: کیبوردها و نمایش‌ها
# ============================================================

CATEGORIES = [
    "پزشکی و سلامت", "مهندسی و فنی", "فناوری اطلاعات و کامپیوتر",
    "آموزش و تدریس", "حقوق، مالی و اداری", "هنر، رسانه و طراحی",
    "فروش، بازاریابی و تجارت", "خدمات و تعمیرات", "حمل‌ونقل",
    "غذا، گردشگری و خدمات", "کشاورزی، محیط زیست و دام",
    "ورزش و تربیت بدنی", "امنیت و نظامی", "مشاوره و روان‌شناسی"
]
COUNTRY_NAMES = ["ایران", "افغانستان"]

AD_CATEGORIES = [
    "🏠 املاک",
    "🚗 وسایل نقلیه",
    "📱 کالای دیجیتال",
    "🏡 خانه و آشپزخانه",
    "🛠 خدمات",
    "🧴 وسایل شخصی",
    "🎮 سرگرمی و فراغت",
    "💼 استخدام و کاریابی",
    "🏋️ ورزش و تناسب اندام",
    "💼 سایر",
]

AD_SUBCATEGORIES = {
    "🏠 املاک": [
        "اجاره مسکونی (آپارتمان/خانه/ویلا)",
        "فروش مسکونی (آپارتمان/خانه/ویلا)",
        "اجاره تجاری و اداری (دفتر/مغازه/مطب)",
        "فروش تجاری و اداری (دفتر/مغازه/مطب)",
        "اجاره کوتاه‌مدت (سوئیت/ویلا)",
        "زمین و کلنگی (فروش/مشارکت)",
        "مشارکت در ساخت و پیش‌فروش",
    ],
    "🚗 وسایل نقلیه": [
        "خودرو - سواری و وانت",
        "خودرو - کلاسیک",
        "خودرو - اجاره‌ای",
        "خودرو - سنگین",
        "قطعات یدکی و لوازم جانبی",
        "موتورسیکلت",
        "قایق و سایر وسایل نقلیه",
    ],
    "📱 کالای دیجیتال": [
        "موبایل و تبلت (گوشی/تبلت/لوازم)",
        "رایانه و تجهیزات (لپ‌تاپ/رومیزی/قطعات/شبکه/پرینتر)",
        "کنسول، بازی ویدئویی و آنلاین",
        "صوتی و تصویری (تلویزیون/دوربین/سیستم صوتی/مداربسته)",
        "تلفن رومیزی",
    ],
    "🏡 خانه و آشپزخانه": [
        "لوازم خانگی برقی (یخچال/لباسشویی/ظرفشویی/جارو/سایر)",
        "ظروف و لوازم آشپزخانه (سرو/پخت/نگهدارنده/خیاطی/متفرقه)",
        "مبلمان و صنایع چوب (خانگی/اداری/میز/کمد/تخت/سایر)",
        "نور و روشنایی (لوستر/آباژور/لامپ/تزئینی)",
        "فرش، گلیم و موکت (فرش/تابلوفرش/روفرشی/موکت/پادری)",
        "تشک، روتختی و رختخواب",
        "لوازم دکوری و تزئینی (پرده/آینه/تابلو/گل/صنایع دستی)",
        "تهویه، سرمایش و گرمایش (کولر/بخاری/پکیج/آبگرمکن)",
        "شست‌وشو و نظافت",
        "حمام و سرویس بهداشتی",
    ],
    "🛠 خدمات": [
        "موتور و ماشین",
        "پذیرایی و مراسم",
        "خدمات رایانه‌ای و موبایل",
        "مالی، حسابداری و بیمه",
        "حمل و نقل",
        "پیشه و مهارت",
        "آرایشگری و زیبایی",
        "نظافت",
        "باغبانی و درختکاری",
        "آموزشی",
    ],
    "🧴 وسایل شخصی": [
        "کیف، کفش و لباس",
        "زیورآلات و اکسسوری (ساعت/جواهرات/بدلیجات)",
        "آرایشی، بهداشتی و درمانی",
        "وسایل بچه و اسباب‌بازی",
    ],
    "🎮 سرگرمی و فراغت": [
        "بلیط (کنسرت/تئاتر/ورزشی/تور/حمل‌ونقل)",
        "کتاب و مجله",
        "دوچرخه، اسکیت و اسکوتر",
        "حیوانات و لوازم جانبی",
        "کلکسیون و اشیای عتیقه",
        "آلات موسیقی",
        "ورزش و تناسب اندام (تجهیزات/کوهنوردی/آبی/زمستانی)",
        "اسباب‌بازی",
    ],
    "💼 استخدام و کاریابی": [
        "استخدام تمام وقت",
        "استخدام پاره وقت",
        "پروژه‌ای",
        "کارآموزی",
    ],
    "🏋️ ورزش و تناسب اندام": [
        "تجهیزات ورزشی",
        "باشگاه",
        "مربی",
        "لباس ورزشی",
    ],
    "💼 سایر": [
        "سایر موارد",
    ],
}


# ---------- کیبوردها ----------
def choices_keyboard(kind: str, values, mark_first: bool = False):
    rows = []
    for i, v in enumerate(values):
        label = f"✅ {v}" if (mark_first and i == 0) else v
        rows.append([InlineKeyboardButton(label, callback_data=f"pick:{kind}:{i}")])
    return InlineKeyboardMarkup(rows)


def job_search_city_keyboard(cities):
    rows = []
    for i, c in enumerate(cities):
        rows.append([InlineKeyboardButton(c, callback_data=f"pick:jobsearchcity:{i}")])
    return InlineKeyboardMarkup(rows)


def worker_search_city_keyboard(cities, manual_query=None):
    rows = []
    for i, c in enumerate(cities):
        if i == 0 and manual_query is not None:
            rows.append([InlineKeyboardButton(c, callback_data="pick:workersearchcity_manual")])
        else:
            rows.append([InlineKeyboardButton(c, callback_data=f"pick:workersearchcity:{i}")])
    return InlineKeyboardMarkup(rows)

def category_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(c, callback_data=f"pick:category:{i}")]
        for i, c in enumerate(CATEGORIES)
    ])


def main_keyboard(user_id=None):
    buttons = [
        [InlineKeyboardButton("📢 ثبت آگهی (مشابه برنامه دیوار)", callback_data="new_ad")],
        [InlineKeyboardButton("🔎 جستجو آگهی (مشابه برنامه دیوار)", callback_data="search_ads")],
        [InlineKeyboardButton("🔎 دنبال کار می‌گردم", callback_data="browse_jobs")],
        [InlineKeyboardButton("👷 دنبال نیروی کار هستم", callback_data="search_workers")],
        [InlineKeyboardButton("📢 ثبت آگهی استخدام", callback_data="new_job")],
        [InlineKeyboardButton("👤 پروفایل من", callback_data="my_profile")],
    ]
    if user_id == ADMIN_ID:   # ← فقط اگر ادمین بود
        buttons.append([InlineKeyboardButton("🛠 پنل مدیریت (ادمین)", callback_data="admin_panel")])
    return InlineKeyboardMarkup(buttons)


def profile_edit_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ نام و نام خانوادگی", callback_data="edit:name"),
         InlineKeyboardButton("🌍 کشور", callback_data="edit:country")],
        [InlineKeyboardButton("📍 شهر", callback_data="edit:city"),
         InlineKeyboardButton("🧰 تخصص‌ها", callback_data="edit:specialties")],
        [InlineKeyboardButton("📞 شماره تلفن", callback_data="edit:phone"),
         InlineKeyboardButton("✈️ آیدی تلگرام", callback_data="edit:telegram")],
        [InlineKeyboardButton("📝 توضیحات و سوابق", callback_data="edit:resume"),
         InlineKeyboardButton("🗑 حذف کامل پروفایل", callback_data="delete_profile_confirm")],
        [InlineKeyboardButton("📷 تغییر عکس پروفایل", callback_data="profile_change_photo"),
         InlineKeyboardButton("🖼 افزودن نمونه‌کار", callback_data="profile_add_sample")],
        [InlineKeyboardButton("🗂 مدیریت نمونه‌کارها", callback_data="portfolio_manage"),
         InlineKeyboardButton("📄 پیش نمایش رزومه", callback_data="preview_resume")],
        [InlineKeyboardButton("🏠 منوی اصلی", callback_data="main_menu")]
    ])


def ad_category_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(cat, callback_data=f"adcat:{i}")]
        for i, cat in enumerate(AD_CATEGORIES)
    ])


def ad_subcategory_keyboard(category):
    subcats = AD_SUBCATEGORIES.get(category, [])
    rows = [[InlineKeyboardButton(sub, callback_data=f"adsub:{i}")]
            for i, sub in enumerate(subcats)]
    rows.append([InlineKeyboardButton("🔙 بازگشت به دسته‌بندی‌ها",
                                      callback_data="back_to_ad_categories")])
    return InlineKeyboardMarkup(rows)


def _ad_confirm_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ تأیید و ثبت آگهی", callback_data="confirm_ad")],
        [InlineKeyboardButton("❌ لغو", callback_data="cancel_flow")],
    ])


def _job_confirm_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ تأیید و انتشار", callback_data="confirm_job")],
        [InlineKeyboardButton("❌ لغو آگهی", callback_data="cancel_flow")],
    ])


# ---------- نمایش‌ها ----------
async def show_edit_menu(message):
    await message.reply_text(
        "کدام بخش پروفایلت را می‌خواهی ویرایش کنی؟",
        reply_markup=profile_edit_keyboard(),
    )


async def show_portfolio(message, user_id: int):
    with db_conn() as db:
        samples = db.execute(
            "SELECT file_id, caption FROM portfolio "
            "WHERE user_id=? AND caption!='__profile_photo__' ORDER BY id DESC",
            (user_id,),
        ).fetchall()
    if not samples:
        await message.reply_text("هنوز نمونه‌کاری ثبت نشده است.")
        return
    await message.reply_text("🗂 نمونه‌کارها:")
    for s in samples:
        try:
            await message.reply_photo(photo=s["file_id"], caption=s["caption"] or "نمونه‌کار")
        except Exception as e:
            logger.warning("portfolio photo failed: %s", e)


def _ad_preview(d: dict) -> str:
    city = d.get('ad_city', '')
    neighborhood = d.get('ad_neighborhood', '')
    location = f"{city} - {neighborhood}" if neighborhood else city
    return (
        f"📋 پیش‌نمایش آگهی:\n\n"
        f"عنوان: {d.get('ad_title', '')}\n"
        f"دسته: {d.get('ad_category', '')} - {d.get('ad_subcategory', '')}\n"
        f"شهر/محله: {location}\n"
        f"قیمت: {d.get('ad_price', '')}\n"
        f"توضیحات: {d.get('ad_description', '')}\n"
        f"📞 تماس: {d.get('ad_phone', '') or 'ثبت نشده'}\n"
        f"✈️ تلگرام: {d.get('ad_telegram', '') or 'ثبت نشده'}\n\n"
        f"⚠️ آگهی پس از تأیید شما و سپس تأیید اپراتور منتشر خواهد شد."
    )


def _build_job_preview(d: dict, employer_username: str) -> str:
    raw_contact = (d.get("job_contact", "") or "").strip()
    if raw_contact:
        safe = html.escape(raw_contact)
        href = re.sub(r"[^\d+]", "", raw_contact)
        contact = f"<a href='tel:{href}'>{safe}</a>"
    else:
        contact = "ثبت نشده"
    return "\n".join([
        "📋 پیش‌نمایش آگهی\n",
        f"عنوان: {html.escape(d.get('job_title', ''))}",
        f"شرح: {html.escape(d.get('job_description', ''))}",
        f"تخصص: {html.escape(d.get('job_specialty', ''))}",
        f"شهر: {html.escape(d.get('job_city', ''))}",
        f"تعداد نیرو: {d.get('job_count', '')}",
        f"همکاری: {html.escape(d.get('job_cooperation', ''))}",
        f"دستمزد: {html.escape(d.get('job_wage', ''))}",
        f"شماره تماس: {contact}",
        f"آیدی تلگرام: {html.escape(employer_username) or 'ثبت نشده'}",
        "\nآگهی با تأیید شما سپس تایید اپراتور منتشر خواهد شد :",
    ])


async def send_profile(message, user_id: int, owner_view: bool = False):
    with db_conn() as db:
        user = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not user:
        await message.reply_text("این پروفایل پیدا نشد.")
        return

    specs = get_specialties(user_id)
    with db_conn() as db:
        profile_photo = db.execute(
            "SELECT file_id FROM portfolio WHERE user_id=? "
            "AND caption='__profile_photo__' ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone()

    show_phone = owner_view or bool(user["phone_public"])
    show_tg = owner_view or bool(user["telegram_public"])
    phone_display = (user["phone"] or "ثبت نشده") if show_phone else "🔒 مخفی"
    tg_display = (user["telegram_username"] or "ثبت نشده") if show_tg else "🔒 مخفی"

    img = Image.new("RGB", (1000, 950), color="#f4f6f9")
    d = ImageDraw.Draw(img)

    if not FONT_PATH.exists():
        try:
            url = ("https://github.com/rastikerdar/vazirmatn/raw/master/"
                   "fonts/ttf/Vazirmatn-Regular.ttf")
            urllib.request.urlretrieve(url, str(FONT_PATH))
        except Exception as e:
            logger.error("Font download failed: %s", e)

    try:
        font_large = ImageFont.truetype(str(FONT_PATH), 45)
        font_medium = ImageFont.truetype(str(FONT_PATH), 32)
        font_small = ImageFont.truetype(str(FONT_PATH), 26)
    except Exception:
        font_large = font_medium = font_small = ImageFont.load_default()

    primary, accent, text_color = "#2c3e50", "#3498db", "#34495e"
    d.rectangle([0, 0, 1000, 150], fill=primary)
    d.text((500, 75), fa("پروفایل حرفه‌ای همراه"), font=font_large, fill="white", anchor="mm")

    if profile_photo:
        try:
            tg_file = await context.bot.get_file(profile_photo["file_id"])
            b = await tg_file.download_as_bytearray()
            prof_img = Image.open(io.BytesIO(b)).convert("RGB").resize((220, 220))
            img.paste(prof_img, (40, 180))
        except Exception as e:
            logger.error("profile photo load failed: %s", e)

    y = 200
    d.text((950, y), fa(f"نام: {user['name']}"), font=font_medium, fill=text_color, anchor="ra"); y += 60
    d.text((950, y), fa(f"شهر: {user['city']} - {user['country'] or ''}"),
           font=font_small, fill=text_color, anchor="ra"); y += 60
    d.text((950, y), fa(f"شماره تماس: {phone_display}"), font=font_small, fill=text_color, anchor="ra"); y += 60
    d.text((950, y), fa(f"آیدی تلگرام: {tg_display}"), font=font_small, fill=text_color, anchor="ra"); y += 60
    d.line([(50, y), (950, y)], fill=accent, width=3)

    y += 40
    d.text((950, y), fa("مهارت‌ها و تخصص‌ها:"), font=font_medium, fill=primary, anchor="ra"); y += 50
    specs_text = "، ".join(specs) if specs else "ثبت نشده"
    for line in [specs_text[i:i+60] for i in range(0, len(specs_text), 60)][:3]:
        d.text((950, y), fa(line), font=font_small, fill=text_color, anchor="ra"); y += 40

    y += 20
    d.line([(50, y), (950, y)], fill=accent, width=3)
    y += 40
    d.text((950, y), fa("درباره من:"), font=font_medium, fill=primary, anchor="ra"); y += 50
    resume_text = user["resume"] or "توضیحی ثبت نشده"
    for line in [resume_text[i:i+60] for i in range(0, len(resume_text), 60)][:6]:
        d.text((950, y), fa(line), font=font_small, fill=text_color, anchor="ra"); y += 40

    out = io.BytesIO()
    img.save(out, format="JPEG", quality=95)
    out.seek(0)

    # 👇 ساخت دکمه‌ها بر اساس حالت نمایش 👇
    if owner_view:
        keyboard = [
            [
                InlineKeyboardButton("🏠 منو اصلی", callback_data="main_menu"),
                InlineKeyboardButton("✏️ ویرایش", callback_data="profile_edit"),
            ],
            [
                InlineKeyboardButton("🖼 نمونه‌کارها", callback_data=f"show_portfolio:{user_id}"),
                InlineKeyboardButton("📢 آگهی‌های من", callback_data="user_ads_menu"),
            ],
        ]
    else:
        keyboard = [[
            InlineKeyboardButton("📞 راه‌های ارتباطی", callback_data=f"show_contact:{user_id}"),
            InlineKeyboardButton("🖼 نمونه‌کارها", callback_data=f"show_portfolio:{user_id}"),
        ]]
    # 👆 پایان کد جدید 👆

    try:
        await message.reply_photo(photo=out, reply_markup=InlineKeyboardMarkup(keyboard))
    except Exception as e:
        logger.error("send resume image failed: %s", e)
        body = (
            f"👤 {user['name']}\n🌍 {user['country'] or '—'} - {user['city']}\n"
            f"💼 مهارت‌ها: {'، '.join(specs) if specs else 'ثبت نشده'}"
        )
        await message.reply_text(body)
        # ============================================================
# قسمت ۳: توابع شروع، اتصال حساب و مدیریت متن
# ============================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message:
        target = update.message
    elif update.callback_query and update.callback_query.message:
        target = update.callback_query.message
    else:
        return

    if context.args and context.args[0].startswith("portfolio_"):
        try:
            uid = int(context.args[0].split("_", 1)[1])
        except (ValueError, IndexError):
            await target.reply_text("لینک نامعتبر است.")
            return
        await show_portfolio(target, uid)
        return

    context.user_data.clear()
    tg_uid = update.effective_user.id
    user = get_or_create_user(PLATFORM, tg_uid)

    # 👇 دیگر دکمه ثبت‌نام به منو اضافه نمی‌شود
    keyboard = list(main_keyboard(tg_uid).inline_keyboard)
    
    if user and user["name"]:
        welcome = f"سلام {user['name']} عزیز! 🌱\nبه همراه خوش آمدی."
    else:
        welcome = "سلام! به «همراه» خوش آمدید. 🌱\nلطفاً از منوی زیر یک گزینه را انتخاب کنید."

    await target.reply_text(welcome, reply_markup=InlineKeyboardMarkup(keyboard))


async def link_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "برای اتصال حساب، کد ۶ رقمی که از ربات بله دریافت کرده‌اید را این‌طور بفرستید:\n"
            "/link 123456"
        )
        return
    code = context.args[0].strip()
    target_user_id = consume_link_code(code)
    if not target_user_id:
        await update.message.reply_text("❌ کد نامعتبر یا منقضی شده است.")
        return
    try:
        link_platform_account(target_user_id, PLATFORM, update.effective_user.id)
    except ValueError as e:
        await update.message.reply_text(f"❌ {e}")
        return
    await update.message.reply_text("✅ حساب تلگرام شما با موفقیت به حساب اصلی متصل شد!")


async def link_from_other_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tg_uid = update.effective_user.id
    user = get_user_by_platform(PLATFORM, tg_uid)
    if not user or not user["name"]:
        await update.message.reply_text(
            "ابتدا پروفایل خود را در همین ربات تکمیل کنید، سپس دوباره امتحان کنید."
        )
        return
    code = create_link_code(user["id"])
    await update.message.reply_text(
        "🔗 برای اتصال حساب خود در بله، کد زیر را در ربات بله بفرستید:\n\n"
        f"<code>{code}</code>\n\n"
        "⏱ این کد ۱۰ دقیقه اعتبار دارد و یک‌بارمصرف است.",
        parse_mode="HTML",
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    if not text:
        return

    tg_uid = update.effective_user.id
    user = get_or_create_user(PLATFORM, tg_uid)
    uid = user["id"]
    flow = context.user_data.get("flow")
        # ---------- ادمین در حال ارسال پیام به کاربر ----------
    if context.user_data.get("admin_msg_mode") and update.effective_user.id == ADMIN_ID:
        target_user_id = context.user_data.pop("admin_msg_target_user", None)
        context.user_data.pop("admin_msg_mode", None)
        if target_user_id:
            with db_conn() as db:
                row = db.execute(
                    "SELECT platform_uid FROM platform_accounts WHERE user_id=? AND platform='telegram'",
                    (target_user_id,)
                ).fetchone()
                db.execute(
                    "INSERT INTO admin_messages(user_id, direction, text) VALUES(?,?,?)",
                    (target_user_id, "to_user", text),
                )
            if row:
                try:
                    kb = InlineKeyboardMarkup([[
                        InlineKeyboardButton("✍️ پاسخ به مدیریت", callback_data="user_reply_to_admin")
                    ]])
                    await context.bot.send_message(
                        chat_id=row["platform_uid"],
                        text=f" پیام از طرف مدیریت :\n\n{text}\n",
                        reply_markup=kb,
                    )
                    await update.message.reply_text("✅ پیام برای کاربر ارسال شد.")
                except Exception as e:
                    await update.message.reply_text(f"❌ ارسال ناموفق: {e}")
            else:
                await update.message.reply_text("❌ کاربر تلگرامی پیدا نشد.")
        return

    if flow == "ad_search_city":
        query = text.strip()
        matches = catalog_matches("cities", "ایران", "", query) + catalog_matches("cities", "افغانستان", "", query)
        seen = set()
        matches = [m for m in matches if not (m in seen or seen.add(m))]
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        context.user_data["ad_search_city_query"] = query
        context.user_data["flow"] = "ad_search_city_confirm"
        keyboard = [[InlineKeyboardButton(query, callback_data="ad_search_city_manual")]]
        for i, city in enumerate(matches[:8]):
            if city != query:
                keyboard.append([InlineKeyboardButton(city, callback_data=f"pick:adsearchcity:{i}")])
        await update.message.reply_text(
            "شهر مورد نظر را انتخاب کنید یا تایپ کنید:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return   

    # ---------- پاسخ کاربر به ادمین ----------
    if context.user_data.get("reply_to_admin"):
        context.user_data.pop("reply_to_admin", None)
        with db_conn() as db:
            db.execute(
                "INSERT INTO admin_messages(user_id, direction, text) VALUES(?,?,?)",
                (uid, "to_admin", text),
            )
        try:
            kb = InlineKeyboardMarkup([[
                InlineKeyboardButton(f"👤 مشاهده پروفایل کاربر #{uid}", callback_data=f"admin_view_user:{uid}")
            ]])
            await context.bot.send_message(
                chat_id=ADMIN_ID,
                text=f"📩 پاسخ کاربر #{uid}:\n\n{text}",
                reply_markup=kb,
            )
            await update.message.reply_text("✅ پیام شما برای مدیریت ارسال شد.")
        except Exception as e:
            await update.message.reply_text(f"❌ ارسال ناموفق: {e}")
        return
        # ---------- جستجوی ادمین در آگهی‌های استخدام ----------
    if context.user_data.get("admin_jobs_search_mode") and update.effective_user.id == ADMIN_ID:
        query = text.strip()
        context.user_data.pop("admin_jobs_search_mode", None)
        with db_conn() as db:
            jobs = db.execute(
                "SELECT j.*, u.name as employer_name FROM jobs j JOIN users u ON j.employer_id=u.id "
                "WHERE j.status='approved' AND (j.title LIKE ? OR j.city LIKE ? OR j.specialty LIKE ? OR j.description LIKE ?) "
                "ORDER BY j.id DESC LIMIT 20",
                (f"%{query}%", f"%{query}%", f"%{query}%", f"%{query}%"),
            ).fetchall()
        if not jobs:
            await update.message.reply_text(f"هیچ آگهی استخدامی با «{query}» یافت نشد.")
            return
        for job in jobs:
            text_msg = (
                f"💼 آگهی استخدام #{job['id']}\n"
                f"👤 {job['employer_name'] or 'بی‌نام'}\n"
                f"📝 {job['title']}\n"
                f"🧰 {job['specialty']}\n"
                f"📍 {job['city']} | 💰 {job['wage']}\n"
                f"🗓 {_to_jalali(job['created_at'])}"
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("👁 مشاهده کامل", callback_data=f"admin_view_job:{job['id']}"),
                 InlineKeyboardButton("🗑 حذف", callback_data=f"admin_delete_job:{job['id']}")],
            ])
            await update.message.reply_text(text_msg, reply_markup=kb)
        return

    if flow and flow.endswith("_search"):
        context.user_data.pop("last_choices", None)

    # ==========================================
    # ۱. جستجوی آگهی
    # ==========================================
    if flow == "ad_search_query":
        query = text[:80]
        city = context.user_data.get("ad_search_city", "")
        context.user_data["ad_search_last_query"] = query
        context.user_data["ad_search_city"] = city

        with db_conn() as db:
            total = db.execute(
                "SELECT COUNT(*) as c FROM ads WHERE status='approved' AND city=? "
                "AND (title LIKE ? OR description LIKE ? OR category LIKE ? OR subcategory LIKE ?)",
                (city, f"%{query}%", f"%{query}%", f"%{query}%", f"%{query}%"),
            ).fetchone()["c"]
            ads = db.execute(
                "SELECT * FROM ads WHERE status='approved' AND city=? "
                "AND (title LIKE ? OR description LIKE ? OR category LIKE ? OR subcategory LIKE ?) "
                "ORDER BY created_at DESC LIMIT 5 OFFSET 0",
                (city, f"%{query}%", f"%{query}%", f"%{query}%", f"%{query}%"),
            ).fetchall()

        if not ads:
            await update.message.reply_text(
                f"هیچ آگهی‌ای با «{query}» در «{city}» پیدا نشد."
            )
            context.user_data["flow"] = None
            return

        await update.message.reply_text(
            f"آگهی‌های «{city}» با «{query}» (صفحه 1 از {(total - 1) // 5 + 1}):"
        )

        for ad in ads:
            date_fa = _to_jalali(ad['created_at'])
            text_msg = (
                f"📢 آگهی #{ad['id']}\n"
                f"📝 {ad['title']}\n"
                f"📂 {ad['category']} → {ad['subcategory']}\n"
                f"💰 {ad['price']}\n"
                f"📍 {ad['city']}"
                + (f" - {ad['neighborhood']}" if ad['neighborhood'] else "")
                + f"\n🗓 {date_fa}"
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("مشاهده کامل", callback_data=f"view_ad_photos:{ad['id']}")]
            ])
            await update.message.reply_text(text_msg, reply_markup=kb)

        if total > 5:
            kb_next = InlineKeyboardMarkup([[
                InlineKeyboardButton("ادامه", callback_data="ad_search_query_next:1")
            ]])
            await update.message.reply_text("برای دیدن نتایج بعدی روی «ادامه» بزنید:", reply_markup=kb_next)
        else:
            kb_end = InlineKeyboardMarkup([[
                InlineKeyboardButton("بازگشت به منوی اصلی", callback_data="main_menu")
            ]])
            await update.message.reply_text("پایان نتایج.", reply_markup=kb_end)

        context.user_data["flow"] = None
        return
    # ==========================================
    # ۲. ثبت‌نام (مراحل)
    # ==========================================
    if flow == "register_name":
        context.user_data["reg_name"] = text[:100]
        context.user_data["flow"] = "register_language"
        
        await update.message.reply_text(
            "لطفاً زبان مورد نظر خود را انتخاب کنید:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🇮🇷 فارسی", callback_data="set_lang:fa")],
                [InlineKeyboardButton("🇬🇧 English", callback_data="set_lang:en")],
                [InlineKeyboardButton("🇸🇦 العربية", callback_data="set_lang:ar")],
                [InlineKeyboardButton("🇹🇷 Türkçe", callback_data="set_lang:tr")],
            ])
        )
        return

    if flow == "register_city_search":
        query = text.strip()
        matches = catalog_matches("cities", context.user_data.get("reg_country", ""), "", query)
        if query in matches:
            matches.remove(query)
        matches.insert(0, query)
        context.user_data["last_choices"] = matches
        await update.message.reply_text(
            "لطفاً شهر مورد نظر را انتخاب کنید:",
            reply_markup=choices_keyboard("city", matches),
        )
        return

    if flow == "register_specialty_search":
        query = text.strip()
        if query in ["پایان", "ادامه", "تمام", "ثبت", "پایان ثبت"]:
            if not context.user_data.get("reg_specialties"):
                await update.message.reply_text(
                    "شما هنوز هیچ تخصصی ثبت نکرده‌اید. لطفاً حداقل یک تخصص وارد کنید:"
                )
                return
            context.user_data["flow"] = "register_phone"
            buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_reg_phone")]]
            user_phone = user["phone"] if user and user["phone"] else ""
            if user_phone:
                buttons.append([InlineKeyboardButton(f"ثبت شماره من: {user_phone}", callback_data="use_my_reg_phone")])
                await update.message.reply_text(
                "شماره تماس خود را بنویسید (اختیاری):",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
            return
        matches = catalog_matches("specialties", "", "", query)
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        await update.message.reply_text(
            "لطفاً تخصص مورد نظر خود را از فهرست زیر انتخاب کنید:",
            reply_markup=choices_keyboard("specialty", matches),
        )
        return

    if flow == "register_phone":
        phone = text.replace(" ", "").replace("-", "")
        if not re.fullmatch(r"\+?\d{8,15}", phone):
            buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_reg_phone")]]
            user_phone = user["phone"] if user and user["phone"] else ""
            if user_phone:
                buttons.append([InlineKeyboardButton(f"ثبت شماره من: {user_phone}", callback_data="use_my_reg_phone")])
            await update.message.reply_text(
                "شماره موبایل معتبر وارد کن (فقط رقم، ۸ تا ۱۵ رقم) یا «مایل نیستم» را بزن.",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
            return
        context.user_data["reg_phone"] = phone
        context.user_data["flow"] = "register_phone_visibility"
        await update.message.reply_text(
            "نحوه نمایش شماره تماس را انتخاب کنید:",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🌐 عمومی", callback_data="privacy:phone:1"),
                InlineKeyboardButton("🔒 مخفی", callback_data="privacy:phone:0"),
            ]]),
        )
        return

    if flow == "register_telegram":
        username = text[:64].strip()
        if username.lower() in ("ندارم", "ندارم.", "none", "-"):
            username = update.effective_user.username or ""
        if username and not username.startswith("@"):
            username = "@" + username
        context.user_data["reg_telegram"] = username
        context.user_data["flow"] = "register_telegram_visibility"
        await update.message.reply_text(
            "آیدی تلگرامت در پروفایل برای دیگران چگونه نمایش داده شود؟",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🌐 عمومی", callback_data="privacy:telegram:1"),
                InlineKeyboardButton("🔒 مخفی", callback_data="privacy:telegram:0"),
            ]]),
        )
        return

    if flow == "register_resume":
        d = context.user_data
        d["reg_resume"] = text[:2000]
        save_profile(
            uid,
            d.get("reg_name", ""),
            d.get("reg_country", ""),
            d.get("reg_city", ""),
            d.get("reg_category", "عمومی"),
            d.get("reg_specialties", []),
            d.get("reg_phone", ""),
            d.get("reg_telegram", ""),
            d.get("reg_resume", ""),
            d.get("reg_phone_public", True),
            d.get("reg_telegram_public", True),
            d.get("reg_role", "worker")
        )
        context.user_data.clear()
        await update.message.reply_text(
            "🎉 رزومه‌ات با موفقیت ثبت شد!\n"
            "از بخش «پروفایل من» می‌توانی اطلاعاتت را ببینی و بعداً عکس پروفایل و نمونه‌کارهایت را اضافه کنی.",
            reply_markup=main_keyboard(tg_uid),
        )
        return

    # ==========================================
    # ۳. ویرایش پروفایل
    # ==========================================
    if flow and flow.startswith("edit_"):
        field_map = {
            "edit_name": ("name", "نام و نام خانوادگی"),
            "edit_phone": ("phone", "شماره تلفن"),
            "edit_telegram": ("telegram_username", "آیدی تلگرام"),
            "edit_resume": ("resume", "توضیحات و سوابق کاری"),
        }
        if flow in field_map:
            column, label = field_map[flow]
            value = text[:2000 if column == "resume" else 120]
            if column == "telegram_username":
                if value.lower() in ("ندارم", "-", "none"):
                    value = ""
                elif value and not value.startswith("@"):
                    value = "@" + value
            if column == "phone" and not re.fullmatch(r"\+?\d{8,15}", value):
                await update.message.reply_text("شماره تلفن معتبر وارد کن (فقط رقم، ۸ تا ۱۵ رقم).")
                return
            with db_conn() as db:
                db.execute(f"UPDATE users SET {column}=? WHERE id=?", (value, uid))
            context.user_data.pop("flow", None)
            await update.message.reply_text(f"✅ {label} به‌روزرسانی شد.")
            await show_edit_menu(update.message)
            return

    if flow == "edit_city_search":
        matches = catalog_matches("cities", user["country"], "", text)
        if text not in matches:
            matches.insert(0, text)
        context.user_data["last_choices"] = matches
        await update.message.reply_text(
            "شهر مورد نظر را انتخاب کنید:",
            reply_markup=choices_keyboard("editcity", matches),
        )
        return

    if flow == "edit_specialty_search":
        matches = catalog_matches("specialties", "", user["category"] or "عمومی", text)
        if text not in matches:
            matches.insert(0, text)
        context.user_data["last_choices"] = matches
        await update.message.reply_text(
            "تخصص مورد نظر را انتخاب کنید (گزینه اول همان متن تایپ‌شده شماست):",
            reply_markup=choices_keyboard("editspecialty", matches),
        )
        return

    if flow == "edit_sample_caption":
        sample_id = context.user_data.pop("edit_sample_id", None)
        if sample_id:
            with db_conn() as db:
                db.execute(
                    "UPDATE portfolio SET caption=? WHERE id=? AND user_id=?",
                    (text[:300], sample_id, uid),
                )
        context.user_data.pop("flow", None)
        await update.message.reply_text(
            "✅ توضیحات نمونه‌کار ویرایش شد.",
            reply_markup=profile_edit_keyboard(),
        )
        return

        # ---------- ویرایش آگهی کاربر ----------
    if flow == "user_edit_ad_title":
        ad_id = context.user_data.get("edit_ad_id")
        if ad_id:
            with db_conn() as db:
                db.execute("UPDATE ads SET title=? WHERE id=? AND user_id=?", (text[:100], ad_id, uid))
        context.user_data.pop("flow", None)
        context.user_data.pop("edit_ad_id", None)
        await update.message.reply_text("✅ عنوان آگهی به‌روزرسانی شد.", reply_markup=profile_edit_keyboard())
        return
    
    if flow == "user_edit_ad_desc":
        ad_id = context.user_data.get("edit_ad_id")
        if ad_id:
            with db_conn() as db:
                db.execute("UPDATE ads SET description=? WHERE id=? AND user_id=?", (text[:2000], ad_id, uid))
        context.user_data.pop("flow", None)
        context.user_data.pop("edit_ad_id", None)
        await update.message.reply_text("✅ توضیحات آگهی به‌روزرسانی شد.", reply_markup=profile_edit_keyboard())
        return

    if flow == "user_edit_ad_price":
        ad_id = context.user_data.get("edit_ad_id")
        if ad_id:
            with db_conn() as db:
                db.execute("UPDATE ads SET price=? WHERE id=? AND user_id=?", (text[:50], ad_id, uid))
        context.user_data.pop("flow", None)
        context.user_data.pop("edit_ad_id", None)
        await update.message.reply_text("✅ قیمت آگهی به‌روزرسانی شد.", reply_markup=profile_edit_keyboard())
        return

    if flow == "user_edit_ad_city":
        ad_id = context.user_data.get("edit_ad_id")
        if ad_id:
            with db_conn() as db:
                db.execute("UPDATE ads SET city=? WHERE id=? AND user_id=?", (text[:80], ad_id, uid))
        context.user_data.pop("flow", None)
        context.user_data.pop("edit_ad_id", None)
        await update.message.reply_text("✅ شهر آگهی به‌روزرسانی شد.", reply_markup=profile_edit_keyboard())
        return

    if flow == "user_edit_ad_neighborhood":
        ad_id = context.user_data.get("edit_ad_id")
        if ad_id:
            with db_conn() as db:
                db.execute("UPDATE ads SET neighborhood=? WHERE id=? AND user_id=?", (text[:50], ad_id, uid))
        context.user_data.pop("flow", None)
        context.user_data.pop("edit_ad_id", None)
        await update.message.reply_text("✅ محله آگهی به‌روزرسانی شد.", reply_markup=profile_edit_keyboard())
        return

    if flow == "user_edit_ad_phone":
        ad_id = context.user_data.get("edit_ad_id")
        phone = text.replace(" ", "").replace("-", "")
        if not re.fullmatch(r"\+?\d{8,15}", phone):
            await update.message.reply_text("شماره معتبر وارد کن (فقط رقم، ۸ تا ۱۵ رقم).")
            return
        if ad_id:
            with db_conn() as db:
                db.execute("UPDATE ads SET contact_phone=? WHERE id=? AND user_id=?", (phone, ad_id, uid))
        context.user_data.pop("flow", None)
        context.user_data.pop("edit_ad_id", None)
        await update.message.reply_text("✅ شماره تماس به‌روزرسانی شد.", reply_markup=profile_edit_keyboard())
        return

    if flow == "user_edit_ad_telegram":
        ad_id = context.user_data.get("edit_ad_id")
        username = text[:64].strip()
        if username.lower() in ("ندارم", "-", "none", "مایل نیستم"):
            username = ""
        elif username and not username.startswith("@"):
            username = "@" + username
        if ad_id:
            with db_conn() as db:
                db.execute("UPDATE ads SET contact_telegram=? WHERE id=? AND user_id=?", (username, ad_id, uid))
        context.user_data.pop("flow", None)
        context.user_data.pop("edit_ad_id", None)
        await update.message.reply_text("✅ آیدی تلگرام به‌روزرسانی شد.", reply_markup=profile_edit_keyboard())
        return    

        # ==========================================
    # ۴. ثبت آگهی (دیوار)
    # ==========================================
        # ---------- آگهی استخدام از مسیر دیوار ----------
    if flow == "ad_job_title":
        context.user_data["job_title"] = text[:120]
        context.user_data["flow"] = "ad_job_description"
        await update.message.reply_text(
            "۲_ شرح کار و شرایط موردنیاز را بنویسید:"
        )
        return

    if flow == "ad_job_description":
        context.user_data["job_description"] = text[:2000]
        context.user_data["flow"] = "ad_job_specialty"
        await update.message.reply_text(
            "۳_ تخصص مورد نیاز را دقیق بنویسید (مثلاً جوشکار آرگون):"
        )
        return

    if flow == "ad_job_specialty":
        query = text[:80]
        matches = catalog_matches("specialties", "", "عمومی", query)
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        context.user_data["flow"] = "ad_job_specialty_search"
        await update.message.reply_text(
            "لطفاً تخصص دقیق را از فهرست زیر انتخاب کنید:",
            reply_markup=choices_keyboard("jobspec", matches),
        )
        return

    if flow == "job_specialty_search":
        query = text[:80]
        context.user_data["job_specialty"] = query
        context.user_data["flow"] = "job_city"
        await update.message.reply_text(
            f"تخصص «{query}» ثبت شد.\n\n۴_ آگهی برای کدام شهر است؟ (نام شهر را تایپ کنید)"
        )
        await request_catalog_addition(context, uid, "specialty", query, category="عمومی")
        return

    if flow == "ad_job_city":
        query = text[:80]
        matches = (
            catalog_matches("cities", "ایران", "", query)
            + catalog_matches("cities", "افغانستان", "", query)
        )
        seen = set()
        matches = [m for m in matches if not (m in seen or seen.add(m))]
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        context.user_data["flow"] = "ad_job_city_search"
        await update.message.reply_text(
            "لطفاً شهر مورد نظر را انتخاب کنید:",
            reply_markup=choices_keyboard("jobcity", matches),
        )
        return

    if flow == "ad_job_city_search":
        query = text[:80]
        context.user_data["job_city"] = query
        context.user_data["flow"] = "ad_job_count"
        await update.message.reply_text(
            f"شهر «{query}» ثبت شد.\n\n۵_ چند نفر نیروی کار نیاز داری؟ فقط عدد بنویسید:"
        )
        await request_catalog_addition(context, uid, "city", query)
        return

    if flow == "ad_job_count":
        try:
            count = int(text)
            if not 1 <= count <= 1000:
                raise ValueError
        except ValueError:
            await update.message.reply_text("لطفاً یک عدد بین ۱ تا ۱۰۰۰ وارد کن.")
            return
        context.user_data["job_count"] = count
        context.user_data["flow"] = "ad_job_cooperation"
        await update.message.reply_text("۶_ نوع همکاری چیست؟ روزمزد، پروژه‌ای یا دائمی؟")
        return

    if flow == "ad_job_cooperation":
        context.user_data["job_cooperation"] = text[:50]
        context.user_data["flow"] = "ad_job_wage"
        await update.message.reply_text("۷_ دستمزد چقدر است؟ (مثلاً توافقی یا روزی ۱ میلیون)")
        return

    if flow == "ad_job_wage":
        context.user_data["job_wage"] = text[:100]
        context.user_data["flow"] = "ad_job_contact"
        user_phone = user["phone"] if user and user["phone"] else ""
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_job_contact")]]
        if user_phone:
            buttons.append([InlineKeyboardButton(
                f"ثبت شماره من: {user_phone}", callback_data="use_my_phone")])
        await update.message.reply_text(
            "شماره تماس خود را بنویسید (اختیاری):",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    if flow == "ad_title":
        context.user_data["ad_title"] = text[:100]
        context.user_data["flow"] = "ad_description"
        await update.message.reply_text("توضیحات کامل آگهی را وارد کنید:")
        return

    if flow == "ad_description":
        context.user_data["ad_description"] = text[:2000]
        context.user_data["flow"] = "ad_price"
        await update.message.reply_text("قیمت را وارد کنید (یا بنویسید «توافقی»):")
        return

    if flow == "ad_price":
        context.user_data["ad_price"] = text[:50]
        context.user_data["flow"] = "ad_city"
        await update.message.reply_text("لطفاً نام شهر خود را بنویسید:")
        return

    if flow == "ad_neighborhood":
        neighborhood = text.strip()
        if len(neighborhood) > 20:
            await update.message.reply_text("❌ نام محله حداکثر ۲۰ کاراکتر باشد. دوباره بنویسید:")
            return
        context.user_data["ad_neighborhood"] = neighborhood
        context.user_data["flow"] = "ad_phone"
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_ad_phone")]]
        if user and user["phone"]:
            buttons.append([InlineKeyboardButton(f"ثبت شماره من: {user['phone']}", callback_data="use_my_ad_phone")])
        await update.message.reply_text(
            "شماره تماس خود را وارد کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    if flow in ("ad_city", "ad_city_confirm"):
        query = text[:80]
        matches = (
            catalog_matches("cities", "ایران", "", query)
            + catalog_matches("cities", "افغانستان", "", query)
        )
        seen = set()
        matches = [m for m in matches if not (m in seen or seen.add(m))]
        if query in matches:
            matches.remove(query)
        context.user_data["last_choices"] = matches
        context.user_data["flow"] = "ad_city_confirm"
        context.user_data["ad_city_manual"] = query
        keyboard = [[InlineKeyboardButton(f"{query}", callback_data="adcity_manual")]]
        for i, city in enumerate(matches):
            keyboard.append([InlineKeyboardButton(city, callback_data=f"pick:adcity:{i}")])
        await update.message.reply_text(
            "لطفاً شهر مورد نظر را انتخاب کنید:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return

    if flow == "ad_phone":
        phone = text.replace(" ", "").replace("-", "")
        if not re.fullmatch(r"\+?\d{8,15}", phone):
            await update.message.reply_text("شماره معتبر وارد کنید (فقط رقم، ۸ تا ۱۵ رقم).")
            return
        context.user_data["ad_phone"] = phone
        context.user_data["flow"] = "ad_telegram"
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_ad_telegram")]]
        if update.effective_user.username:
            buttons.append([InlineKeyboardButton(
                f"ثبت آیدی من: @{update.effective_user.username}",
                callback_data="use_my_ad_telegram",
            )])
        await update.message.reply_text(
            "آیدی تلگرام خود را وارد کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    if flow == "ad_telegram":
        username = text[:64].strip()
        if username.lower() in ("ندارم", "-", "none", "/skip", "مایل نیستم"):
            username = ""
        elif username and not username.startswith("@"):
            username = "@" + username
        context.user_data["ad_telegram"] = username
        context.user_data["flow"] = "ad_photo"
        await update.message.reply_text(
            "📷 لطفاً عکس آگهی خود را ارسال کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("رد کردن و ادامه", callback_data="ad_skip_photo")
            ]]),
        )
        return    

    # ==========================================
    # ۵. ثبت آگهی استخدام
    # ==========================================
    if flow == "job_title":
        context.user_data["job_title"] = text[:120]
        context.user_data["flow"] = "job_description"
        await update.message.reply_text(
            "۲_ شرح کار و شرایط موردنیاز را بنویسید:"
        )
        return

    if flow == "job_description":
        context.user_data["job_description"] = text[:2000]
        context.user_data["flow"] = "job_specialty"
        await update.message.reply_text("۳_ تخصص مورد نیاز را دقیق بنویسید (مثلاً جوشکار آرگون):")
        return

    if flow == "job_specialty":
        query = text[:80]
        matches = catalog_matches("specialties", "", "عمومی", query)
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        context.user_data["flow"] = "job_specialty_search"
        
        # 👇 اضافه شد: ارسال به ادمین اگر تخصص جدید باشد
        await request_catalog_addition(context, uid, "specialty", query, category="عمومی")
        
        await update.message.reply_text(
            "لطفاً تخصص دقیق را از فهرست زیر انتخاب کنید:",
            reply_markup=choices_keyboard("jobspec", matches),
        )
        return 
        
    if flow == "job_specialty":
        query = text[:80]
        matches = catalog_matches("specialties", "", "عمومی", query)
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        context.user_data["flow"] = "job_specialty_search"
        
        await request_catalog_addition(context, uid, "specialty", query, category="عمومی")
        
        await update.message.reply_text(
            "۳_ تخصص مورد نیاز را از فهرست زیر انتخاب کنید یا بنویسید:",
            reply_markup=choices_keyboard("jobspec", matches),
        )
        return

    if flow == "job_city":
        query = text[:80]
        matches = (
            catalog_matches("cities", "ایران", "", query)
            + catalog_matches("cities", "افغانستان", "", query)
        )
        seen = set()
        matches = [m for m in matches if not (m in seen or seen.add(m))]
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        context.user_data["flow"] = "job_city_search"
        
        await update.message.reply_text(
            "۴_ لطفاً شهر مورد نظر را انتخاب کنید:",
            reply_markup=choices_keyboard("jobcity", matches),
        )
        return

    if flow == "job_city_search":
        query = text[:80]
        context.user_data["job_city"] = query
        context.user_data["flow"] = "job_count"
        await update.message.reply_text(
            f"شهر «{query}» ثبت شد.\n\n۵_ چند نفر نیروی کار نیاز داری؟ فقط عدد بنویسید:"
        )
        await request_catalog_addition(context, uid, "city", query)
        return

    if flow == "job_count":
        try:
            count = int(text)
            if not 1 <= count <= 1000:
                raise ValueError
        except ValueError:
            await update.message.reply_text("لطفاً یک عدد بین ۱ تا ۱۰۰۰ وارد کن.")
            return
        context.user_data["job_count"] = count
        context.user_data["flow"] = "job_cooperation"
        await update.message.reply_text("۶_ نوع همکاری چیست؟ روزمزد، پروژه‌ای یا دائمی؟")
        return    

    if flow == "job_cooperation":
        context.user_data["job_cooperation"] = text[:50]
        context.user_data["flow"] = "job_wage"
        await update.message.reply_text("دستمزد چقدر است؟ (مثلاً توافقی یا روزی ۱ میلیون)")
        return

    if flow == "job_wage":
        context.user_data["job_wage"] = text[:100]
        context.user_data["flow"] = "job_contact"
        user_phone = user["phone"] if user and user["phone"] else ""
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_job_contact")]]
        if user_phone:
            buttons.append([InlineKeyboardButton(
                f"ثبت شماره من: {user_phone}", callback_data="use_my_phone")])
        await update.message.reply_text(
            "شماره تماس خود را بنویسید (اختیاری):",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    if flow == "job_contact":
        phone = text.replace(" ", "").replace("-", "")
        if not re.fullmatch(r"\+?\d{8,15}", phone):
            await update.message.reply_text("شماره معتبر وارد کن یا «مایل نیستم» را بزن.")
            return
        context.user_data["job_contact"] = phone
        context.user_data["flow"] = "job_telegram"
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_job_telegram")]]
        if update.effective_user.username:
            buttons.append([InlineKeyboardButton(
                f"ثبت آیدی من: @{update.effective_user.username}",
                callback_data="use_my_telegram")])
        else:
            buttons.append([InlineKeyboardButton(
                f"ثبت آیدی من (ID: {update.effective_user.id})",
                callback_data="use_my_telegram")])
        await update.message.reply_text(
            "آیدی تلگرام خود را وارد کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    if flow == "job_telegram":
        username = text[:64]
        if username.lower() in ("ندارم", "-", "none", "/skip", "مایل نیستم"):
            username = ""
        elif username and not username.startswith("@"):
            username = "@" + username
        context.user_data["job_telegram"] = username
        context.user_data["flow"] = "job_confirm"
        preview = _build_job_preview(context.user_data, username)
        await update.message.reply_text(
            preview, reply_markup=_job_confirm_keyboard(), parse_mode="HTML",
        )
        return

    # ==========================================
    # ۶. جستجوی شغل و کارگر
    # ==========================================
    if flow == "job_search_category":
        query = text[:80]
        matches = catalog_matches("specialties", "", "", query)
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        # 👇 اضافه کنید
        await request_catalog_addition(context, uid, "specialty", query, category="عمومی")
        if matches:
            context.user_data["flow"] = "job_search_specialty"
            await update.message.reply_text(
                "تخصص موردنظرت را انتخاب کن:",
                reply_markup=choices_keyboard("jobsearchspec", matches),
            )
        else:
            await update.message.reply_text("تخصصی با این نام پیدا نشد. لطفاً عبارت دیگری بنویسید:")
        return

    if flow == "job_search_specialty":
        query = text[:80]
        matches = catalog_matches("specialties", "", "", query)
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        # 👇 اضافه کنید
        await request_catalog_addition(context, uid, "specialty", query, category="عمومی")
        if matches:
            await update.message.reply_text(
                "تخصص موردنظرت را انتخاب کن",
                reply_markup=choices_keyboard("jobsearchspec", matches),
            )
        return

    if flow == "job_search_city":
        query = text[:80]
        matches = (
            catalog_matches("cities", "ایران", "", query)
            + catalog_matches("cities", "افغانستان", "", query)
        )
        seen = set()
        matches = [m for m in matches if not (m in seen or seen.add(m))]
        if query not in matches:
            matches.insert(0, query)
            await request_catalog_addition(context, uid, "city", query)
        if matches:
            context.user_data["last_choices"] = matches
            await update.message.reply_text(
                "شهر موردنظرت را انتخاب کن ",
                reply_markup=job_search_city_keyboard(matches),
            )
        return

    if flow == "worker_search_specialty":
        query = text[:80]
        context.user_data["worker_specialty"] = query
        matches = catalog_matches("specialties", "", "", query)
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        await request_catalog_addition(context, uid, "specialty", query, category="عمومی")
        await update.message.reply_text(
            "تخصص موردنظرت را انتخاب کن:",
            reply_markup=choices_keyboard("workerspec", matches),
        )
        return

    if flow == "worker_search_city":
        query = text[:80]
        matches = (
            catalog_matches("cities", "ایران", "", query)
            + catalog_matches("cities", "افغانستان", "", query)
        )
        seen = set()
        matches = [m for m in matches if not (m in seen or seen.add(m))]
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        context.user_data["worker_search_city"] = query
        await update.message.reply_text(
            "لطفاً شهر مورد نظر را انتخاب کنید:",
            reply_markup=worker_search_city_keyboard(matches, manual_query=query),
        )
        return
    
    if flow == "worker_search_city_confirm":
        query = text[:80]
        matches = (
            catalog_matches("cities", "ایران", "", query)
            + catalog_matches("cities", "افغانستان", "", query)
        )
        seen = set()
        matches = [m for m in matches if not (m in seen or seen.add(m))]
        if query not in matches:
            matches.insert(0, query)
        context.user_data["last_choices"] = matches
        context.user_data["worker_search_city"] = query
        context.user_data["flow"] = "worker_search_specialty"
        await update.message.reply_text(
            f"شهر «{query}» ثبت شد.\n\nحالا تخصص موردنظرت را بنویس یا از فهرست انتخاب کن:",
            reply_markup=choices_keyboard("workerspec", matches[:8]) if matches else None,
        )
        return

    # ==========================================
    # ۷. نمونه‌کار
    # ==========================================
    if flow == "portfolio_caption":
        context.user_data["portfolio_caption"] = text[:300]
        context.user_data["flow"] = "portfolio_photo"
        await update.message.reply_text("حالا عکس نمونه‌کارت را ارسال کن:")
        return

    # ==========================================
    # پیش‌فرض
    # ==========================================
    await update.message.reply_text(
        "از منوی اصلی یکی از گزینه‌ها را انتخاب کن.",
        reply_markup=main_keyboard(tg_uid),
    )


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    flow = context.user_data.get("flow")
    
    # فقط اگر در یکی از این مراحل باشیم، عکس را پردازش کن
    if flow not in ("profile_photo", "portfolio_photo", "ad_photo"):
        return
        
    photo_id = update.message.photo[-1].file_id
    user = get_or_create_user(PLATFORM, update.effective_user.id)
    uid = user["id"]

    # ---------- ۱. عکس پروفایل ----------
    if flow == "profile_photo":
        with db_conn() as db:
            db.execute(
                "DELETE FROM portfolio WHERE user_id=? AND caption='__profile_photo__'",
                (uid,),
            )
            db.execute(
                "INSERT INTO portfolio(user_id,file_id,caption) VALUES(?,?,?)",
                (uid, photo_id, "__profile_photo__"),
            )
        context.user_data.pop("flow", None)
        await update.message.reply_text(
    "✅ عکس پروفایلت ثبت شد.",
    reply_markup=main_keyboard(update.effective_user.id),
)

        return

    # ---------- ۲. عکس نمونه‌کار ----------
    if flow == "portfolio_photo":
        caption = context.user_data.pop("portfolio_caption", "نمونه‌کار")
        with db_conn() as db:
            db.execute(
                "INSERT INTO portfolio(user_id,file_id,caption) VALUES(?,?,?)",
                (uid, photo_id, caption),
            )
        context.user_data.pop("flow", None)
        await update.message.reply_text(
    "✅ نمونه‌کارت ثبت شد.",
    reply_markup=main_keyboard(update.effective_user.id),
)

        return

    # ---------- ۳. عکس آگهی (دیوار) ----------
    if flow == "ad_photo":
        ad_photos = context.user_data.get("ad_photos", [])
        if len(ad_photos) >= 4:
            return await update.message.reply_text("شما حداکثر ۴ عکس مجاز را اضافه کرده‌اید.")
            
        ad_photos.append(photo_id)
        context.user_data["ad_photos"] = ad_photos
        
        if len(ad_photos) < 4:
            await update.message.reply_text(
                f"✅ عکس ثبت شد. ({len(ad_photos)} از ۴)\n\nلطفاً عکس بعدی را ارسال کنید یا دکمه «رد کردن» را بزنید:",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("رد کردن و ادامه", callback_data="ad_skip_photo")
                ]])
            )
        else:
            context.user_data["flow"] = "ad_confirm"
            preview = _ad_preview(context.user_data)
            keyboard = [
                [InlineKeyboardButton("✅ تأیید و ثبت آگهی", callback_data="confirm_ad")],
                [InlineKeyboardButton("❌ لغو", callback_data="cancel_flow")],
            ]
            await update.message.reply_text(
                f"✅ ۴ عکس با موفقیت ثبت شد.\n\n" + preview,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode=None
            )
        return
    # ============================================================
# قسمت ۴: تابع callbacks و main
# ============================================================

async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    data = q.data
    tg_uid = q.from_user.id
    logger.info("=== callback received: data=%s from %s", data, tg_uid)
    user = get_or_create_user(PLATFORM, tg_uid)
    uid = user["id"]

    if data == "ignore":
        return

        # ---------- منوی اصلی ----------
    if data == "main_menu":
        context.user_data.clear()
        await q.message.reply_text(
            "منوی اصلی:",
            reply_markup=main_keyboard(tg_uid),
        )
        return

    if data == "new_ad":
        context.user_data.clear()
        context.user_data["flow"] = "ad_category"
        await q.message.reply_text(
            "دسته‌بندی آگهی را انتخاب کنید:",
            reply_markup=ad_category_keyboard(),
        )
        return

    if data == "search_ads":
        context.user_data.clear()
        context.user_data["flow"] = "ad_search_city"
        await q.message.reply_text(
            "نام شهر را وارد کنید یا انتخاب کنید:"
        )
        return

    if data == "browse_jobs":
        context.user_data.clear()
        context.user_data["flow"] = "job_search_category"
        await q.message.reply_text(
            "تخصص موردنظر برای جستجوی کار را وارد کنید:"
        )
        return

    if data == "search_workers":
        context.user_data.clear()
        context.user_data["flow"] = "worker_search_specialty"
        await q.message.reply_text(
            "تخصص نیروی کار موردنظر را وارد کنید:"
        )
        return

    if data == "new_job":
        context.user_data.clear()
        context.user_data["flow"] = "job_title"
        await q.message.reply_text(
            "۱_ عنوان شغلی را بنویسید:"
        )
        return

    if data == "my_profile":
        await send_profile(q.message, uid, owner_view=True)
        return    

        # ---------- انتخاب شهر از لیست (ثبت آگهی) ----------
    if data.startswith("pick:adcity:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        chosen_city = values[idx]
        context.user_data["ad_city"] = chosen_city
        context.user_data["flow"] = "ad_neighborhood"
        await q.message.reply_text(
            f"شهر «{chosen_city}» انتخاب شد.\n\nنام محله را وارد کنید (یا بنویسید «ندارد»):"
        )
        return
    
    if data.startswith("view_ad_photos:"):
        logger.info("view_ad_photos called with data=%s", data)
        ad_id = int(data.split(":")[1])
        with db_conn() as db:
            ad = db.execute(
                "SELECT a.*, u.name as user_name FROM ads a "
                "LEFT JOIN users u ON a.user_id=u.id WHERE a.id=?",
                (ad_id,),
            ).fetchone()
            photos = db.execute(
                "SELECT file_id FROM ad_photos WHERE ad_id=? ORDER BY position",
                (ad_id,),
            ).fetchall()
        if not ad:
            return await q.message.reply_text("آگهی پیدا نشد.")

        date_fa = _to_jalali(ad['created_at'])
        location = ad['city'] + (f" - {ad['neighborhood']}" if ad['neighborhood'] else "")

        # --- caption کوتاه برای عکس (حداکثر ۱۰۲۴ کاراکتر) ---
        short_caption = (
            f"📢 آگهی #{ad['id']}\n"
            f"📝 {ad['title']}\n"
            f"📂 {ad['category']} → {ad['subcategory']}\n"
            f"💰 {ad['price']} | 📍 {location}"
        )
        if len(short_caption) > 1000:
            short_caption = short_caption[:1000] + "…"

        # --- متن کامل برای پیام متنی ---
        full_text = (
            f"📢 آگهی #{ad['id']}\n"
            f"📝 عنوان: {ad['title']}\n"
            f"📄 توضیحات: {ad['description']}\n"
            f"📂 دسته: {ad['category']} → {ad['subcategory']}\n"
            f"💰 قیمت: {ad['price']}\n"
            f"📍 شهر: {location}\n"
            f"📞 تماس: {ad['contact_phone'] or '—'}\n"
            f"✈️ تلگرام: {ad['contact_telegram'] or '—'}\n"
            f"📅 تاریخ ثبت: {date_fa}"
        )
        if len(full_text) > 4000:
            full_text = full_text[:4000] + "\n…"

        photo_ids = [p["file_id"] for p in photos]

        if not photo_ids:
            await q.message.reply_text(full_text + "\n\n📷 این آگهی عکسی ندارد.")
            return

        # ارسال عکس‌ها به‌صورت آلبوم؛ لمس هر عکس آن را جداگانه بزرگ می‌کند.
        try:
            if len(photo_ids) == 1:
                await q.message.reply_photo(photo=photo_ids[0])
            else:
                # تلگرام در هر آلبوم حداکثر ۱۰ عکس می‌پذیرد.
                for start in range(0, len(photo_ids), 10):
                    photo_chunk = photo_ids[start:start + 10]
                    if len(photo_chunk) == 1:
                        await q.message.reply_photo(photo=photo_chunk[0])
                    else:
                        media = [InputMediaPhoto(media=pid) for pid in photo_chunk]
                        await q.message.reply_media_group(media=media)
        except Exception as e:
            logger.error("send ad photo album failed: %s", e)
            # fallback: ارسال عکس‌ها به‌صورت جداگانه
            for pid in photo_ids:
                try:
                    await q.message.reply_photo(photo=pid)
                except Exception as fallback_error:
                    logger.error("fallback reply_photo failed: %s", fallback_error)
                    break

        # ارسال متن کامل (تا کاربر جزئیات کامل را ببیند)
        try:
            await q.message.reply_text(full_text)
        except Exception as e:
            logger.error("send full text failed: %s", e)

        return
            # ---------- رد کردن عکس آگهی و رفتن به پیش‌نمایش ----------
    if data == "ad_skip_photo":
        context.user_data["flow"] = "ad_confirm"
        preview = _ad_preview(context.user_data)
        keyboard = [
            [InlineKeyboardButton("✅ تأیید و ثبت آگهی", callback_data="confirm_ad")],
            [InlineKeyboardButton("❌ لغو", callback_data="cancel_flow")],
        ]
        await q.message.reply_text(
            preview,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=None,
        )
        return

    # ---------- دکمه "افزودن عکس بیشتر" (در صورت وجود) ----------
    if data == "ad_add_photo":
        context.user_data["flow"] = "ad_photo"
        await q.message.reply_text(
            "📷 لطفاً عکس آگهی را ارسال کنید (حداکثر ۴ عکس):",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("رد کردن و ادامه", callback_data="ad_skip_photo")
            ]]),
        )
        return

    # ---------- تأیید نهایی آگهی ----------
    if data == "confirm_ad":
        d = context.user_data
        ad_title = d.get("ad_title", "")
        ad_description = d.get("ad_description", "")
        ad_price = d.get("ad_price", "")
        ad_city = d.get("ad_city", "")
        ad_neighborhood = d.get("ad_neighborhood", "")
        ad_category = d.get("ad_category", "")
        ad_subcategory = d.get("ad_subcategory", "")
        ad_phone = d.get("ad_phone", "")
        ad_telegram = d.get("ad_telegram", "")
        ad_photos = d.get("ad_photos", [])

        if not ad_title or not ad_description or not ad_city:
            await q.message.reply_text("❌ اطلاعات آگهی ناقص است. لطفاً دوباره تلاش کنید.")
            return

        with db_conn() as db:
            cur = db.execute(
                "INSERT INTO ads(user_id, category, subcategory, title, description, "
                "price, city, neighborhood, contact_phone, contact_telegram, status) "
                "VALUES(?,?,?,?,?,?,?,?,?,?, 'pending')",
                (uid, ad_category, ad_subcategory, ad_title, ad_description,
                 ad_price, ad_city, ad_neighborhood, ad_phone, ad_telegram),
            )
            ad_id = cur.lastrowid
            for pos, file_id in enumerate(ad_photos, start=1):
                db.execute(
                    "INSERT INTO ad_photos(ad_id, file_id, position) VALUES(?,?,?)",
                    (ad_id, file_id, pos),
                )

        # اطلاع به ادمین
        try:
            admin_kb = InlineKeyboardMarkup([[
                InlineKeyboardButton("👁 بررسی آگهی", callback_data=f"admin_view_ad:{ad_id}")
            ]])
            await context.bot.send_message(
                ADMIN_ID,
                f"📢 آگهی جدید در انتظار تأیید:\n#{ad_id} — {ad_title}",
                reply_markup=admin_kb,
            )
        except Exception:
            pass

        context.user_data.clear()
        await q.message.reply_text(
            "✅ آگهی شما ثبت شد و پس از تأیید اپراتور منتشر می‌شود.",
            reply_markup=main_keyboard(tg_uid),
        )
        return

    # ---------- لغو جریان ----------
    if data == "cancel_flow":
        context.user_data.clear()
        await q.message.reply_text(
            "❌ عملیات لغو شد.",
            reply_markup=main_keyboard(tg_uid),
        )
        return    

    # ---------- انتخاب شهر دستی (ثبت آگهی) ----------
    if data == "adcity_manual":
        chosen_city = context.user_data.get("ad_city_manual", "").strip()
        if not chosen_city:
            return await q.message.reply_text("شهر نامعتبر است؛ دوباره تلاش کن.")
        # ارسال درخواست ثبت شهر جدید به ادمین (در صورت نبودن در کاتالوگ)
        await request_catalog_addition(context, uid, "city", chosen_city)
        context.user_data["ad_city"] = chosen_city
        context.user_data["flow"] = "ad_neighborhood"
        await q.message.reply_text(
            f"شهر «{chosen_city}» ثبت شد.\n\nنام محله را وارد کنید (یا بنویسید «ندارد»):"
        )
        return        

    if data.startswith("admin_user_ads:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        target_uid = int(data.split(":")[1])
        with db_conn() as db:
            ads = db.execute(
                "SELECT a.*, "
                "(SELECT COUNT(*) FROM ad_photos p WHERE p.ad_id=a.id) as photos_count "
                "FROM ads a WHERE a.user_id=? ORDER BY a.id DESC",
                (target_uid,),
            ).fetchall()
        if not ads:
            await q.message.reply_text("این کاربر آگهی ندارد.")
            return
        for ad in ads:
            location = ad['city'] + (f" - {ad['neighborhood']}" if ad['neighborhood'] else "")
            text = (
                f"📢 آگهی #{ad['id']} — وضعیت: {ad['status']}\n"
                f"📝 {ad['title']}\n"
                f"📂 {ad['category']} → {ad['subcategory']}\n"
                f"💰 {ad['price']} | 📍 {location}\n"
                f"📄 {ad['description']}\n"
                f"📞 {ad['contact_phone'] or '—'} | ✈️ {ad['contact_telegram'] or '—'}\n"
                f"📷 تعداد عکس: {ad['photos_count']}"
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("🖼 تصاویر", callback_data=f"view_ad_photos:{ad['id']}"),
                 InlineKeyboardButton("🗑 حذف", callback_data=f"admin_delete_ad:{ad['id']}")],
            ])
            await q.message.reply_text(text, reply_markup=kb)
        return

    if data.startswith("admin_view_ad:"):
        logger.info("=== admin_view_ad called: data=%s", data)
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        ad_id = int(data.split(":")[1])
        with db_conn() as db:
            ad = db.execute(
                "SELECT a.*, u.name as user_name, "
                "(SELECT COUNT(*) FROM ad_photos p WHERE p.ad_id=a.id) as photos_count "
                "FROM ads a LEFT JOIN users u ON a.user_id=u.id WHERE a.id=?",
                (ad_id,),
            ).fetchone()
        if not ad:
            return await q.message.reply_text("آگهی پیدا نشد.")
        location = ad['city'] + (f" - {ad['neighborhood']}" if ad['neighborhood'] else "")
        text = (
            f"📢 آگهی #{ad['id']}\n"
            f"👤 ثبت‌کننده: {ad['user_name'] or '—'}\n"
            f"📂 {ad['category']} → {ad['subcategory']}\n"
            f"📝 عنوان: {ad['title']}\n"
            f"📄 توضیحات: {ad['description']}\n"
            f"📍 {location}\n"
            f"💰 {ad['price']}\n"
            f"📞 {ad['contact_phone'] or '—'} | ✈️ {ad['contact_telegram'] or '—'}\n"
            f"📷 تعداد عکس: {ad['photos_count']}\n"
            f"🗓 {_to_jalali(ad['created_at'])}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🖼 تصاویر", callback_data=f"view_ad_photos:{ad['id']}"),
             InlineKeyboardButton("✅ تأیید", callback_data=f"admin_approve_ad:{ad['id']}")],
            [InlineKeyboardButton("❌ رد", callback_data=f"admin_reject_ad:{ad['id']}"),
             InlineKeyboardButton("🗑 حذف کامل", callback_data=f"admin_delete_ad:{ad['id']}")],
        ])
        await q.message.reply_text(text, reply_markup=kb)
        return    

        # ---------- انتخاب دسته‌بندی آگهی ----------
    if data.startswith("adcat:"):
        idx = int(data.split(":")[1])
        if idx < 0 or idx >= len(AD_CATEGORIES):
            return await q.message.reply_text("دسته‌بندی نامعتبر است.")
        category = AD_CATEGORIES[idx]
        context.user_data["ad_category"] = category
        context.user_data["flow"] = "ad_subcategory"
        await q.message.reply_text(
            f"دسته «{category}» انتخاب شد.\n\nزیردسته را انتخاب کنید:",
            reply_markup=ad_subcategory_keyboard(category),
        )
        return

    # ---------- انتخاب زیردسته آگهی ----------
    if data.startswith("adsub:"):
        idx = int(data.split(":")[1])
        category = context.user_data.get("ad_category", "")
        subcats = AD_SUBCATEGORIES.get(category, [])
        if idx < 0 or idx >= len(subcats):
            return await q.message.reply_text("زیردسته نامعتبر است.")
        subcategory = subcats[idx]
        context.user_data["ad_subcategory"] = subcategory
        context.user_data["flow"] = "ad_title"
        await q.message.reply_text(
            f"زیردسته «{subcategory}» انتخاب شد.\n\nعنوان آگهی را وارد کنید:"
        )
        return

    if data == "use_my_ad_telegram":
        username = f"@{q.from_user.username}" if q.from_user.username else ""
        context.user_data["ad_telegram"] = username
        context.user_data["flow"] = "ad_photo"
        await q.message.reply_text(
            "📷 لطفاً عکس آگهی خود را ارسال کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("رد کردن و ادامه", callback_data="ad_skip_photo")
            ]]),
        )
        return

    if data == "skip_ad_telegram":
        context.user_data["ad_telegram"] = ""
        context.user_data["flow"] = "ad_photo"
        await q.message.reply_text(
            "📷 لطفاً عکس آگهی خود را ارسال کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("رد کردن و ادامه", callback_data="ad_skip_photo")
            ]]),
        )
        return    

        # ---------- ثبت شماره تماس پیش‌فرض کاربر برای آگهی ----------
    if data == "use_my_ad_phone":
        phone = user["phone"] if user and user["phone"] else ""
        if not phone:
            return await q.message.reply_text("شماره‌ای در پروفایل شما ثبت نشده است.")
        context.user_data["ad_phone"] = phone
        context.user_data["flow"] = "ad_telegram"
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_ad_telegram")]]
        if q.from_user.username:
            buttons.append([InlineKeyboardButton(
                f"ثبت آیدی من: @{q.from_user.username}",
                callback_data="use_my_ad_telegram",
            )])
        await q.message.reply_text(
            "شماره تماس ثبت شد.\n\nآیدی تلگرام خود را وارد کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    # ---------- رد کردن شماره تماس در آگهی ----------
    if data == "skip_ad_phone":
        context.user_data["ad_phone"] = ""
        context.user_data["flow"] = "ad_telegram"
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_ad_telegram")]]
        if q.from_user.username:
            buttons.append([InlineKeyboardButton(
                f"ثبت آیدی من: @{q.from_user.username}",
                callback_data="use_my_ad_telegram",
            )])
        await q.message.reply_text(
            "شماره تماس ثبت نشد.\n\nآیدی تلگرام خود را وارد کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return    

    # ---------- بازگشت به دسته‌بندی‌ها ----------
    if data == "back_to_ad_categories":
        context.user_data["flow"] = "ad_category"
        await q.message.reply_text(
            "دسته‌بندی آگهی را انتخاب کنید:",
            reply_markup=ad_category_keyboard(),
        )
        return

    if data.startswith("admin_user_portfolio:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        target_uid = int(data.split(":")[1])
        with db_conn() as db:
            samples = db.execute(
                "SELECT id, file_id, caption FROM portfolio "
                "WHERE user_id=? AND caption!='__profile_photo__' ORDER BY id DESC",
                (target_uid,),
            ).fetchall()
        if not samples:
            await q.message.reply_text("این کاربر نمونه‌کار ندارد.")
            return
        for s in samples:
            kb = InlineKeyboardMarkup([[
                InlineKeyboardButton("🗑 حذف نمونه‌کار", callback_data=f"admin_delete_portfolio:{s['id']}")
            ]])
            try:
                await q.message.reply_photo(
                    photo=s["file_id"],
                    caption=s["caption"] or "نمونه‌کار",
                    reply_markup=kb,
                )
            except Exception:
                await q.message.reply_text(
                    f"نمونه‌کار #{s['id']} (عکس قابل نمایش نیست)",
                    reply_markup=kb,
                )
        return

    if data.startswith("admin_delete_portfolio:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        pid = int(data.split(":")[1])
        with db_conn() as db:
            db.execute("DELETE FROM portfolio WHERE id=?", (pid,))
        await q.message.reply_text(f"🗑 نمونه‌کار #{pid} حذف شد.")
        return    

    if data.startswith("user_delete_ad:"):
        ad_id = int(data.split(":")[1])
        with db_conn() as db:
            ad = db.execute("SELECT id FROM ads WHERE id=? AND user_id=?", (ad_id, uid)).fetchone()
            if not ad:
                return await q.message.reply_text("❌ آگهی پیدا نشد یا متعلق به شما نیست.")
            db.execute("DELETE FROM ad_photos WHERE ad_id=?", (ad_id,))
            db.execute("DELETE FROM ads WHERE id=?", (ad_id,))
        await q.message.reply_text(f"🗑 آگهی #{ad_id} با موفقیت حذف شد.")
        return    

    if data.startswith("user_ad_photos:"):
        ad_id = int(data.split(":")[1])
        with db_conn() as db:
            ad = db.execute("SELECT * FROM ads WHERE id=? AND user_id=?", (ad_id, uid)).fetchone()
            if not ad:
                return await q.message.reply_text("❌ آگهی پیدا نشد.")
            photos = db.execute(
                "SELECT file_id FROM ad_photos WHERE ad_id=? ORDER BY position", (ad_id,)
            ).fetchall()
        if not photos:
            await q.message.reply_text("این آگهی عکسی ندارد.")
            return
        photo_ids = [p["file_id"] for p in photos]
        if len(photo_ids) == 1:
            await q.message.reply_photo(photo=photo_ids[0], caption=f"📷 تصاویر آگهی #{ad_id}")
        else:
            from telegram import InputMediaPhoto
            media_group = [InputMediaPhoto(media=pid) for pid in photo_ids]
            await q.message.reply_media_group(media=media_group)
        return    

    if data.startswith("admin_view_user:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        target_uid = int(data.split(":")[1])
        with db_conn() as db:
            user = db.execute("SELECT * FROM users WHERE id=?", (target_uid,)).fetchone()
            specs = [r["title"] for r in db.execute(
                "SELECT title FROM specialties WHERE user_id=? ORDER BY position", (target_uid,)
            ).fetchall()]
            profile_photo = db.execute(
                "SELECT file_id FROM portfolio WHERE user_id=? AND caption='__profile_photo__' ORDER BY id DESC LIMIT 1",
                (target_uid,),
            ).fetchone()
        if not user:
            return await q.message.reply_text("کاربر پیدا نشد.")
        text = (
            f"👤 پروفایل کاربر #{user['id']}\n\n"
            f"📝 نام: {user['name'] or '—'}\n"
            f"🌍 کشور: {user['country'] or '—'}\n"
            f"📍 شهر: {user['city'] or '—'}\n"
            f"🧰 دسته: {user['category'] or '—'}\n"
            f"💼 تخصص‌ها: {'، '.join(specs) if specs else '—'}\n"
            f"📞 شماره: {user['phone'] or '—'}\n"
            f"✈️ تلگرام: {user['telegram_username'] or '—'}\n"
            f"📄 رزومه: {user['resume'] or '—'}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🖼 نمونه‌کارها", callback_data=f"admin_user_portfolio:{target_uid}"),
             InlineKeyboardButton("📢 آگهی‌ها", callback_data=f"admin_user_ads:{target_uid}")],
            [InlineKeyboardButton("✉️ پیام به کاربر", callback_data=f"admin_msg_user:{target_uid}")],
        ])
        if profile_photo:
            await q.message.reply_photo(photo=profile_photo["file_id"], caption=text, reply_markup=kb)
        else:
            await q.message.reply_text(text, reply_markup=kb)
        return 

    if data.startswith("show_profile_admin:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        target_uid = int(data.split(":")[1])
        with db_conn() as db:
            user = db.execute("SELECT * FROM users WHERE id=?", (target_uid,)).fetchone()
            specs = [r["title"] for r in db.execute(
                "SELECT title FROM specialties WHERE user_id=? ORDER BY position", (target_uid,)
            ).fetchall()]
            profile_photo = db.execute(
                "SELECT file_id FROM portfolio WHERE user_id=? AND caption='__profile_photo__' ORDER BY id DESC LIMIT 1",
                (target_uid,)
            ).fetchone()
        if not user:
            return await q.message.reply_text("کاربر پیدا نشد.")
        text = (
            f"👤 پروفایل کاربر #{user['id']}\n\n"
            f"📝 نام: {user['name'] or '—'}\n"
            f"🌍 کشور: {user['country'] or '—'}\n"
            f"📍 شهر: {user['city'] or '—'}\n"
            f"🧰 دسته: {user['category'] or '—'}\n"
            f"💼 تخصص‌ها: {'، '.join(specs) if specs else '—'}\n"
            f"📞 شماره: {user['phone'] or '—'}\n"
            f"✈️ تلگرام: {user['telegram_username'] or '—'}\n"
            f"📄 رزومه: {user['resume'] or '—'}"
        )
        if profile_photo:
            await q.message.reply_photo(photo=profile_photo["file_id"], caption=text)
        else:
            await q.message.reply_text(text)
        return  
    
    
    if data.startswith("admin_msg_user:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        user_id = int(data.split(":")[1])
        await admin_message_user_start(update, context, user_id)
        return

    if data == "user_reply_to_admin":
        context.user_data["reply_to_admin"] = True
        await q.message.reply_text("✍️ پیام خود را بنویسید تا برای مدیریت ارسال شود:")
        return   

    if data == "ad_search_by_name":
        context.user_data["flow"] = "ad_search_query"
        await q.message.reply_text("🔍 نام کالا، خدمات یا تخصص مورد نظر را بنویسید:")
        return

    if data.startswith("ad_search_all:"):
        city = data.split(":", 1)[1]
        context.user_data["flow"] = None
        await search_all_ads_by_city(q.message, city, 0)
        return    

    if data.startswith("ad_search_all_page:"):
        parts = data.split(":")
        city = parts[1]
        page = int(parts[2])
        await search_all_ads_by_city(q.message, city, page)
        return    

    if data.startswith("ad_search_query_next:"):
        page = int(data.split(":")[1])
        query = context.user_data.get("ad_search_last_query", "")
        city = context.user_data.get("ad_search_city", "")
        if not query or not city:
            return await q.message.reply_text("جستجو منقضی شده. دوباره جستجو کنید.")

        with db_conn() as db:
            total = db.execute(
                "SELECT COUNT(*) as c FROM ads WHERE status='approved' AND city=? "
                "AND (title LIKE ? OR description LIKE ? OR category LIKE ? OR subcategory LIKE ?)",
                (city, f"%{query}%", f"%{query}%", f"%{query}%", f"%{query}%"),
            ).fetchone()["c"]
            ads = db.execute(
                "SELECT * FROM ads WHERE status='approved' AND city=? "
                "AND (title LIKE ? OR description LIKE ? OR category LIKE ? OR subcategory LIKE ?) "
                "ORDER BY created_at DESC LIMIT 5 OFFSET ?",
                (city, f"%{query}%", f"%{query}%", f"%{query}%", f"%{query}%", page * 5),
            ).fetchall()

        if not ads:
            return await q.message.reply_text("نتایج بیشتری وجود ندارد.")

        await q.message.reply_text(
            f"آگهی‌های «{city}» با «{query}» (صفحه {page + 1} از {(total - 1) // 5 + 1}):"
        )

        for ad in ads:
            date_fa = _to_jalali(ad['created_at'])
            text_msg = (
                f"📢 آگهی #{ad['id']}\n"
                f"📝 {ad['title']}\n"
                f"📂 {ad['category']} → {ad['subcategory']}\n"
                f"💰 {ad['price']}\n"
                f"📍 {ad['city']}"
                + (f" - {ad['neighborhood']}" if ad['neighborhood'] else "")
                + f"\n🗓 {date_fa}"
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("مشاهده کامل", callback_data=f"view_ad_photos:{ad['id']}")]
            ])
            await q.message.reply_text(text_msg, reply_markup=kb)

        if (page + 1) * 5 < total:
            kb_next = InlineKeyboardMarkup([[
                InlineKeyboardButton("ادامه", callback_data=f"ad_search_query_next:{page + 1}")
            ]])
            await q.message.reply_text("برای دیدن نتایج بعدی روی «ادامه» بزنید:", reply_markup=kb_next)
        else:
            kb_end = InlineKeyboardMarkup([[
                InlineKeyboardButton("بازگشت به منوی اصلی", callback_data="main_menu")
            ]])
            await q.message.reply_text("پایان نتایج.", reply_markup=kb_end)
        return    

        # ---------- پنل ادمین ----------
        # ---------- منوی اصلی ----------
    if data == "main_menu":
        context.user_data.clear()
        await q.message.reply_text(
            "منوی اصلی:",
            reply_markup=main_keyboard(tg_uid),
        )
        return

    if data == "new_ad":
        context.user_data.clear()
        context.user_data["flow"] = "ad_category"
        await q.message.reply_text(
            "دسته‌بندی آگهی را انتخاب کنید:",
            reply_markup=ad_category_keyboard(),
        )
        return

    if data == "search_ads":
        context.user_data.clear()
        context.user_data["flow"] = "ad_search_city"
        await q.message.reply_text(
            "نام شهر را وارد کنید یا انتخاب کنید:"
        )
        return

    if data == "browse_jobs":
        context.user_data.clear()
        context.user_data["flow"] = "job_search_category"
        await q.message.reply_text(
            "تخصص موردنظر برای جستجوی کار را وارد کنید:"
        )
        return

    if data == "search_workers":
        context.user_data.clear()
        context.user_data["flow"] = "worker_search_specialty"
        await q.message.reply_text(
            "تخصص نیروی کار موردنظر را وارد کنید:"
        )
        return

    if data == "new_job":
        context.user_data.clear()
        context.user_data["flow"] = "job_title"
        await q.message.reply_text(
            "۱_ عنوان شغلی را بنویسید:"
        )
        return

    if data == "my_profile":
        await send_profile(q.message, uid, owner_view=True)
        return

    if data == "user_ads_menu":
        await user_ads_menu(update, context)
        return
    
    if data == "admin_panel":
        await admin_panel(update, context)
        return

    if data.startswith("admin_users:"):
        page = int(data.split(":")[1])
        await admin_list_users(update, context, page)
        return

    if data.startswith("admin_ads:"):
        page = int(data.split(":")[1])
        await admin_list_ads(update, context, page)
        return

    if data.startswith("admin_jobs:"):
        page = int(data.split(":")[1])
        await admin_list_jobs(update, context, page)
        return

    if data.startswith("admin_catalog:"):
        page = int(data.split(":")[1])
        await admin_list_catalog(update, context, page)
        return

    if data.startswith("admin_approve_ad:"):
        ad_id = int(data.split(":")[1])
        with db_conn() as db:
            db.execute("UPDATE ads SET status='approved' WHERE id=?", (ad_id,))
        await q.message.reply_text(f"✅ آگهی #{ad_id} تأیید شد.")
        return

    if data.startswith("admin_reject_ad:"):
        ad_id = int(data.split(":")[1])
        with db_conn() as db:
            db.execute("UPDATE ads SET status='rejected' WHERE id=?", (ad_id,))
        await q.message.reply_text(f"❌ آگهی #{ad_id} رد شد.")
        return

    if data.startswith("admin_delete_ad:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        ad_id = int(data.split(":")[1])
        with db_conn() as db:
            db.execute("DELETE FROM ad_photos WHERE ad_id=?", (ad_id,))
            db.execute("DELETE FROM ads WHERE id=?", (ad_id,))
        await q.message.reply_text(f"🗑 آگهی #{ad_id} حذف شد.")
        return

    if data.startswith("admin_approve_job:"):
        job_id = int(data.split(":")[1])
        with db_conn() as db:
            db.execute("UPDATE jobs SET status='approved' WHERE id=?", (job_id,))
        await q.message.reply_text(f"✅ آگهی استخدام #{job_id} تأیید شد.")
        return

    if data.startswith("admin_reject_job:"):
        job_id = int(data.split(":")[1])
        with db_conn() as db:
            db.execute("UPDATE jobs SET status='rejected' WHERE id=?", (job_id,))
        await q.message.reply_text(f"❌ آگهی استخدام #{job_id} رد شد.")
        return

    if data.startswith("admin_delete_job:"):
        job_id = int(data.split(":")[1])
        with db_conn() as db:
            db.execute("DELETE FROM applications WHERE job_id=?", (job_id,))
            db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        await q.message.reply_text(f"🗑 آگهی استخدام #{job_id} حذف شد.")
        return

    if data.startswith("user_edit_ad:"):
        ad_id = int(data.split(":")[1])
        with db_conn() as db:
            ad = db.execute("SELECT * FROM ads WHERE id=? AND user_id=?", (ad_id, uid)).fetchone()
            if not ad:
                return await q.message.reply_text("❌ آگهی پیدا نشد.")
            photos = db.execute(
                "SELECT file_id FROM ad_photos WHERE ad_id=? ORDER BY position", (ad_id,)
            ).fetchall()
        text = (
            f"✏️ ویرایش آگهی #{ad['id']}\n"
            f"📝 عنوان: {ad['title']}\n"
            f"📂 دسته: {ad['category']} → {ad['subcategory']}\n"
            f"💰 قیمت: {ad['price']}\n"
            f"📍 شهر: {ad['city']}" + (f" - {ad['neighborhood']}" if ad.get('neighborhood') else "") + "\n"
            f"📄 توضیحات: {ad['description']}\n"
            f"📞 تماس: {ad['contact_phone'] or '—'} | ✈️ {ad['contact_telegram'] or '—'}\n"
            f"📷 تعداد عکس: {len(photos)}"
        )
        await q.message.reply_text(text)
        if photos:
            photo_ids = [p["file_id"] for p in photos]
            if len(photo_ids) == 1:
                await q.message.reply_photo(photo=photo_ids[0])
            else:
                from telegram import InputMediaPhoto
                media_group = [InputMediaPhoto(media=pid) for pid in photo_ids]
                await q.message.reply_media_group(media=media_group)
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📝 عنوان", callback_data=f"user_edit_ad_field:title:{ad_id}"),
             InlineKeyboardButton("📄 توضیحات", callback_data=f"user_edit_ad_field:desc:{ad_id}")],
            [InlineKeyboardButton("💰 قیمت", callback_data=f"user_edit_ad_field:price:{ad_id}"),
             InlineKeyboardButton("📍 شهر", callback_data=f"user_edit_ad_field:city:{ad_id}")],
            [InlineKeyboardButton("🏘 محله", callback_data=f"user_edit_ad_field:neighborhood:{ad_id}"),
             InlineKeyboardButton("📞 تماس", callback_data=f"user_edit_ad_field:phone:{ad_id}")],
            [InlineKeyboardButton("✈️ تلگرام", callback_data=f"user_edit_ad_field:telegram:{ad_id}"),
             InlineKeyboardButton("📷 مدیریت تصاویر", callback_data=f"user_ad_manage_photos:{ad_id}")],
            [InlineKeyboardButton("🔙 بازگشت", callback_data="user_ads_menu")],
        ])
        await q.message.reply_text("کدام بخش را می‌خواهید ویرایش کنید؟", reply_markup=kb)
        return    

        # ---------- مدیریت آگهی‌های کاربر ----------
async def user_ads_menu(update, context):
    q = update.callback_query
    tg_uid = q.from_user.id
    user = get_or_create_user(PLATFORM, tg_uid)
    uid = user["id"]

    with db_conn() as db:
        ads = db.execute(
            "SELECT * FROM ads WHERE user_id=? ORDER BY id DESC LIMIT 20",
            (uid,),
        ).fetchall()
        if not ads:
            await q.message.reply_text("شما هنوز آگهی ثبت نکرده‌اید.")
            return

        for ad in ads:
            photos_count = db.execute(
                "SELECT COUNT(*) as c FROM ad_photos WHERE ad_id=?", (ad["id"],)
            ).fetchone()["c"]
            status_fa = {
                "pending": "در انتظار تأیید",
                "approved": "تأیید شده",
                "rejected": "رد شده",
            }.get(ad["status"], ad["status"])
            text = (
                f"📢 آگهی #{ad['id']} — {status_fa}\n"
                f"📝 عنوان: {ad['title']}\n"
                f"📂 دسته: {ad['category']} → {ad['subcategory']}\n"
                f"💰 قیمت: {ad['price']}\n"
                f"📍 شهر: {ad['city']}" + (f" - {ad['neighborhood']}" if ad.get('neighborhood') else "") + "\n"
                f"📄 توضیحات: {ad['description']}\n"
                f"📞 تماس: {ad['contact_phone'] or '—'} | ✈️ {ad['contact_telegram'] or '—'}\n"
                f"📷 تعداد عکس: {photos_count}"
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("🖼 تصاویر", callback_data=f"user_ad_photos:{ad['id']}"),
                 InlineKeyboardButton("✏️ اصلاح کامل", callback_data=f"user_edit_ad:{ad['id']}")],
                [InlineKeyboardButton("🗑 حذف آگهی", callback_data=f"user_delete_ad:{ad['id']}")],
            ])
            await q.message.reply_text(text, reply_markup=kb)


# ============================================================
# main() با Webhook
# ============================================================
async def publish_logo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """ارسال لوگوی کامل همراه با دکمه لینک‌دار ورود؛ فقط برای مدیر ربات."""
    if not update.effective_user or update.effective_user.id != ADMIN_ID:
        await update.effective_message.reply_text("⛔ این دستور فقط برای مدیر ربات فعال است.")
        return

    logo_path = Path(__file__).resolve().parent / "hamrah_logo.png"
    if not logo_path.is_file():
        await update.effective_message.reply_text(
            "فایل لوگو پیدا نشد. تصویر اصلی را با نام hamrah_logo.png کنار فایل bot.py قرار بده و دوباره دستور را بفرست."
        )
        return

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("ورود", url="https://t.me/Hamrah_Network_Bot")
    ]])
    with logo_path.open("rb") as photo:
        await context.bot.send_photo(
            chat_id=update.effective_chat.id,
            photo=photo,
            reply_markup=keyboard,
        )


def register_handlers(app: Application):
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("publish_logo", publish_logo))
    app.add_handler(CommandHandler("link", link_command))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(CommandHandler("link_from_other", link_from_other_command))
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

# ============================================================
# قسمت ۵: پنل مدیریت ادمین
# ============================================================

async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """نمایش پنل اصلی ادمین"""
    if update.callback_query:
        target = update.callback_query.message
        await update.callback_query.answer()
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        await target.reply_text("⛔ دسترسی ندارید.")
        return

    with db_conn() as db:
        users_count = db.execute("SELECT COUNT(*) as c FROM users").fetchone()["c"]
        ads_pending = db.execute("SELECT COUNT(*) as c FROM ads WHERE status='pending'").fetchone()["c"]
        jobs_pending = db.execute("SELECT COUNT(*) as c FROM jobs WHERE status='pending'").fetchone()["c"]
        catalog_reqs = db.execute("SELECT COUNT(*) as c FROM catalog_requests WHERE status='pending'").fetchone()["c"]

        keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"👥 کاربران ({users_count})", callback_data="admin_users:0")],
        [InlineKeyboardButton(f"📢 آگهی‌های در انتظار ({ads_pending})", callback_data="admin_ads:0")],
        [InlineKeyboardButton(f"💼 آگهی‌های استخدام در انتظار ({jobs_pending})", callback_data="admin_jobs:0")],
        [InlineKeyboardButton(f"📥 درخواست‌های کاتالوگ ({catalog_reqs})", callback_data="admin_catalog:0")],
        [InlineKeyboardButton("📚 کل آگهی‌های منتشرشده", callback_data="admin_all_ads_menu")],
        [InlineKeyboardButton("💼 کل آگهی‌های استخدام منتشرشده", callback_data="admin_all_jobs_menu")],
        [InlineKeyboardButton("🔙 بازگشت به منوی اصلی", callback_data="main_menu")],
    ])
    await target.reply_text("🛠 پنل مدیریت ادمین\n\nیک بخش را انتخاب کنید:", reply_markup=keyboard)

async def admin_list_users(update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0):
    """لیست کاربران با صفحه‌بندی و دکمه مشاهده جزئیات"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    per_page = 10
    with db_conn() as db:
        total = db.execute("SELECT COUNT(*) as c FROM users").fetchone()["c"]
        users = db.execute(
            "SELECT id, name, city, country, category FROM users "
            "ORDER BY id ASC LIMIT ? OFFSET ?",
            (per_page, page * per_page),
        ).fetchall()

        users_list = []
        for u in users:
            spec_row = db.execute(
                "SELECT title FROM specialties WHERE user_id=? ORDER BY position LIMIT 1",
                (u["id"],)
            ).fetchone()
            spec = spec_row["title"] if spec_row else ""
            users_list.append({
                "id": u["id"],
                "name": u["name"] or "بی‌نام",
                "country": u["country"] or "—",
                "city": u["city"] or "—",
                "category": u["category"] or "—",
                "spec": spec or u["category"] or "—",
            })

    if not users_list:
        await target.reply_text("هیچ کاربری یافت نشد.")
        return

    buttons = []
    for idx, u in enumerate(users_list, start=page * per_page + 1):
        name = u["name"]
        if name.isascii():
            name = f"کاربر {name}"  # پیشوند فارسی
        raw_label = f"{idx} - {name} ({u['id']}) ({u['country']}، {u['city']}) - {u['spec']}"
        if len(raw_label) > 60:
            raw_label = raw_label[:57] + "..."
        buttons.append([InlineKeyboardButton(raw_label, callback_data=f"admin_view_user:{u['id']}")])

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("قبلی", callback_data=f"admin_users:{page - 1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton("بعدی", callback_data=f"admin_users:{page + 1}"))
    if nav:
        buttons.append(nav)

    buttons.append([InlineKeyboardButton("بازگشت به پنل", callback_data="admin_panel")])

    text = f"کاربران (صفحه {page + 1} از {(total - 1) // per_page + 1})\n\nبرای مشاهده جزئیات، روی هر کاربر بزنید:"
    await target.reply_text(text, reply_markup=InlineKeyboardMarkup(buttons))

async def admin_list_ads(update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0):
    """لیست آگهی‌های در انتظار تأیید"""
    q = update.callback_query
    target = q.message if q else update.message

    if update.effective_user.id != ADMIN_ID:
        return

    per_page = 5
    with db_conn() as db:
        total = db.execute(
            "SELECT COUNT(*) as c FROM ads WHERE status='pending'"
        ).fetchone()["c"]
        ads = db.execute(
            "SELECT a.*, u.name as user_name, u.phone as user_phone, "
            "(SELECT COUNT(*) FROM ad_photos p WHERE p.ad_id = a.id) as photos_count "
            "FROM ads a JOIN users u ON a.user_id = u.id "
            "WHERE a.status='pending' ORDER BY a.id DESC LIMIT ? OFFSET ?",
            (per_page, page * per_page),
        ).fetchall()

    if not ads:
        await target.reply_text("هیچ آگهی در انتظار تأییدی وجود ندارد.")
        return

    for ad in ads:
        location = ad['city'] + (f" - {ad['neighborhood']}" if ad['neighborhood'] else "")
        text = (
            f"📢 آگهی #{ad['id']}\n"
            f"👤 {ad['user_name'] or 'بی‌نام'} (ID: {ad['user_id']})\n"
            f"📂 {ad['category']} → {ad['subcategory']}\n"
            f"📝 عنوان: {ad['title']}\n"
            f"📄 توضیحات: {ad['description']}\n"
            f"📍 {location}\n"
            f"💰 {ad['price']}\n"
            f"📞 {ad['contact_phone'] or '—'}\n"
            f"✈️ {ad['contact_telegram'] or '—'}\n"
            f"📷 تعداد عکس: {ad['photos_count']}\n"
            f"🗓 {_to_jalali(ad['created_at'])}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🖼 تصاویر", callback_data=f"view_ad_photos:{ad['id']}"),
             InlineKeyboardButton("✅ تأیید", callback_data=f"admin_approve_ad:{ad['id']}")],
            [InlineKeyboardButton("❌ رد", callback_data=f"admin_reject_ad:{ad['id']}"),
             InlineKeyboardButton("🗑 حذف کامل", callback_data=f"admin_delete_ad:{ad['id']}")],
        ])
        await target.reply_text(text, reply_markup=kb)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"admin_ads:{page - 1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"admin_ads:{page + 1}"))
    if nav:
        await target.reply_text("ناوبری:", reply_markup=InlineKeyboardMarkup([nav]))


async def admin_list_jobs(update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0):
    """لیست آگهی‌های استخدام در انتظار تأیید"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return

    per_page = 5
    with db_conn() as db:
        total = db.execute("SELECT COUNT(*) as c FROM jobs WHERE status='pending'").fetchone()["c"]
        jobs = db.execute(
            "SELECT j.*, u.name as employer_name "
            "FROM jobs j JOIN users u ON j.employer_id=u.id "
            "WHERE j.status='pending' ORDER BY j.id DESC LIMIT ? OFFSET ?",
            (per_page, page * per_page),
        ).fetchall()

    if not jobs:
        await target.reply_text("هیچ آگهی استخدامی در انتظار تأییدی وجود ندارد.")
        return

    for job in jobs:
        text = (
            f"💼 آگهی استخدام #{job['id']}\n"
            f"👤 کارفرما: {job['employer_name'] or 'بی‌نام'} (ID: {job['employer_id']})\n"
            f"📝 {job['title']}\n"
            f"🧰 تخصص: {job['specialty']}\n"
            f"📍 {job['city']}\n"
            f"👥 تعداد: {job['headcount']}\n"
            f"💰 {job['wage']}\n"
            f"📞 {job['contact_phone'] or '—'}\n"
            f"✈️ {job['contact_telegram'] or '—'}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ تأیید", callback_data=f"admin_approve_job:{job['id']}"),
             InlineKeyboardButton("❌ رد", callback_data=f"admin_reject_job:{job['id']}")],
            [InlineKeyboardButton("🗑 حذف کامل", callback_data=f"admin_delete_job:{job['id']}")],
        ])
        await target.reply_text(text, reply_markup=kb)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"admin_jobs:{page - 1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"admin_jobs:{page + 1}"))
    if nav:
        await target.reply_text("ناوبری:", reply_markup=InlineKeyboardMarkup([nav]))


async def admin_list_catalog(update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0):
    """لیست درخواست‌های افزودن به کاتالوگ"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return

    per_page = 10
    with db_conn() as db:
        total = db.execute("SELECT COUNT(*) as c FROM catalog_requests WHERE status='pending'").fetchone()["c"]
        reqs = db.execute(
            "SELECT * FROM catalog_requests WHERE status='pending' "
            "ORDER BY id DESC LIMIT ? OFFSET ?",
            (per_page, page * per_page),
        ).fetchall()

    if not reqs:
        await target.reply_text("هیچ درخواستی در انتظار تأیید نیست.")
        return

    for r in reqs:
        kind_fa = "شهر" if r["kind"] == "city" else "تخصص"
        text = (
            f"📥 درخواست #{r['id']}\n"
            f"نوع: {kind_fa}\n"
            f"مقدار: {r['value']}\n"
            f"کاربر: {r['user_id']}\n"
            f"دسته: {r['category'] or '—'}\n"
            f"کشور: {r['country'] or '—'}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ تأیید و افزودن", callback_data=f"approve_catalog:{r['id']}"),
             InlineKeyboardButton("❌ رد", callback_data=f"admin_reject_catalog:{r['id']}")],
        ])
        await target.reply_text(text, reply_markup=kb)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"admin_catalog:{page - 1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"admin_catalog:{page + 1}"))
    if nav:
        await target.reply_text("ناوبری:", reply_markup=InlineKeyboardMarkup([nav]))

async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("⛔ دسترسی ندارید.")
        return
    await admin_panel(update, context)

    # ============================================================
# توابع کمکی برای مدیریت تاریخ آگهی‌های استخدام
# ============================================================

def _job_date_range(kind: str):
    """بازه زمانی بر اساس نوع برای آگهی‌های استخدام"""
    now = datetime.now()
    if kind == "today":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    elif kind == "yesterday":
        start = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    elif kind == "week":
        start = (now - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
        end = now + timedelta(days=1)
    elif kind == "month":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = now + timedelta(days=1)
    elif kind == "all":
        return "1970-01-01 00:00:00", "2100-01-01 00:00:00"
    else:
        return None, None
    return start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S")

async def admin_all_jobs_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """منوی اصلی مدیریت آگهی‌های استخدام منتشرشده"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    with db_conn() as db:
        total = db.execute("SELECT COUNT(*) as c FROM jobs WHERE status='approved'").fetchone()["c"]

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📅 امروز", callback_data="admin_jobs_range:today:0"),
         InlineKeyboardButton("📆 دیروز", callback_data="admin_jobs_range:yesterday:0")],
        [InlineKeyboardButton("🗓 این هفته", callback_data="admin_jobs_range:week:0"),
         InlineKeyboardButton("📊 این ماه", callback_data="admin_jobs_range:month:0")],
        [InlineKeyboardButton("🔍 جستجو در آگهی‌های استخدام", callback_data="admin_jobs_search")],
        [InlineKeyboardButton("📅 انتخاب ماه و روز", callback_data="admin_jobs_months:0")],
        [InlineKeyboardButton(f"📋 همه آگهی‌های استخدام ({total})", callback_data="admin_jobs_all:0")],
        [InlineKeyboardButton("🔙 بازگشت به پنل", callback_data="admin_panel")],
    ])
    await target.reply_text(
        f"💼 کل آگهی‌های استخدام منتشرشده ({total} آگهی)\n\nبازه زمانی را انتخاب کنید:",
        reply_markup=keyboard,
    )

async def admin_jobs_by_range(update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str, page: int = 0):
    """نمایش آگهی‌های استخدام در یک بازه زمانی"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    start, end = _job_date_range(kind)
    if not start:
        return await target.reply_text("بازه نامعتبر است.")

    per_page = 5
    with db_conn() as db:
        total = db.execute(
            "SELECT COUNT(*) as c FROM jobs WHERE status='approved' AND created_at >= ? AND created_at < ?",
            (start, end),
        ).fetchone()["c"]
        jobs = db.execute(
            "SELECT j.*, u.name as employer_name FROM jobs j JOIN users u ON j.employer_id=u.id "
            "WHERE j.status='approved' AND j.created_at >= ? AND j.created_at < ? "
            "ORDER BY j.id DESC LIMIT ? OFFSET ?",
            (start, end, per_page, page * per_page),
        ).fetchall()

    labels = {"today": "امروز", "yesterday": "دیروز", "week": "این هفته", "month": "این ماه", "all": "همه"}
    if not jobs:
        await target.reply_text(f"📭 هیچ آگهی استخدامی در «{labels.get(kind, kind)}» یافت نشد.")
        return

    for job in jobs:
        text = (
            f"💼 آگهی استخدام #{job['id']}\n"
            f"👤 کارفرما: {job['employer_name'] or 'بی‌نام'} (ID: {job['employer_id']})\n"
            f"📝 {job['title']}\n"
            f"🧰 تخصص: {job['specialty']}\n"
            f"📍 {job['city']} | 👥 {job['headcount']} نفر\n"
            f"💰 {job['wage']}\n"
            f"🗓 {_to_jalali(job['created_at'])}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("👁 مشاهده کامل", callback_data=f"admin_view_job:{job['id']}"),
             InlineKeyboardButton("🗑 حذف", callback_data=f"admin_delete_job:{job['id']}")],
        ])
        await target.reply_text(text, reply_markup=kb)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"admin_jobs_range:{kind}:{page - 1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"admin_jobs_range:{kind}:{page + 1}"))
    if nav:
        await target.reply_text(
            f"صفحه {page + 1} از {(total - 1) // per_page + 1}",
            reply_markup=InlineKeyboardMarkup([nav]),
        )

async def admin_jobs_months(update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0):
    """لیست ماه‌های دارای آگهی استخدام"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    with db_conn() as db:
        months = db.execute(
            "SELECT substr(created_at,1,7) as ym, COUNT(*) as c FROM jobs "
            "WHERE status='approved' GROUP BY ym ORDER BY ym DESC LIMIT 20"
        ).fetchall()

    if not months:
        return await target.reply_text("هیچ آگهی استخدام منتشرشده‌ای وجود ندارد.")

    buttons = []
    for m in months:
        ym = m["ym"]
        buttons.append([InlineKeyboardButton(
            f"📅 {ym} ({m['c']} آگهی)", callback_data=f"admin_jobs_month:{ym}:0"
        )])
    buttons.append([InlineKeyboardButton("🔙 بازگشت", callback_data="admin_all_jobs_menu")])
    await target.reply_text("ماه مورد نظر را انتخاب کنید:", reply_markup=InlineKeyboardMarkup(buttons))        

async def admin_jobs_month_days(update: Update, context: ContextTypes.DEFAULT_TYPE, ym: str, page: int = 0):
    """نمایش روزهای یک ماه خاص برای آگهی‌های استخدام"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    with db_conn() as db:
        days = db.execute(
            "SELECT substr(created_at,1,10) as d, COUNT(*) as c FROM jobs "
            "WHERE status='approved' AND substr(created_at,1,7)=? "
            "GROUP BY d ORDER BY d DESC",
            (ym,),
        ).fetchall()

    if not days:
        return await target.reply_text(f"در ماه {ym} آگهی استخدامی یافت نشد.")

    buttons = []
    for d in days:
        date_str = d["d"]
        buttons.append([InlineKeyboardButton(
            f"📆 {date_str} ({d['c']} آگهی)", callback_data=f"admin_jobs_day:{date_str}:0"
        )])
    buttons.append([InlineKeyboardButton("🔙 بازگشت به ماه‌ها", callback_data="admin_jobs_months:0")])
    await target.reply_text(f"روزهای ماه {ym}:", reply_markup=InlineKeyboardMarkup(buttons))

async def admin_jobs_day(update: Update, context: ContextTypes.DEFAULT_TYPE, date_str: str, page: int = 0):
    """نمایش آگهی‌های استخدام یک روز خاص"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    per_page = 5
    start = f"{date_str} 00:00:00"
    end = f"{date_str} 23:59:59"
    with db_conn() as db:
        total = db.execute(
            "SELECT COUNT(*) as c FROM jobs WHERE status='approved' AND created_at BETWEEN ? AND ?",
            (start, end),
        ).fetchone()["c"]
        jobs = db.execute(
            "SELECT j.*, u.name as employer_name FROM jobs j JOIN users u ON j.employer_id=u.id "
            "WHERE j.status='approved' AND j.created_at BETWEEN ? AND ? "
            "ORDER BY j.id DESC LIMIT ? OFFSET ?",
            (start, end, per_page, page * per_page),
        ).fetchall()

    if not jobs:
        return await target.reply_text(f"در تاریخ {date_str} آگهی استخدامی یافت نشد.")

    for job in jobs:
        text = (
            f"💼 آگهی استخدام #{job['id']}\n"
            f"👤 کارفرما: {job['employer_name'] or 'بی‌نام'}\n"
            f"📝 {job['title']}\n"
            f"🧰 تخصص: {job['specialty']}\n"
            f"📍 {job['city']} | 👥 {job['headcount']} نفر\n"
            f"💰 {job['wage']}\n"
            f"🗓 {_to_jalali(job['created_at'])}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("👁 مشاهده کامل", callback_data=f"admin_view_job:{job['id']}"),
             InlineKeyboardButton("🗑 حذف", callback_data=f"admin_delete_job:{job['id']}")],
        ])
        await target.reply_text(text, reply_markup=kb)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"admin_jobs_day:{date_str}:{page - 1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"admin_jobs_day:{date_str}:{page + 1}"))
    nav.append(InlineKeyboardButton("🔙 بازگشت به روزها", callback_data=f"admin_jobs_month:{date_str[:7]}:0"))
    await target.reply_text("ناوبری:", reply_markup=InlineKeyboardMarkup([nav]))    

async def admin_jobs_search_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """شروع جستجو در آگهی‌های استخدام"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    context.user_data["admin_jobs_search_mode"] = True
    await target.reply_text("🔍 عبارت جستجو را بنویسید (عنوان، شهر، یا تخصص):")

async def admin_view_job(update: Update, context: ContextTypes.DEFAULT_TYPE, job_id: int):
    """نمایش کامل یک آگهی استخدام"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    with db_conn() as db:
        job = db.execute(
            "SELECT j.*, u.name as employer_name, u.phone as employer_phone, u.telegram_username "
            "FROM jobs j JOIN users u ON j.employer_id=u.id WHERE j.id=?",
            (job_id,),
        ).fetchone()
        apps_count = db.execute(
            "SELECT COUNT(*) as c FROM applications WHERE job_id=?", (job_id,)
        ).fetchone()["c"]

    if not job:
        return await target.reply_text("آگهی استخدام پیدا نشد.")

    text = (
        f"💼 آگهی استخدام #{job['id']}\n\n"
        f"👤 کارفرما: {job['employer_name'] or 'بی‌نام'} (ID: {job['employer_id']})\n"
        f"📞 {job['employer_phone'] or '—'} | ✈️ {job['employer_telegram'] or '—'}\n\n"
        f"📝 عنوان: {job['title']}\n"
        f"📄 شرح: {job['description']}\n"
        f"🧰 تخصص: {job['specialty']}\n"
        f"📍 شهر: {job['city']}\n"
        f"👥 تعداد نیرو: {job['headcount']}\n"
        f"🤝 همکاری: {job['cooperation'] or '—'}\n"
        f"💰 دستمزد: {job['wage'] or '—'}\n"
        f"📞 تماس: {job['contact_phone'] or '—'}\n"
        f"✈️ تلگرام: {job['contact_telegram'] or '—'}\n"
        f"🗓 تاریخ: {job['created_at']}\n"
        f"📊 درخواست‌های همکاری: {apps_count}\n"
        f"وضعیت: {job['status']}"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🗑 حذف کامل", callback_data=f"admin_delete_job:{job_id}")],
        [InlineKeyboardButton("🔙 بازگشت", callback_data="admin_all_jobs_menu")],
    ])
    await target.reply_text(text, reply_markup=kb)

# ============================================================
# توابع مدیریت آگهی‌های دیوار (منتشرشده)
# ============================================================

def _date_range(kind: str):
    now = datetime.now()
    if kind == "today":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    elif kind == "yesterday":
        start = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    elif kind == "week":
        start = (now - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
        end = now + timedelta(days=1)
    elif kind == "month":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = now + timedelta(days=1)
    elif kind == "all":
        return "1970-01-01 00:00:00", "2100-01-01 00:00:00"
    else:
        return None, None
    return start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S")


async def admin_all_ads_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    with db_conn() as db:
        total = db.execute("SELECT COUNT(*) as c FROM ads WHERE status='approved'").fetchone()["c"]

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📅 امروز", callback_data="admin_ads_range:today:0"),
         InlineKeyboardButton("📆 دیروز", callback_data="admin_ads_range:yesterday:0")],
        [InlineKeyboardButton("🗓 این هفته", callback_data="admin_ads_range:week:0"),
         InlineKeyboardButton("📊 این ماه", callback_data="admin_ads_range:month:0")],
        [InlineKeyboardButton("🔍 جستجو در آگهی‌ها", callback_data="admin_ads_search")],
        [InlineKeyboardButton("📅 انتخاب ماه و روز", callback_data="admin_ads_months:0")],
        [InlineKeyboardButton(f"📋 همه آگهی‌ها ({total})", callback_data="admin_ads_all:0")],
        [InlineKeyboardButton("🔙 بازگشت به پنل", callback_data="admin_panel")],
    ])
    await target.reply_text(
        f"📚 کل آگهی‌های منتشرشده ({total} آگهی)\n\nبازه زمانی را انتخاب کنید:",
        reply_markup=keyboard,
    )


async def admin_ads_by_range(update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str, page: int = 0):
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    start, end = _date_range(kind)
    if not start:
        return await target.reply_text("بازه نامعتبر است.")

    per_page = 5
    with db_conn() as db:
        total = db.execute(
            "SELECT COUNT(*) as c FROM ads WHERE status='approved' AND created_at >= ? AND created_at < ?",
            (start, end),
        ).fetchone()["c"]
        ads = db.execute(
            "SELECT a.*, u.name as user_name FROM ads a JOIN users u ON a.user_id=u.id "
            "WHERE a.status='approved' AND a.created_at >= ? AND a.created_at < ? "
            "ORDER BY a.id DESC LIMIT ? OFFSET ?",
            (start, end, per_page, page * per_page),
        ).fetchall()

    labels = {"today": "امروز", "yesterday": "دیروز", "week": "این هفته", "month": "این ماه", "all": "همه"}
    if not ads:
        await target.reply_text(f"📭 هیچ آگهی‌ای در «{labels.get(kind, kind)}» یافت نشد.")
        return

    for ad in ads:
        text = (
            f"📢 آگهی #{ad['id']}\n"
            f"👤 {ad['user_name'] or 'بی‌نام'} (ID: {ad['user_id']})\n"
            f"📂 {ad['category']} → {ad['subcategory']}\n"
            f"📝 {ad['title']}\n"
            f"📍 {ad['city']} | 💰 {ad['price']}\n"
            f"🗓 {_to_jalali(ad['created_at'])}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("👁 مشاهده کامل", callback_data=f"admin_view_ad:{ad['id']}"),
             InlineKeyboardButton("🗑 حذف", callback_data=f"admin_delete_ad:{ad['id']}")],
        ])
        await target.reply_text(text, reply_markup=kb)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"admin_ads_range:{kind}:{page - 1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"admin_ads_range:{kind}:{page + 1}"))
    if nav:
        await target.reply_text(
            f"صفحه {page + 1} از {(total - 1) // per_page + 1}",
            reply_markup=InlineKeyboardMarkup([nav]),
        )


async def admin_ads_months(update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0):
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    with db_conn() as db:
        months = db.execute(
            "SELECT substr(created_at,1,7) as ym, COUNT(*) as c FROM ads "
            "WHERE status='approved' GROUP BY ym ORDER BY ym DESC LIMIT 20"
        ).fetchall()

    if not months:
        return await target.reply_text("هیچ آگهی منتشرشده‌ای وجود ندارد.")

    buttons = []
    for m in months:
        ym = m["ym"]
        buttons.append([InlineKeyboardButton(
            f"📅 {ym} ({m['c']} آگهی)", callback_data=f"admin_ads_month:{ym}:0"
        )])
    buttons.append([InlineKeyboardButton("🔙 بازگشت", callback_data="admin_all_ads_menu")])
    await target.reply_text("ماه مورد نظر را انتخاب کنید:", reply_markup=InlineKeyboardMarkup(buttons))


async def admin_ads_month_days(update: Update, context: ContextTypes.DEFAULT_TYPE, ym: str, page: int = 0):
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    with db_conn() as db:
        days = db.execute(
            "SELECT substr(created_at,1,10) as d, COUNT(*) as c FROM ads "
            "WHERE status='approved' AND substr(created_at,1,7)=? "
            "GROUP BY d ORDER BY d DESC",
            (ym,),
        ).fetchall()

    if not days:
        return await target.reply_text(f"در ماه {ym} آگهی‌ای یافت نشد.")

    buttons = []
    for d in days:
        date_str = d["d"]
        buttons.append([InlineKeyboardButton(
            f"📆 {date_str} ({d['c']} آگهی)", callback_data=f"admin_ads_day:{date_str}:0"
        )])
    buttons.append([InlineKeyboardButton("🔙 بازگشت به ماه‌ها", callback_data="admin_ads_months:0")])
    await target.reply_text(f"روزهای ماه {ym}:", reply_markup=InlineKeyboardMarkup(buttons))


async def admin_ads_day(update: Update, context: ContextTypes.DEFAULT_TYPE, date_str: str, page: int = 0):
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    per_page = 5
    start = f"{date_str} 00:00:00"
    end = f"{date_str} 23:59:59"
    with db_conn() as db:
        total = db.execute(
            "SELECT COUNT(*) as c FROM ads WHERE status='approved' AND created_at BETWEEN ? AND ?",
            (start, end),
        ).fetchone()["c"]
        ads = db.execute(
            "SELECT a.*, u.name as user_name FROM ads a JOIN users u ON a.user_id=u.id "
            "WHERE a.status='approved' AND a.created_at BETWEEN ? AND ? "
            "ORDER BY a.id DESC LIMIT ? OFFSET ?",
            (start, end, per_page, page * per_page),
        ).fetchall()

    for ad in ads:
        text = (
            f"📢 آگهی #{ad['id']}\n"
            f"👤 {ad['user_name'] or 'بی‌نام'}\n"
            f"📝 {ad['title']}\n"
            f"📍 {ad['city']} | 💰 {ad['price']}\n"
            f"🗓 {_to_jalali(ad['created_at'])}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("👁 مشاهده کامل", callback_data=f"admin_view_ad:{ad['id']}"),
             InlineKeyboardButton("🗑 حذف", callback_data=f"admin_delete_ad:{ad['id']}")],
        ])
        await target.reply_text(text, reply_markup=kb)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"admin_ads_day:{date_str}:{page - 1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"admin_ads_day:{date_str}:{page + 1}"))
    nav.append(InlineKeyboardButton("🔙 بازگشت به روزها", callback_data=f"admin_ads_month:{date_str[:7]}:0"))
    await target.reply_text("ناوبری:", reply_markup=InlineKeyboardMarkup([nav]))


async def admin_ads_search_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    context.user_data["admin_search_mode"] = True
    await target.reply_text("🔍 عبارت جستجو را بنویسید (عنوان، شهر، یا تخصص):")


async def admin_view_ad(update: Update, context: ContextTypes.DEFAULT_TYPE, ad_id: int):
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    with db_conn() as db:
        ad = db.execute(
            "SELECT a.*, u.name as user_name, u.phone as user_phone, u.telegram_username "
            "FROM ads a JOIN users u ON a.user_id=u.id WHERE a.id=?",
            (ad_id,),
        ).fetchone()
        photos = db.execute("SELECT file_id FROM ad_photos WHERE ad_id=? ORDER BY position", (ad_id,)).fetchall()

    if not ad:
        return await target.reply_text("آگهی پیدا نشد.")

    text = (
        f"📢 آگهی #{ad['id']}\n\n"
        f"👤 کاربر: {ad['user_name'] or 'بی‌نام'} (ID: {ad['user_id']})\n"
        f"📞 {ad['user_phone'] or '—'} | ✈️ {ad['user_telegram'] or '—'}\n\n"
        f"📂 {ad['category']} → {ad['subcategory']}\n"
        f"📝 عنوان: {ad['title']}\n"
        f"📄 توضیحات: {ad['description']}\n"
        f"💰 قیمت: {ad['price']}\n"
        f"📍 شهر: {ad['city']}\n"
        f"📞 تماس آگهی: {ad['contact_phone'] or '—'}\n"
        f"✈️ تلگرام آگهی: {ad['contact_telegram'] or '—'}\n"
        f"🗓 تاریخ: {_to_jalali(ad['created_at'])}"
        f"وضعیت: {ad['status']}"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🗑 حذف کامل", callback_data=f"admin_delete_ad:{ad_id}")],
        [InlineKeyboardButton("🔙 بازگشت", callback_data="admin_all_ads_menu")],
    ])

    if photos:
        from telegram import InputMediaPhoto
        if len(photos) == 1:
            await target.reply_photo(photo=photos[0]["file_id"], caption=text, reply_markup=kb)
        else:
            media = [InputMediaPhoto(media=p["file_id"]) for p in photos]
            await target.reply_media_group(media=media)
            await target.reply_text(text, reply_markup=kb)
    else:
        await target.reply_text(text, reply_markup=kb)

# ============================================================
# مدیریت آگهی‌های خود کاربر
# ============================================================

async def user_ads_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user = get_or_create_user(PLATFORM, q.from_user.id)
    uid = user["id"]

    with db_conn() as db:
        ads = db.execute(
            "SELECT id, title, status, city, created_at FROM ads WHERE user_id=? ORDER BY id DESC",
            (uid,)
        ).fetchall()

    if not ads:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="profile_edit")]])
        return await q.message.reply_text("شما هنوز هیچ آگهی‌ای ثبت نکرده‌اید.", reply_markup=kb)

    await q.message.reply_text("📢 آگهی‌های شما:")
    for ad in ads:
        status_fa = {"pending": "⏳ در انتظار تأیید", "approved": "✅ تأیید شده", "rejected": "❌ رد شده"}.get(ad["status"], ad["status"])
        text = (
            f"عنوان: {ad['title']}\n"
            f"📍 {ad['city']}\n"
            f"وضعیت: {status_fa}\n"
            f"🗓 {_to_jalali(ad['created_at'])}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✏️ اصلاح", callback_data=f"user_edit_ad:{ad['id']}"),
             InlineKeyboardButton("🗑 حذف", callback_data=f"user_delete_ad:{ad['id']}")],
        ])
        await q.message.reply_text(text, reply_markup=kb)        

async def user_edit_ad_start(update: Update, context: ContextTypes.DEFAULT_TYPE, ad_id: int):
    """شروع ویرایش آگهی کاربر - نمایش منوی انتخاب فیلد"""
    q = update.callback_query
    await q.answer()
    user = get_or_create_user(PLATFORM, q.from_user.id)
    uid = user["id"]

    with db_conn() as db:
        ad = db.execute("SELECT * FROM ads WHERE id=? AND user_id=?", (ad_id, uid)).fetchone()

    if not ad:
        return await q.message.reply_text("آگهی پیدا نشد یا متعلق به شما نیست.")

    # ذخیره ad_id برای مراحل بعد
    context.user_data["edit_ad_id"] = ad_id

    # نمایش اطلاعات فعلی + منوی انتخاب فیلد
    text = (
        f"✏️ ویرایش آگهی #{ad_id}\n\n"
        f"📝 عنوان فعلی: {ad['title']}\n"
        f"📄 توضیحات فعلی: {(ad['description'][:50] + '...') if len(ad['description']) > 50 else ad['description']}\n"
        f"💰 قیمت فعلی: {ad['price']}\n"
        f"📍 شهر فعلی: {ad['city']}\n\n"
        f"کدام بخش را می‌خواهید ویرایش کنید؟"
    )
    
    # ⬇️⬇️⬇️ این بخش تغییر کرده است ⬇️⬇️⬇️
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📝 عنوان", callback_data=f"user_edit_ad_field:title:{ad_id}"),
         InlineKeyboardButton("📄 توضیحات", callback_data=f"user_edit_ad_field:desc:{ad_id}")],
        [InlineKeyboardButton("💰 قیمت", callback_data=f"user_edit_ad_field:price:{ad_id}"),
         InlineKeyboardButton("📍 شهر", callback_data=f"user_edit_ad_field:city:{ad_id}")],
        [InlineKeyboardButton("🏠 منوی اصلی", callback_data="main_menu"),
         InlineKeyboardButton("✏️ ویرایش پروفایل", callback_data="profile_edit")],
    ])
    # ⬆️⬆️⬆️ پایان بخش تغییر یافته ⬆️⬆️⬆️

    await q.message.reply_text(text, reply_markup=kb)     

async def admin_view_user(update: Update, context: ContextTypes.DEFAULT_TYPE, user_id: int):
    """نمایش کامل پروفایل یک کاربر برای ادمین + دکمه ارسال پیام"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    with db_conn() as db:
        user = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        specs = [r["title"] for r in db.execute(
            "SELECT title FROM specialties WHERE user_id=? ORDER BY position", (user_id,)
        ).fetchall()]
        portfolio_count = db.execute(
            "SELECT COUNT(*) as c FROM portfolio WHERE user_id=? AND caption!='__profile_photo__'",
            (user_id,)
        ).fetchone()["c"]

    if not user:
        return await target.reply_text("کاربر پیدا نشد.")

    text = (
        f"👤 پروفایل کاربر #{user['id']}\n\n"
        f"📝 نام: {user['name'] or '—'}\n"
        f"🌍 کشور: {user['country'] or '—'}\n"
        f"📍 شهر: {user['city'] or '—'}\n"
        f"🧰 دسته: {user['category'] or '—'}\n"
        f"💼 تخصص‌ها: {'، '.join(specs) if specs else '—'}\n"
        f"📞 شماره تلفن: {user['phone'] or '—'} (نمایش عمومی: {'بله' if user['phone_public'] else 'خیر'})\n"
        f"✈️ آیدی تلگرام: {user['telegram_username'] or '—'} (نمایش عمومی: {'بله' if user['telegram_public'] else 'خیر'})\n"
        f"📄 توضیحات/رزومه: {user['resume'] or '—'}\n"
        f"🖼 تعداد نمونه‌کار: {portfolio_count}\n"
        f"🗓 تاریخ عضویت: {_to_jalali(user['created_at'])}"
    )

    kb = InlineKeyboardMarkup([
    [InlineKeyboardButton("🖼 نمونه‌کارها", callback_data=f"admin_user_portfolio:{user_id}"),
    InlineKeyboardButton("📢 آگهی‌ها", callback_data=f"admin_user_ads:{user_id}")],
    [InlineKeyboardButton("✉️ پیام به کاربر", callback_data=f"admin_msg_user:{user_id}")],
])
    await target.reply_text(text, reply_markup=kb)    

async def admin_message_user_start(update: Update, context: ContextTypes.DEFAULT_TYPE, user_id: int):
    """ادمین می‌خواهد به کاربر پیام بدهد"""
    q = update.callback_query
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return await target.reply_text("⛔ دسترسی ندارید.")

    context.user_data["admin_msg_target_user"] = user_id
    context.user_data["admin_msg_mode"] = True
    await target.reply_text(
        f"✉️ پیام خود را برای کاربر #{user_id} بنویسید.\n"
        f"(این پیام از طرف «🛡 مدیریت ربات» برای کاربر ارسال می‌شود و هویت شما مخفی می‌ماند.)"
    )    

async def show_ad_search_options(message, city: str):
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("جستجو در میان آگهی‌ها", callback_data="ad_search_by_name")],
        [InlineKeyboardButton("همه آگهی‌ها", callback_data=f"ad_search_all:{city}")],
        [InlineKeyboardButton("🔙 بازگشت به منوی اصلی", callback_data="main_menu")],
    ])
    await message.reply_text(
        f"📍 شهر: {city}\n\nیکی از گزینه‌های زیر را انتخاب کنید:",
        reply_markup=kb,
    )

async def search_all_ads_by_city(message, city: str, page: int = 0):
    per_page = 5
    with db_conn() as db:
        total = db.execute(
            "SELECT COUNT(*) as c FROM ads WHERE status='approved' AND city=?",
            (city,),
        ).fetchone()["c"]
        ads = db.execute(
            "SELECT * FROM ads WHERE status='approved' AND city=? "
            "ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (city, per_page, page * per_page),
        ).fetchall()

    if not ads:
        await message.reply_text(f"هیچ آگهی تأییدشده‌ای در «{city}» یافت نشد.")
        return

    await message.reply_text(
        f"آگهی‌های «{city}» (صفحه {page + 1} از {(total - 1) // per_page + 1}):"
    )

    for ad in ads:
        date_fa = _to_jalali(ad['created_at'])
        text = (
            f"📢 آگهی #{ad['id']}\n"
            f"📝 {ad['title']}\n"
            f"📂 {ad['category']} → {ad['subcategory']}\n"
            f"💰 {ad['price']}\n"
            f"📍 {ad['city']}"
            + (f" - {ad['neighborhood']}" if ad['neighborhood'] else "")
            + f"\n🗓 {date_fa}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("مشاهده کامل", callback_data=f"view_ad_photos:{ad['id']}")]
        ])
        await message.reply_text(text, reply_markup=kb)

    # دکمه ادامه در پیام آخر
    if (page + 1) * per_page < total:
        kb_next = InlineKeyboardMarkup([[
            InlineKeyboardButton("ادامه", callback_data=f"ad_search_all_page:{city}:{page + 1}")
        ]])
        await message.reply_text("برای دیدن آگهی‌های بعدی روی «ادامه» بزنید:", reply_markup=kb_next)
    else:
        kb_end = InlineKeyboardMarkup([[
            InlineKeyboardButton("بازگشت به منوی اصلی", callback_data="main_menu")
        ]])
        await message.reply_text("پایان آگهی‌ها.", reply_markup=kb_end)

def _to_jalali(dt_str: str) -> str:
    """تبدیل تاریخ میلادی (YYYY-MM-DD HH:MM:SS) به شمسی - الگوریتم استاندارد"""
    if not dt_str:
        return "—"
    try:
        parts = dt_str.strip().split(" ")
        y, m, d = map(int, parts[0].split("-"))
        time_part = parts[1][:5] if len(parts) > 1 else ""

        # الگوریتم استاندارد (بر اساس jdf.scr.ir)
        g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
        gy = y - 1600
        gm = m - 1
        gd = d - 1

        g_day_no = 365 * gy + (gy + 3) // 4 - (gy + 99) // 100 + (gy + 399) // 400
        for i in range(gm):
            g_day_no += g_d_m[i]
        if gm > 1 and ((y % 4 == 0 and y % 100 != 0) or (y % 400 == 0)):
            g_day_no += 1
        g_day_no += gd

        j_day_no = g_day_no - 79
        j_np = j_day_no // 12053
        j_day_no %= 12053
        jy = 979 + 33 * j_np + 4 * (j_day_no // 1461)
        j_day_no %= 1461
        if j_day_no >= 366:
            jy += (j_day_no - 1) // 365
            j_day_no = (j_day_no - 1) % 365

        j_month_days = [31, 31, 31, 31, 31, 31, 30, 30, 30, 30, 30, 29]
        jm = 0
        for i in range(12):
            if j_day_no < j_month_days[i]:
                jm = i + 1
                break
            j_day_no -= j_month_days[i]
        jd = j_day_no + 1

        return f"{jy}/{jm:02d}/{jd:02d} {time_part}".strip()
    except Exception:
        return dt_str  

def _to_jalali_date(dt_str: str) -> str:
    """تاریخ شمسی بدون ساعت برای نمایش در لیست‌ها"""
    full = _to_jalali(dt_str)
    return full.split(" ")[0] if full else "—"    

def main():
    init_db()
    app = Application.builder().token(TOKEN).build()
    register_handlers(app)
    if WEBHOOK_URL:
        logger.info("Starting in WEBHOOK mode: %s", WEBHOOK_URL)
        kwargs = dict(
            listen="0.0.0.0",
            port=WEBHOOK_PORT,
            url_path=WEBHOOK_PATH,
            webhook_url=f"{WEBHOOK_URL}/{WEBHOOK_PATH}",
            drop_pending_updates=True,
        )
        if WEBHOOK_SECRET:
            kwargs["secret_token"] = WEBHOOK_SECRET
        app.run_webhook(**kwargs)
    else:
        logger.info("Starting in POLLING mode (local test)")
        app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
