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
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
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
    "🏠 املاک", "🚗 وسایل نقلیه", "📱 کالای دیجیتال",
    "🏡 خانه و آشپزخانه", "🛠 خدمات", "🧴 وسایل شخصی",
    "🎮 سرگرمی و فراغت", "💼 استخدام و کاریابی",
    "🏋️ ورزش و تناسب اندام", "💼 سایر"
]

AD_SUBCATEGORIES = {
    "🏠 املاک": [
        "اجاره مسکونی - آپارتمان", "اجاره مسکونی - خانه و ویلا",
        "فروش مسکونی - آپارتمان", "فروش مسکونی - خانه و ویلا", "فروش مسکونی - زمین و کلنگی",
        "فروش اداری و تجاری - دفتر کار، اتاق اداری و مطب", "فروش اداری و تجاری - مغازه و غرفه",
        "فروش اداری و تجاری - صنعتی، کشاورزی و تجاری",
        "اجاره اداری و تجاری - دفتر کار، اتاق اداری و مطب", "اجاره اداری و تجاری - مغازه و غرفه",
        "اجاره اداری و تجاری - صنعتی، کشاورزی و تجاری",
        "اجاره کوتاه مدت - آپارتمان و سوئیت", "اجاره کوتاه مدت - ویلا و باغ",
        "اجاره کوتاه مدت - دفتر کار و فضای آموزشی",
        "پروژه‌های ساخت و ساز - مشارکت در ساخت", "پروژه‌های ساخت و ساز - پیش‌فروش"
    ],
    "🚗 وسایل نقلیه": [
        "خودرو - سواری و وانت", "خودرو - کلاسیک", "خودرو - اجاره‌ای", "خودرو - سنگین",
        "قطعات یدکی و لوازم جانبی", "موتورسیکلت", "قایق و سایر وسایل نقلیه"
    ],
    "📱 کالای دیجیتال": [
        "موبایل و تبلت - موبایل", "موبایل و تبلت - تبلت", "موبایل و تبلت - لوازم جانبی",
        "موبایل و تبلت - سیم‌کارت",
        "رایانه - رایانه همراه", "رایانه - رایانه رومیزی", "رایانه - قطعات و لوازم جانبی",
        "رایانه - مودم و تجهیزات شبکه", "رایانه - پرینتر، اسکنر، کپی و فکس",
        "کنسول، بازی ویدئویی و آنلاین",
        "صوتی و تصویری - فیلم و موسیقی", "صوتی و تصویری - دوربین عکاسی و فیلم‌برداری",
        "صوتی و تصویری - پخش‌کننده همراه", "صوتی و تصویری - سیستم صوتی خانگی",
        "صوتی و تصویری - ویدئو و پخش‌کننده DVD", "صوتی و تصویری - تلویزیون و پروژکتور",
        "صوتی و تصویری - دوربین مداربسته", "صوتی و تصویری - سایر",
        "تلفن رومیزی"
    ],
    "🏡 خانه و آشپزخانه": [
        "لوازم خانگی برقی - یخچال و فریزر", "لوازم خانگی برقی - آب سردکن و تصفیه",
        "لوازم خانگی برقی - ماشین لباسشویی و خشک‌کن", "لوازم خانگی برقی - ماشین ظرفشویی",
        "لوازم خانگی برقی - جاروبرقی، جاروشارژی و بخارشو", "لوازم خانگی برقی - اتو و لوازم اتو",
        "لوازم خانگی برقی - آبمیوه و آب‌مرکبات‌گیر", "لوازم خانگی برقی - خردکن، آسیاب و غذاساز",
        "لوازم خانگی برقی - سماور، چای‌ساز و قهوه‌ساز", "لوازم خانگی برقی - اجاق گاز و لوازم پخت‌وپز",
        "لوازم خانگی برقی - هود", "لوازم خانگی برقی - سایر",
        "ظروف و لوازم آشپزخانه - سفره، حوله و دستمال", "ظروف و لوازم آشپزخانه - آب‌چکان و نظم‌دهنده ظروف",
        "ظروف و لوازم آشپزخانه - قوری، کتری و قهوه‌ساز دستی", "ظروف و لوازم آشپزخانه - ظروف سرو و پذیرایی",
        "ظروف و لوازم آشپزخانه - ظروف نگهدارنده، پلاستیکی و یکبارمصرف",
        "ظروف و لوازم آشپزخانه - ظروف پخت‌وپز", "ظروف و لوازم آشپزخانه - خوردنی و آشامیدنی",
        "ظروف و لوازم آشپزخانه - خیاطی و بافتنی", "ظروف و لوازم آشپزخانه - چرخ خیاطی و ریسندگی",
        "ظروف و لوازم آشپزخانه - لوازم خیاطی و بافتنی", "ظروف و لوازم آشپزخانه - متفرقه",
        "مبلمان و صنایع چوب - مبلمان خانگی و میزعسلی", "مبلمان و صنایع چوب - میز و صندلی غذاخوری",
        "مبلمان و صنایع چوب - بوفه، ویترین و کنسول", "مبلمان و صنایع چوب - کتابخانه، شلف و قفسه دیواری",
        "مبلمان و صنایع چوب - جاکفشی، کمد و دراور", "مبلمان و صنایع چوب - تخت و سرویس خواب",
        "مبلمان و صنایع چوب - میز تلفن", "مبلمان و صنایع چوب - میز تلویزیون",
        "مبلمان و صنایع چوب - میز تحریر و کامپیوتر", "مبلمان و صنایع چوب - مبلمان اداری",
        "مبلمان و صنایع چوب - صندلی و نیمکت",
        "نور و روشنایی - لوستر و چراغ آویز", "نور و روشنایی - چراغ خواب و آباژور",
        "نور و روشنایی - ریسه و چراغ تزئینی", "نور و روشنایی - لامپ و چراغ",
        "فرش، گلیم و موکت - فرش", "فرش، گلیم و موکت - تابلوفرش", "فرش، گلیم و موکت - روفرشی",
        "فرش، گلیم و موکت - پادری", "فرش، گلیم و موکت - موکت", "فرش، گلیم و موکت - گلیم، جاجیم و گبه",
        "فرش، گلیم و موکت - پشتی",
        "تشک، روتختی و رختخواب - رختخواب، بالش و پتو", "تشک، روتختی و رختخواب - تشک تختخواب",
        "تشک، روتختی و رختخواب - سرویس روتختی",
        "لوازم دکوری و تزئینی - پرده، رانر و رومیزی", "لوازم دکوری و تزئینی - آینه",
        "لوازم دکوری و تزئینی - سایت دیواری و تزئینی", "لوازم دکوری و تزئینی - تابلو، نقاشی و عکس",
        "لوازم دکوری و تزئینی - مجسمه، تندیس و ماکت", "لوازم دکوری و تزئینی - گل مصنوعی",
        "لوازم دکوری و تزئینی - گل و گیاه طبیعی", "لوازم دکوری و تزئینی - صنایع دستی و سایر",
        "تهویه، سرمایش و گرمایش - آبگرمکن، پکیج و شوفاژ", "تهویه، سرمایش و گرمایش - بخاری، هیتر و شومینه",
        "تهویه، سرمایش و گرمایش - کولر آبی", "تهویه، سرمایش و گرمایش - کولر گازی و فن‌کوئل",
        "تهویه، سرمایش و گرمایش - پنکه و تصفیه‌کننده هوا",
        "شست‌وشو و نظافت - مواد شوینده و دستمال کاغذی", "شست‌وشو و نظافت - لوازم نظافت",
        "شست‌وشو و نظافت - بندرخت و رخت‌آویز",
        "حمام و سرویس بهداشتی - لوازم حمام", "حمام و سرویس بهداشتی - لوازم سرویس بهداشتی"
    ],
    "🛠 خدمات": [
        "موتور و ماشین", "پذیرایی و مراسم", "خدمات رایانه‌ای و موبایل",
        "مالی، حسابداری و بیمه", "حمل و نقل", "پیشه و مهارت",
        "آرایشگری و زیبایی", "نظافت", "باغبانی و درختکاری", "آموزشی"
    ],
    "🧴 وسایل شخصی": [
        "کیف، کفش و لباس - کیف، کفش و کمربند", "کیف، کفش و لباس - لباس",
        "زیورآلات و اکسسوری - ساعت", "زیورآلات و اکسسوری - جواهرات", "زیورآلات و اکسسوری - بدلیجات",
        "آرایشی، بهداشتی و درمانی",
        "وسایل بچه و اسباب بازی - کفش و لباس بچه", "وسایل بچه و اسباب بازی - اسباب بازی",
        "وسایل بچه و اسباب بازی - کالسکه و لوازم جانبی", "وسایل بچه و اسباب بازی - تخت و صندلی بچه",
        "وسایل بچه و اسباب بازی - اسباب و اثاث بچه", "وسایل بچه و اسباب بازی - لوازم التحریر"
    ],
    "🎮 سرگرمی و فراغت": [
        "بلیط - کنسرت", "بلیط - تئاتر و سینما", "بلیط - کارت هدیه و تخفیف",
        "بلیط - اماکن و مسابقات ورزشی", "بلیط - ورزشی", "بلیط - اتوبوس، مترو و قطار",
        "بلیط - تور و چارتر",
        "کتاب و مجله - آموزشی", "کتاب و مجله - ادبی", "کتاب و مجله - تاریخی",
        "کتاب و مجله - مذهبی", "کتاب و مجله - مجلات",
        "دوچرخه، اسکیت و اسکوتر",
        "حیوانات - گربه", "حیوانات - موش و خرگوش", "حیوانات - خزنده", "حیوانات - پرنده",
        "حیوانات - ماهی", "حیوانات - لوازم جانبی", "حیوانات - حیوانات مزرعه", "حیوانات - سگ",
        "کلکسیون و سرگرمی - سکه، تمبر و اسکناس", "کلکسیون و سرگرمی - اشیای عتیقه",
        "آلات موسیقی - گیتار، بیس، و امپلیفایر", "آلات موسیقی - سازهای بادی",
        "آلات موسیقی - پیانو، کیبورد و آکاردئون", "آلات موسیقی - سنتی",
        "آلات موسیقی - درام و پرکاشن", "آلات موسیقی - ویولن",
        "ورزش و تناسب اندام - ورزش‌های توپی", "ورزش و تناسب اندام - کوهنوردی و کمپینگ",
        "ورزش و تناسب اندام - غواصی و ورزش‌های آبی", "ورزش و تناسب اندام - ماهیگیری",
        "ورزش و تناسب اندام - تجهیزات ورزشی", "ورزش و تناسب اندام - ورزش‌های زمستانی",
        "ورزش و تناسب اندام - اسب و تجهیزات اسب سواری",
        "اسباب بازی"
    ],
    "💼 استخدام و کاریابی": ["استخدام تمام وقت", "استخدام پاره وقت", "پروژه‌ای", "کارآموزی"],
    "🏋️ ورزش و تناسب اندام": ["تجهیزات ورزشی", "باشگاه", "مربی", "لباس ورزشی"],
    "💼 سایر": ["سایر موارد"]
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
        [InlineKeyboardButton("📢 مدیریت آگهی‌های من", callback_data="user_ads_menu")], # ← خط جدید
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
        # صاحب پروفایل: ۳ دکمه در یک ردیف
        keyboard = [[
            InlineKeyboardButton("🏠 منو اصلی", callback_data="main_menu"),
            InlineKeyboardButton("✏️ ویرایش", callback_data="profile_edit"),
            InlineKeyboardButton("🖼 نمونه‌کارها", callback_data=f"show_portfolio:{user_id}")
        ]]
    else:
        # بازدیدکننده (کارفرما): ۲ دکمه در یک ردیف
        keyboard = [[
            InlineKeyboardButton("📞 راه‌های ارتباطی", callback_data=f"show_contact:{user_id}"),
            InlineKeyboardButton("🖼 نمونه‌کارها", callback_data=f"show_portfolio:{user_id}")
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
            await update.message.reply_text("شماره معتبر وارد کنید (فقط رقم).")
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
            ...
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
        ...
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
            reply_markup=worker_search_city_keyboard(matches),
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
    user = get_or_create_user(PLATFORM, tg_uid)
    uid = user["id"]

    if data == "ignore":
        return

    if data == "pick:workersearchcity_manual":
        chosen_city = context.user_data.get("worker_search_city", "")
        if not chosen_city:
            return await q.message.reply_text("شهر نامعتبر است؛ دوباره تلاش کن.")
        # فقط اینجا درخواست افزودن به کاتالوگ ارسال شود
        await request_catalog_addition(context, uid, "city", chosen_city)
        # سپس همان منطق جستجو را اجرا کن (می‌توانید تابع مشترک بسازید)
        specialty = (context.user_data.get("worker_specialty", "") or "").strip()
        context.user_data["flow"] = None
        # ... ادامه منطق جستجو (مثل pick:workersearchcity)
        return

    if data.startswith("admin_view_user:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        user_id = int(data.split(":")[1])
        await admin_view_user(update, context, user_id)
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

        # ---------- مدیریت آگهی‌های کاربر ----------
    if data == "user_ads_menu":
        await user_ads_menu(update, context)
        return

    if data.startswith("user_edit_ad:"):
        ad_id = int(data.split(":")[1])
        await user_edit_ad_start(update, context, ad_id)
        return

    if data.startswith("user_edit_ad_field:"):
        parts = data.split(":")
        field = parts[1]       # title, desc, price, city
        ad_id = int(parts[2])

        # بررسی مالکیت آگهی
        with db_conn() as db:
            ad = db.execute("SELECT * FROM ads WHERE id=? AND user_id=?", (ad_id, uid)).fetchone()
        if not ad:
            return await q.message.reply_text("آگهی پیدا نشد یا متعلق به شما نیست.")

        context.user_data["edit_ad_id"] = ad_id
        context.user_data["edit_ad_field"] = field

        prompts = {
            "title": f"عنوان فعلی: {ad['title']}\n\nعنوان جدید را وارد کنید:",
            "desc": f"توضیحات فعلی:\n{ad['description']}\n\nتوضیحات جدید را وارد کنید:",
            "price": f"قیمت فعلی: {ad['price']}\n\nقیمت جدید را وارد کنید (یا بنویسید «توافقی»):",
            "city": f"شهر فعلی: {ad['city']}\n\nنام شهر جدید را وارد کنید:",
        }
        context.user_data["flow"] = f"user_edit_ad_{field}"
        await q.message.reply_text(prompts[field])
        return    

    if data.startswith("user_delete_ad:"):
        ad_id = int(data.split(":")[1])
        await user_delete_ad_do(update, context, ad_id)
        return    

        # ---------- مدیریت کل آگهی‌های استخدام ----------
    if data == "admin_all_jobs_menu":
        await admin_all_jobs_menu(update, context)
        return

    if data.startswith("admin_jobs_range:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        _, kind, page = data.split(":")
        await admin_jobs_by_range(update, context, kind, int(page))
        return

    if data.startswith("admin_jobs_months:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        page = int(data.split(":")[1])
        await admin_jobs_months(update, context, page)
        return

    if data.startswith("admin_jobs_month:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        _, ym, page = data.split(":")
        await admin_jobs_month_days(update, context, ym, int(page))
        return

    if data.startswith("admin_jobs_day:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        _, date_str, page = data.split(":")
        await admin_jobs_day(update, context, date_str, int(page))
        return

    if data == "admin_jobs_search":
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        await admin_jobs_search_start(update, context)
        return

    if data.startswith("admin_view_job:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        job_id = int(data.split(":")[1])
        await admin_view_job(update, context, job_id)
        return

    if data == "admin_jobs_all":
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        await admin_jobs_by_range(update, context, "all", 0)
        return    

        # ---------- مدیریت کل آگهی‌های دیوار ----------
    if data == "admin_all_ads_menu":
        await admin_all_ads_menu(update, context)
        return

    if data.startswith("admin_ads_range:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        _, kind, page = data.split(":")
        await admin_ads_by_range(update, context, kind, int(page))
        return

    if data.startswith("admin_ads_months:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        page = int(data.split(":")[1])
        await admin_ads_months(update, context, page)
        return

    if data.startswith("admin_ads_month:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        _, ym, page = data.split(":")
        await admin_ads_month_days(update, context, ym, int(page))
        return

    if data.startswith("admin_ads_day:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        _, date_str, page = data.split(":")
        await admin_ads_day(update, context, date_str, int(page))
        return

    if data == "admin_ads_search":
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        await admin_ads_search_start(update, context)
        return

    if data.startswith("admin_view_ad:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        ad_id = int(data.split(":")[1])
        await admin_view_ad(update, context, ad_id)
        return

    if data.startswith("admin_ads_all:"):
        if tg_uid != ADMIN_ID:
            return await q.message.reply_text("⛔ دسترسی ندارید.")
        await admin_ads_by_range(update, context, "all", 0)
        return


    if data.startswith("admin_reject_catalog:"):
        req_id = int(data.split(":")[1])
        with db_conn() as db:
            db.execute("UPDATE catalog_requests SET status='rejected' WHERE id=?", (req_id,))
        await q.message.reply_text(f"❌ درخواست #{req_id} رد شد.")
        return

    if data.startswith("show_contact:"):
        try:
            target_uid = int(data.split(":", 1)[1])
        except (ValueError, IndexError):
            return await q.message.reply_text("❌ شناسه کاربر نامعتبر است.")
        
        with db_conn() as db:
            target_user = db.execute("SELECT * FROM users WHERE id=?", (target_uid,)).fetchone()
        
        if not target_user:
            return await q.message.reply_text("❌ اطلاعات این کاربر پیدا نشد.")
        
        phone = target_user["phone"] or "ثبت نشده"
        telegram = target_user["telegram_username"] or "ثبت نشده"
        
        # بررسی عمومی بودن شماره و آیدی (اگر کارفرما باشد، همیشه نمایش داده می‌شود)
        phone_public = bool(target_user["phone_public"]) or (tg_uid == target_uid)
        tg_public = bool(target_user["telegram_public"]) or (tg_uid == target_uid)
        
        phone_display = phone if phone_public else "🔒 مخفی"
        tg_display = telegram if tg_public else "🔒 مخفی"
        
        contact_text = (
            f"📞 راه‌های ارتباطی:\n\n"
            f"👤 نام: {target_user['name']}\n"
            f"📞 شماره تماس: {phone_display}\n"
            f"✈️ آیدی تلگرام: {tg_display}"
        )
        
        await q.message.reply_text(contact_text)
        return

    if data.startswith("show_portfolio:"):
        try:
            target_uid = int(data.split(":", 1)[1])
        except (ValueError, IndexError):
            return await q.message.reply_text("❌ شناسه کاربر نامعتبر است.")
        
        # فراخوانی تابعی که از قبل برای نمایش نمونه‌کارها نوشته بودیم
        await show_portfolio(q.message, target_uid)
        return

    if data.startswith("view_ad_photos:"):
        ad_id = int(data.split(":")[1])
        with db_conn() as db:
            ad = db.execute(
                "SELECT a.*, u.name as user_name FROM ads a LEFT JOIN users u ON a.user_id=u.id WHERE a.id=?",
                (ad_id,)
            ).fetchone()
            photos = db.execute("SELECT file_id FROM ad_photos WHERE ad_id=? ORDER BY position", (ad_id,)).fetchall()

        if not ad:
            return await q.message.reply_text("آگهی پیدا نشد.")

        date_fa = _to_jalali(ad['created_at'])
        text = (
            f"📢 آگهی #{ad['id']}\n"
            f"📝 عنوان: {ad['title']}\n"
            f"📄 توضیحات: {ad['description']}\n"
            f"📂 دسته: {ad['category']} → {ad['subcategory']}\n"
            f"💰 قیمت: {ad['price']}\n"
            f"📍 شهر: {ad['city']}" + (f" - {ad['neighborhood']}" if ad.get('neighborhood') else "") + "\n"
            f"📞 تماس: {ad['contact_phone'] or '—'}\n"
            f"✈️ تلگرام: {ad['contact_telegram'] or '—'}\n"
            f"📅 تاریخ ثبت: {date_fa}"
        )

        photo_ids = [p["file_id"] for p in photos]
        if not photo_ids:
            await q.message.reply_text(text + "\n\n📷 این آگهی عکسی ندارد.")
        elif len(photo_ids) == 1:
            await q.message.reply_photo(photo=photo_ids[0], caption=text)
        else:
            from telegram import InputMediaPhoto
            media_group = [InputMediaPhoto(media=p, caption=text if i == 0 else "") for i, p in enumerate(photo_ids)]
            await q.message.reply_media_group(media=media_group)
        return

    if data == "ad_add_photo":
        context.user_data["flow"] = "ad_confirm"
        preview = _ad_preview(context.user_data)
        keyboard = [
            [InlineKeyboardButton("✅ تأیید و ثبت آگهی", callback_data="confirm_ad")],
            [InlineKeyboardButton("❌ لغو", callback_data="cancel_flow")],
        ]
        await q.message.reply_text(preview, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)
        return

    if data == "ad_skip_photo":
        context.user_data["flow"] = "ad_confirm"
        preview = _ad_preview(context.user_data)
        keyboard = [
            [InlineKeyboardButton("✅ تأیید و ثبت آگهی", callback_data="confirm_ad")],
            [InlineKeyboardButton("❌ لغو", callback_data="cancel_flow")],
        ]
        await q.message.reply_text(preview, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=None)
        return
    # ---------- ناوبری ----------
    if data == "back_to_ad_categories":
        context.user_data["flow"] = "ad_category"
        await q.message.reply_text(
            "لطفاً دسته‌بندی آگهی خود را انتخاب کنید:",
            reply_markup=ad_category_keyboard(),
        )
        return

    if data == "main_menu":
        await start(update, context)
        return

    if data == "cancel_flow":
        context.user_data.pop("flow", None)
        await q.message.reply_text("عملیات لغو شد.", reply_markup=main_keyboard(tg_uid))
        return

    # ---------- ثبت‌نام ----------
    if data == "register_profile":
        if user and user["name"] and user["country"] and user["city"]:
            await q.message.reply_text("شما قبلاً پروفایل خود را تکمیل کرده‌اید.")
            return
        context.user_data.clear()
        # اگر کاربر از قبل نقش نداشت، از طریق دکمه‌های اصلی تعیین می‌شود
        # اما اگر مستقیم روی ثبت‌نام کلیک کرد، پیش‌فرض worker است.
        if not context.user_data.get("reg_role"):
            context.user_data["reg_role"] = "worker" 
        context.user_data["flow"] = "register_name"
        await q.message.reply_text("برای ساخت پروفایل، نام و نام خانوادگی خود را بنویسید:")
        return

    if data == "my_profile":
        if not user or not user["name"]:
            await q.message.reply_text(
                "برای مشاهده پروفایل، ابتدا باید پروفایل خود را تکمیل کنید:",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("📝 تکمیل پروفایل", callback_data="register_profile")
                ]]),
            )
            return
        await send_profile(q.message, uid, owner_view=True)
        return

    if data == "profile_edit":
        await show_edit_menu(q.message)
        return

    if data == "preview_resume":
        if not user:
            return await q.message.reply_text("ابتدا پروفایلت را بساز.")
        await send_profile(q.message, uid, owner_view=True)
        return

    if data == "profile_change_photo":
        context.user_data["flow"] = "profile_photo"
        await q.message.reply_text("عکس جدید پروفایلت را به‌صورت عکس ارسال کن.")
        return

    if data == "profile_add_sample":
        context.user_data["flow"] = "portfolio_caption"
        await q.message.reply_text("توضیح کوتاهی برای نمونه‌کارت بنویس:")
        return

    if data == "delete_profile_confirm":
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("⚠️ بله، مطمئنم. پروفایلم را حذف کن", callback_data="delete_profile_do")],
            [InlineKeyboardButton("❌ انصراف", callback_data="profile_edit")]
        ])
        await q.message.reply_text(
            "آیا از حذف کامل پروفایل خود مطمئن هستید؟\n"
            "با این کار تمام اطلاعات، تخصص‌ها و نمونه‌کارهای شما پاک می‌شود و قابل بازگشت نیست!",
            reply_markup=keyboard
        )
        return

    if data == "delete_profile_do":
        try:
            with db_conn() as db:
                # ۱. حذف آگهی‌های کاربر و عکس‌هایشان
                ad_ids = [r["id"] for r in db.execute("SELECT id FROM ads WHERE user_id=?", (uid,)).fetchall()]
                for ad_id in ad_ids:
                    db.execute("DELETE FROM ad_photos WHERE ad_id=?", (ad_id,))
                db.execute("DELETE FROM ads WHERE user_id=?", (uid,))
                
                # ۲. حذف آگهی‌های استخدام کاربر و درخواست‌های همکاری مرتبط
                job_ids = [r["id"] for r in db.execute("SELECT id FROM jobs WHERE employer_id=?", (uid,)).fetchall()]
                for job_id in job_ids:
                    db.execute("DELETE FROM applications WHERE job_id=?", (job_id,))
                db.execute("DELETE FROM jobs WHERE employer_id=?", (uid,))
                
                # ۳. حذف درخواست‌های همکاری که این کاربر به عنوان متقاضی ثبت کرده
                db.execute("DELETE FROM applications WHERE applicant_id=?", (uid,))
                
                # ۴. حذف تخصص‌ها و نمونه‌کارها (اگر ON DELETE CASCADE ندارند)
                db.execute("DELETE FROM specialties WHERE user_id=?", (uid,))
                db.execute("DELETE FROM portfolio WHERE user_id=?", (uid,))
                
                # ۵. حذف اتصال پلتفرم‌ها
                db.execute("DELETE FROM platform_accounts WHERE user_id=?", (uid,))
                
                # ۶. در نهایت حذف خود کاربر
                db.execute("DELETE FROM users WHERE id=?", (uid,))
            
            context.user_data.clear()
            await q.message.reply_text(
                "✅ پروفایل شما با موفقیت حذف شد.\n"
                "برای ساخت پروفایل جدید، دستور /start را بزنید.",
                reply_markup=None
            )
        except Exception as e:
            logger.exception("Error deleting profile: %s", e)
            await q.message.reply_text(f"❌ خطا در حذف پروفایل: {e}")
        return

    if data == "portfolio_manage":
        with db_conn() as db:
            rows = db.execute(
                "SELECT id,caption FROM portfolio WHERE user_id=? "
                "AND caption!='__profile_photo__' ORDER BY id DESC",
                (uid,),
            ).fetchall()
        if not rows:
            await q.message.reply_text(
                "هنوز نمونه‌کاری ثبت نکرده‌ای.", reply_markup=profile_edit_keyboard(),
            )
            return
        buttons = [
            [InlineKeyboardButton(f"✏️ {r['caption'][:35] or 'نمونه‌کار'}",
                                  callback_data=f"sample_edit:{r['id']}"),
             InlineKeyboardButton("🗑 حذف", callback_data=f"sample_delete:{r['id']}")]
            for r in rows
        ]
        buttons.append([InlineKeyboardButton("↩️ بازگشت", callback_data="profile_edit")])
        await q.message.reply_text(
            "نمونه‌کار موردنظر را ویرایش یا حذف کن:",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    if data.startswith("sample_edit:"):
        sample_id = int(data.split(":", 1)[1])
        with db_conn() as db:
            row = db.execute(
                "SELECT id FROM portfolio WHERE id=? AND user_id=? "
                "AND caption!='__profile_photo__'",
                (sample_id, uid),
            ).fetchone()
        if not row:
            return await q.message.reply_text("نمونه‌کار پیدا نشد.")
        context.user_data["edit_sample_id"] = sample_id
        context.user_data["flow"] = "edit_sample_caption"
        await q.message.reply_text("توضیحات جدید این نمونه‌کار را بنویس:")
        return

    if data.startswith("sample_delete:"):
        sample_id = int(data.split(":", 1)[1])
        with db_conn() as db:
            db.execute(
                "DELETE FROM portfolio WHERE id=? AND user_id=? "
                "AND caption!='__profile_photo__'",
                (sample_id, uid),
            )
        await q.message.reply_text("✅ نمونه‌کار حذف شد.")
        return

    # ---------- ویرایش پروفایل ----------
    if data.startswith("edit:"):
        field = data.split(":", 1)[1]
        if field in ("name", "resume"):
            context.user_data["flow"] = f"edit_{field}"
            prompts = {
                "name": "نام و نام خانوادگی جدید را بنویس:",
                "resume": "توضیحات و سوابق کاری جدید را بنویسید:\n⚠️ توضیحات قبلی حذف می‌شود.",
            }
            await q.message.reply_text(prompts[field])
        elif field == "phone":
            context.user_data["flow"] = "edit_phone"
            buttons = [
                [InlineKeyboardButton("🗑 حذف شماره تلفن", callback_data="skip_edit_phone")],
            ]
            await q.message.reply_text(
                "شماره تلفن جدید را بنویسید\nیا از موارد زیر انتخاب کنید:",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
        elif field == "telegram":
            context.user_data["flow"] = "edit_telegram"
            buttons = []
            if q.from_user.username:
                buttons.append([InlineKeyboardButton(
                    f"ثبت آیدی من: @{q.from_user.username}",
                    callback_data="use_my_edit_telegram",
                )])
            buttons.append([InlineKeyboardButton(
                "🗑 حذف آیدی تلگرام", callback_data="skip_edit_telegram")])
            await q.message.reply_text(
                "آیدی تلگرام جدید را وارد کنید\nیا از موارد زیر انتخاب کنید:",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
        elif field == "country":
            await q.message.reply_text(
                "کشور را انتخاب کن:",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("🇮🇷 ایران", callback_data="editcountry:ایران"),
                    InlineKeyboardButton("🇦🇫 افغانستان", callback_data="editcountry:افغانستان"),
                ]]),
            )
        elif field == "city":
            context.user_data["flow"] = "edit_city_search"
            await q.message.reply_text("نام شهر را تایپ کن؛ سپس شهرهای پیشنهادی را انتخاب کن:")
        elif field == "specialties":
            context.user_data["flow"] = "edit_specialty_search"
            await q.message.reply_text("نام تخصص را تایپ کن؛ از فهرست پیشنهادی انتخاب کن:")
        return

    if data == "use_my_edit_telegram":
        username = f"@{q.from_user.username}"
        with db_conn() as db:
            db.execute("UPDATE users SET telegram_username=? WHERE id=?", (username, uid))
        context.user_data.pop("flow", None)
        await q.message.reply_text(f"✅ آیدی تلگرام روی «{username}» تنظیم شد.")
        await show_edit_menu(q.message)
        return

    if data == "skip_edit_phone":
        with db_conn() as db:
            db.execute("UPDATE users SET phone='' WHERE id=?", (uid,))
        context.user_data.pop("flow", None)
        await q.message.reply_text("✅ شماره تلفن حذف شد.")
        await show_edit_menu(q.message)
        return

    if data == "skip_edit_telegram":
        with db_conn() as db:
            db.execute("UPDATE users SET telegram_username='' WHERE id=?", (uid,))
        context.user_data.pop("flow", None)
        await q.message.reply_text("✅ آیدی تلگرام حذف شد.")
        await show_edit_menu(q.message)
        return

    if data.startswith("editcountry:"):
        country = data.split(":", 1)[1]
        with db_conn() as db:
            db.execute("UPDATE users SET country=? WHERE id=?", (country, uid))
        context.user_data["flow"] = "edit_city_search"
        await q.message.reply_text(
            f"کشور {country} ثبت شد.\nحالا نام شهر را تایپ کن."
        )
        return

    if data.startswith("pick:editcity:") or data.startswith("pick:editspecialty:"):
        kind, raw_idx = data.split(":")[1:]
        idx = int(raw_idx)
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این فهرست منقضی شده؛ دوباره تلاش کن.")
        chosen = values[idx]
        if kind == "editcity":
            with db_conn() as db:
                db.execute("UPDATE users SET city=? WHERE id=?", (chosen, uid))
            context.user_data.pop("flow", None)
            await q.message.reply_text(f"✅ شهر روی «{chosen}» تنظیم شد.")
        else:
            current = get_specialties(uid)
            if chosen not in current:
                current.append(chosen)
            current = current[:MAX_SPECIALTIES]
            with db_conn() as db:
                db.execute("DELETE FROM specialties WHERE user_id=?", (uid,))
                for pos, title in enumerate(current, start=1):
                    db.execute(
                        "INSERT OR IGNORE INTO specialties(user_id,title,position) VALUES(?,?,?)",
                        (uid, title, pos),
                    )
            context.user_data.pop("flow", None)
            await q.message.reply_text(f"✅ تخصص «{chosen}» ثبت شد.")
        await show_edit_menu(q.message)
        return

    # ---------- انتخاب زبان ----------
    if data.startswith("set_lang:"):
        lang = data.split(":")[1]
        
        if lang != "fa":
            await q.message.reply_text(
                "⏳ این زبان هنوز در دسترس نیست.\n"
                "🌍 پشتیبانی از زبان‌های بیشتر به‌تدریج اضافه می‌شود.\n"
                "در حال حاضر زبان شما روی فارسی تنظیم شد."
            )
            lang = "fa"
        else:
            await q.message.reply_text("زبان شما به فارسی تنظیم شد. ✅")

        with db_conn() as db:
            db.execute("UPDATE users SET language=? WHERE id=?", (lang, uid))
        
        context.user_data["flow"] = "register_nationality"
        await q.message.reply_text(
            "لطفاً کشور مبدأ یا ملیت خود را انتخاب کنید:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🇮🇷 ایران", callback_data="pick:nationality:ایران")],
                [InlineKeyboardButton("🇦🇫 افغانستان", callback_data="pick:nationality:افغانستان")],
                [InlineKeyboardButton("🇹🇯 تاجیکستان", callback_data="pick:nationality:تاجیکستان")],
                [InlineKeyboardButton("🇵🇰 پاکستان", callback_data="pick:nationality:پاکستان")],
                [InlineKeyboardButton("🇮🇶 عراق", callback_data="pick:nationality:عراق")],
            ])
        )
        return

    # ---------- انتخاب ملیت ----------
    if data.startswith("pick:nationality:"):
        parts = data.split(":", 2)
        nat = parts[2] if len(parts) > 2 else ""
        
        context.user_data["reg_nationality"] = nat
        context.user_data["flow"] = "register_country"
        
        await q.message.reply_text(
            f"ملیت «{nat}» ثبت شد.\n\nکشور محل سکونت خود را انتخاب کنید:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🇮🇷 ایران", callback_data="pick:country:ایران")],
                [InlineKeyboardButton("🇦🇫 افغانستان", callback_data="pick:country:افغانستان")],
                [InlineKeyboardButton("🇹🇯 تاجیکستان", callback_data="pick:country:تاجیکستان")],
                [InlineKeyboardButton("🇵🇰 پاکستان", callback_data="pick:country:پاکستان")],
                [InlineKeyboardButton("🇮🇶 عراق", callback_data="pick:country:عراق")],
            ])
        )
        return

    # ---------- انتخاب کشور ----------
    if data.startswith("pick:country:"):
        parts = data.split(":", 2)
        country = parts[2] if len(parts) > 2 else ""
        
        context.user_data["reg_country"] = country
        context.user_data["flow"] = "register_city_search"
        
        await q.message.reply_text(
            f"کشور «{country}» ثبت شد.\n\n"
            f"نام شهر محل سکونت خود را بنویسید:"
        )
        return

    # ---------- انتخاب شهر ----------
    if data.startswith("pick:city:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        chosen = values[idx]
        country = context.user_data.get("reg_country", "")
        context.user_data["reg_city"] = chosen
        
        with db_conn() as db:
            exists = db.execute(
                "SELECT 1 FROM catalog_cities WHERE country=? AND name=?",
                (country, chosen),
            ).fetchone()
        
        if not exists:
            with db_conn() as db:
                cur = db.execute(
                    "INSERT INTO catalog_requests(user_id,kind,country,category,value) VALUES(?,?,?,?,?)",
                    (uid, "city", country, "", chosen),
                )
                req_id = cur.lastrowid
            if ADMIN_ID:
                try:
                    await context.bot.send_message(
                        ADMIN_ID,
                        f"درخواست افزودن شهر: {chosen}\nشناسه درخواست: {req_id}",
                        reply_markup=InlineKeyboardMarkup([[
                            InlineKeyboardButton("✅ تأیید و افزودن", callback_data=f"approve_catalog:{req_id}")
                        ]]),
                    )
                except Exception:
                    logger.exception("admin notify failed")
        
        context.user_data.pop("last_choices", None)
        context.user_data["reg_specialties"] = []
        
        role = context.user_data.get("reg_role", "worker")
        
        if role == "employer":
            context.user_data["flow"] = "register_phone"
            buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_reg_phone")]]
            user_phone = user["phone"] if user and user["phone"] else ""
            if user_phone:
                buttons.append([InlineKeyboardButton(f"ثبت شماره من: {user_phone}", callback_data="use_my_reg_phone")])
            await q.message.reply_text(
                f"شهر «{chosen}» ثبت شد.\n\n"
                "شماره تماس خود را بنویسید (اختیاری):",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
        else:
            context.user_data["flow"] = "register_specialty_search"
            await q.message.reply_text(
                f"شهر «{chosen}» ثبت شد.\n\n"
                "شغل یا تخصص خود را بنویسید:"
            )
        return

    # ---------- انتخاب تخصص ----------
    if data.startswith("pick:specialty:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        chosen = values[idx]
        specs = context.user_data.setdefault("reg_specialties", [])
        if chosen not in specs:
            specs.append(chosen)
        with db_conn() as db:
            exists = db.execute(
                "SELECT 1 FROM catalog_specialties WHERE name=?", (chosen,)
            ).fetchone()
        if not exists:
            with db_conn() as db:
                cur = db.execute(
                    "INSERT INTO catalog_requests(user_id,kind,country,category,value) VALUES(?,?,?,?,?)",
                    (uid, "specialty", "", context.user_data.get("reg_category", "عمومی"), chosen),
                )
                req_id = cur.lastrowid
            if ADMIN_ID:
                try:
                    await context.bot.send_message(
                        ADMIN_ID,
                        f"درخواست افزودن تخصص: {chosen}\nشناسه: {req_id}",
                        reply_markup=InlineKeyboardMarkup([[
                            InlineKeyboardButton("✅ تأیید", callback_data=f"approve_catalog:{req_id}")
                        ]]),
                    )
                except Exception:
                    logger.exception("admin notify failed")
        await q.message.reply_text(
            f"✅ تخصص «{chosen}» اضافه شد.\n\n"
            "تخصص دیگری بنویسید یا دکمه پایان را بزنید:",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ پایان ثبت مهارت‌ها", callback_data="finish_specialties")
            ]]),
        )
        context.user_data["flow"] = "register_specialty_search"
        return

    if data == "finish_specialties":
        if not context.user_data.get("reg_specialties"):
            return await q.message.reply_text(
                "شما هنوز هیچ تخصصی ثبت نکرده‌اید. لطفاً حداقل یک تخصص وارد کنید."
            )
        context.user_data.pop("last_choices", None)
        context.user_data["flow"] = "register_phone"
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_reg_phone")]]
        user_phone = user["phone"] if user and user["phone"] else ""
        if user_phone:
            buttons.append([InlineKeyboardButton(f"ثبت شماره من: {user_phone}", callback_data="use_my_reg_phone")])
        await q.message.reply_text(
            "شماره تماس خود را بنویسید (اختیاری):",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return
        
    if data == "use_my_reg_phone":
        context.user_data["reg_phone"] = user["phone"]
        context.user_data["flow"] = "register_phone_visibility"
        await q.message.reply_text(
            "نحوه نمایش شماره تماس را انتخاب کنید:",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🌐 عمومی", callback_data="privacy:phone:1"),
                InlineKeyboardButton("🔒 مخفی", callback_data="privacy:phone:0"),
            ]]),
        )
        return

    if data == "skip_reg_phone":
        context.user_data["reg_phone"] = ""
        context.user_data["reg_phone_public"] = 1
        context.user_data["flow"] = "register_telegram"
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_reg_telegram")]]
        if q.from_user.username:
            buttons.append([InlineKeyboardButton(
                f"ثبت آیدی من: @{q.from_user.username}",
                callback_data="use_my_reg_telegram",
            )])
        await q.message.reply_text(
            "آیدی تلگرام خود را وارد کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    if data.startswith("privacy:phone:"):
        val = int(data.split(":")[2])
        context.user_data["reg_phone_public"] = val
        context.user_data["flow"] = "register_telegram"
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_reg_telegram")]]
        if q.from_user.username:
            buttons.append([InlineKeyboardButton(
                f"ثبت آیدی من: @{q.from_user.username}",
                callback_data="use_my_reg_telegram",
            )])
        await q.message.reply_text(
            "آیدی تلگرام خود را وارد کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    if data == "skip_reg_telegram":
        context.user_data["reg_telegram"] = ""
        context.user_data["reg_telegram_public"] = 1
        context.user_data["flow"] = "register_resume"
        await q.message.reply_text("توضیحات و سوابق کاری خود را بنویسید:")
        return

    if data == "use_my_reg_telegram":
        context.user_data["reg_telegram"] = f"@{q.from_user.username}"
        context.user_data["flow"] = "register_telegram_visibility"
        await q.message.reply_text(
            "آیدی تلگرامت چگونه نمایش داده شود؟",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🌐 عمومی", callback_data="privacy:telegram:1"),
                InlineKeyboardButton("🔒 مخفی", callback_data="privacy:telegram:0"),
            ]]),
        )
        return

    if data.startswith("privacy:telegram:"):
        val = int(data.split(":")[2])
        context.user_data["reg_telegram_public"] = val
        context.user_data["flow"] = "register_resume"
        await q.message.reply_text("توضیحات و سوابق کاری خود را بنویسید:")
        return

    # ---------- ثبت آگهی (دیوار) ----------
    if data == "new_ad":
        context.user_data.clear()
        context.user_data["flow"] = "ad_category"
        await q.message.reply_text(
            "لطفاً دسته‌بندی آگهی خود را انتخاب کنید:",
            reply_markup=ad_category_keyboard(),
        )
        return

    if data.startswith("adcat:"):
        idx = int(data.split(":")[1])
        cat = AD_CATEGORIES[idx]
        context.user_data["ad_category"] = cat

        # ✅ اگر دسته «استخدام و کاریابی» انتخاب شد، مستقیم به مسیر آگهی استخدام برو
        if "استخدام و کاریابی" in cat:
            context.user_data["ad_subcategory"] = "استخدام و کاریابی"
            context.user_data["flow"] = "job_title"
            await q.message.reply_text(
                "۱_ عنوان آگهی استخدام را بنویسید:\n"
                "مثلاً: «استخدام جوشکار آرگون»، «استخدام منشی خانم»"
            )
            return

        if idx == len(AD_CATEGORIES) - 1 or "سایر" in cat:
            context.user_data["ad_subcategory"] = "سایر موارد"
            context.user_data["flow"] = "ad_title"
            await q.message.reply_text("عنوان آگهی خود را وارد کنید:")
            return

        context.user_data["flow"] = "ad_subcategory"
        await q.message.reply_text(
            f"دسته «{cat}» انتخاب شد. حالا زیردسته را انتخاب کنید:",
            reply_markup=ad_subcategory_keyboard(cat),
        )
        return

    if data.startswith("adsub:"):
        idx = int(data.split(":")[1])
        cat = context.user_data.get("ad_category")
        sub = AD_SUBCATEGORIES[cat][idx]
        context.user_data["ad_subcategory"] = sub
        context.user_data["flow"] = "ad_title"
        await q.message.reply_text(
            f"✅ زیردسته «{sub}» انتخاب شد.\n\nحالا عنوان آگهی خود را وارد کنید:"
        )
        return

    if data == "adcity_manual":
        city_name = context.user_data.get("ad_city_manual", "").strip()
        if not city_name:
            return await q.message.reply_text("❌ شهر مشخص نشد. لطفاً دوباره امتحان کنید.")

        context.user_data["ad_city"] = city_name
        context.user_data["flow"] = "ad_neighborhood"

        # ارسال درخواست به ادمین اگر شهر جدید باشد
        with db_conn() as db:
            exists = db.execute(
                "SELECT 1 FROM catalog_cities WHERE name=?",
                (city_name,),
            ).fetchone()
            if not exists:
                cur = db.execute(
                    "INSERT INTO catalog_requests(user_id,kind,country,category,value) VALUES(?,?,?,?,?)",
                    (uid, "city", "", "", city_name),
                )
                req_id = cur.lastrowid
                if ADMIN_ID:
                    try:
                        await context.bot.send_message(
                            ADMIN_ID,
                            f"درخواست افزودن شهر: {city_name}\nشناسه درخواست: {req_id}",
                            reply_markup=InlineKeyboardMarkup([[
                                InlineKeyboardButton("✅ تأیید و افزودن", callback_data=f"approve_catalog:{req_id}")
                            ]]),
                        )
                    except Exception:
                        logger.exception("admin notify failed")

        await q.message.reply_text(
            f"✅ شهر «{city_name}» ثبت شد.\n\n"
            f"نام محله را بنویسید (حداکثر ۲۰ کاراکتر):"
        )
        return

    if data.startswith("pick:adcity:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        chosen_city = values[idx]
        context.user_data["ad_city"] = chosen_city
        context.user_data["flow"] = "ad_neighborhood"
        context.user_data.pop("last_choices", None)

        await q.message.reply_text(
            f"✅ شهر «{chosen_city}» ثبت شد.\n\n"
            f"نام محله را بنویسید (حداکثر ۲۰ کاراکتر):"
        )
        return
    if data == "skip_ad_phone":
        context.user_data["ad_phone"] = ""
        context.user_data["flow"] = "ad_telegram"
        buttons = []
        if q.from_user.username:
            buttons.append([InlineKeyboardButton(
                f"ثبت آیدی من: @{q.from_user.username}",
                callback_data="use_my_ad_telegram"
            )])
            await q.message.reply_text(
                "چون شماره تلفن را ثبت نکردید، لطفاً آیدی تلگرام خود را وارد کنید:",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
        else:
            await q.message.reply_text(
                "چون شماره تلفن را ثبت نکردید و آیدی تلگرام هم ندارید، لطفاً آیدی تلگرام خود را به‌صورت دستی وارد کنید (مثلاً @username) یا بنویسید «ندارم»:"
            )
        return
    if data == "use_my_ad_phone":
        context.user_data["ad_phone"] = user["phone"] if user else ""
        context.user_data["flow"] = "ad_telegram"
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_ad_telegram")]]
        if q.from_user.username:
            buttons.append([InlineKeyboardButton(f"ثبت آیدی من: @{q.from_user.username}", callback_data="use_my_ad_telegram")])
        await q.message.reply_text(
            "آیدی تلگرام خود را وارد کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    if data == "skip_ad_telegram":
        context.user_data["ad_telegram"] = ""
        context.user_data["flow"] = "ad_photo"
        
        await q.message.reply_text(
            "📷 لطفاً عکس آگهی خود را ارسال کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("رد کردن و ادامه", callback_data="ad_skip_photo")
            ]])
        )
        return

    if data == "use_my_ad_telegram":
        username = q.from_user.username
        context.user_data["ad_telegram"] = f"@{username}" if username else ""
        context.user_data["flow"] = "ad_photo"
        
        await q.message.reply_text(
            "📷 لطفاً عکس آگهی خود را ارسال کنید (اختیاری):",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("رد کردن و ادامه", callback_data="ad_skip_photo")
            ]])
        )
        return 
        
    if data == "confirm_ad":
        d = context.user_data
        ad_phone = (d.get("ad_phone", "") or "").strip()
        ad_telegram = (d.get("ad_telegram", "") or "").strip()
        ad_photos = d.get("ad_photos", [])
        
        try:
            with db_conn() as db:
                # ۱. ذخیره آگهی در جدول اصلی
                cur = db.execute(
                    "INSERT INTO ads(user_id, category, subcategory, title, description, price, city, neighborhood, contact_phone, contact_telegram, status) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,'pending')",
                    (uid, d.get("ad_category", "نامشخص"), d.get("ad_subcategory", "نامشخص"),
                     d.get("ad_title", "بدون عنوان"), d.get("ad_description", "بدون توضیحات"),
                     d.get("ad_price", "توافقی"), d.get("ad_city", "نامشخص"),
                     d.get("ad_neighborhood", ""),
                     ad_phone, ad_telegram),
                )
                ad_id = cur.lastrowid
                
                # ۲. ذخیره عکس‌ها در جدول ad_photos
                for pos, photo_id in enumerate(ad_photos, start=1):
                    db.execute("INSERT INTO ad_photos(ad_id, file_id, position) VALUES(?,?,?)", (ad_id, photo_id, pos))
        except Exception as e:
            logger.exception("DB error saving ad: %s", e)
            await q.message.reply_text(f"❌ خطا در ذخیره آگهی: {e}")
            return

        if ADMIN_ID:
            city = d.get('ad_city', '') or ''
            neighborhood = d.get('ad_neighborhood', '') or ''
            location = f"{city} - {neighborhood}" if neighborhood else city
            admin_text = (
                f"📢 <b>آگهی جدید برای تأیید</b>\n\n"
                f"🆔 <code>{ad_id}</code>\n"
                f"👤 {html.escape(q.from_user.full_name)} (ID: <code>{tg_uid}</code>)\n"
                f"📂 {html.escape(d.get('ad_category',''))} - {html.escape(d.get('ad_subcategory',''))}\n"
                f"📝 {html.escape(d.get('ad_title',''))}\n"
                f"📄 {html.escape(d.get('ad_description',''))}\n"
                f"💰 {html.escape(d.get('ad_price',''))}\n"
                f"📍 {html.escape(location)}\n"
                f"📞 {html.escape(ad_phone or 'ثبت نشده')}\n"
                f"✈️ {html.escape(ad_telegram or 'ثبت نشده')}\n"
            )
            admin_kb = InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ تأیید و انتشار", callback_data=f"approve_ad:{ad_id}"),
                InlineKeyboardButton("❌ رد آگهی", callback_data=f"reject_ad:{ad_id}"),
            ]])
            try:
                # اگر عکس داشت، اول عکس‌ها را به صورت آلبوم می‌فرستیم
                if ad_photos:
                    from telegram import InputMediaPhoto
                    media_group = [InputMediaPhoto(media=p, caption=admin_text if i == 0 else "", parse_mode="HTML") for i, p in enumerate(ad_photos)]
                    await context.bot.send_media_group(chat_id=ADMIN_ID, media=media_group)
                    # سپس دکمه‌های تایید را جداگانه می‌فرستیم (چون روی آلبوم نمی‌شود دکمه گذاشت)
                    await context.bot.send_message(chat_id=ADMIN_ID, text="آیا این آگهی را تأیید می‌کنید؟", reply_markup=admin_kb)
                else:
                    await context.bot.send_message(chat_id=ADMIN_ID, text=admin_text, reply_markup=admin_kb, parse_mode="HTML")
            except Exception:
                logger.exception("Failed to send ad %s to admin", ad_id)

        context.user_data.clear()
        # غیرفعال کردن دکمه‌های پیام قبلی (حذف کیبورد)
        try:
            await q.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await q.message.reply_text(
            "✅ آگهی شما ثبت شد و برای بررسی به اپراتور ارسال شد.\n"
            "پس از تأیید، آگهی شما منتشر خواهد شد.",
            reply_markup=main_keyboard(tg_uid),
        )
        return
    # ---------- تأیید/رد آگهی توسط مدیر ----------
    if data.startswith("approve_ad:") or data.startswith("reject_ad:"):
        if not ADMIN_ID or tg_uid != ADMIN_ID:
            return await q.message.reply_text("شما اجازه انجام این عملیات را ندارید.")
        action, raw_id = data.split(":", 1)
        ad_id = int(raw_id)
        new_status = "approved" if action == "approve_ad" else "rejected"
        with db_conn() as db:
            db.execute("UPDATE ads SET status=? WHERE id=?", (new_status, ad_id))
            ad = db.execute(
                "SELECT a.title, a.category, a.city, pa.platform, pa.platform_uid FROM ads a JOIN platform_accounts pa ON pa.user_id=a.user_id WHERE a.id=? AND pa.platform=?",
                (ad_id, PLATFORM),
            ).fetchone()
        if ad:
            try:
                if action == "approve_ad":
                    await context.bot.send_message(chat_id=ad["platform_uid"], text=f"✅ آگهی شما با عنوان «{ad['title']}» تأیید و منتشر شد.\n📍 {ad['category']} - {ad['city']}")
                else:
                    await context.bot.send_message(chat_id=ad["platform_uid"], text=f"❌ متأسفانه آگهی شما با عنوان «{ad['title']}» رد شد.\nبرای اطلاعات بیشتر با پشتیبانی تماس بگیرید.")
            except Exception:
                logger.exception("Could not notify ad owner")
        await q.message.reply_text(f"{'✅ تأیید' if action == 'approve_ad' else '❌ رد'} آگهی شماره {ad_id} انجام شد.")
        return

    # ---------- تأیید/رد آگهی استخدام ----------
    if data.startswith("approve_job:"):
        if not ADMIN_ID or tg_uid != ADMIN_ID:
            return await q.message.reply_text("شما اجازه انجام این عملیات را ندارید.")
        job_id = int(data.split(":", 1)[1])
        with db_conn() as db:
            db.execute("UPDATE jobs SET status='open' WHERE id=?", (job_id,))
            job = db.execute("SELECT employer_id, title, specialty, city, headcount, cooperation, wage, description, contact_phone FROM jobs WHERE id=?", (job_id,)).fetchone()
            employer_tg = db.execute("SELECT platform_uid FROM platform_accounts WHERE user_id=? AND platform=?", (job["employer_id"], PLATFORM)).fetchone() if job else None
            recipients = db.execute(
                "SELECT DISTINCT pa.platform_uid FROM platform_accounts pa JOIN users u ON u.id=pa.user_id JOIN specialties s ON s.user_id=u.id WHERE lower(u.city)=lower(?) AND lower(s.title) LIKE lower(?) AND u.id != ? AND pa.platform=?",
                (job["city"], f"%{job['specialty']}%", job["employer_id"], PLATFORM),
            ).fetchall() if job else []
        if not job:
            return await q.message.reply_text("آگهی پیدا نشد.")
        if employer_tg:
            try:
                await context.bot.send_message(chat_id=employer_tg["platform_uid"], text=f"✅ آگهی استخدام شما با عنوان «{job['title']}» تأیید و منتشر شد.\n📍 {job['city']} — {job['specialty']}")
            except Exception:
                logger.exception("notify employer failed")

        notice = (
            f"📢 آگهی جدید همراه\n\n"
            f"عنوان: {html.escape(job['title'])}\n"
            f"تخصص: {html.escape(job['specialty'])}\n"
            f"شهر: {html.escape(job['city'])}\n"
            f"تعداد نیرو: {job['headcount']}\n"
            f"همکاری: {html.escape(job['cooperation'])}\n"
            f"دستمزد: {html.escape(job['wage'])}\n"
        )
        if job["contact_phone"]:
            safe = html.escape(job["contact_phone"])
            href = re.sub(r"[^\d+]", "", job["contact_phone"])
            notice += f"📞 شماره تماس: <a href='tel:{href}'>{safe}</a>\n"
        notice += f"\nشرح: {html.escape(job['description'])}"

        sent = 0
        for row in recipients:
            try:
                await context.bot.send_message(chat_id=row["platform_uid"], text=notice, parse_mode="HTML")
                sent += 1
            except Exception:
                logger.exception("notify user failed")
        await q.message.reply_text(f"✅ آگهی شماره {job_id} تأیید و منتشر شد.\nپیام برای {sent} عضو مرتبط ارسال شد.")
        return

    if data.startswith("reject_job:"):
        if not ADMIN_ID or tg_uid != ADMIN_ID:
            return await q.message.reply_text("شما اجازه انجام این عملیات را ندارید.")
        job_id = int(data.split(":", 1)[1])
        with db_conn() as db:
            db.execute("UPDATE jobs SET status='rejected' WHERE id=?", (job_id,))
            row = db.execute("SELECT j.title, pa.platform_uid FROM jobs j JOIN platform_accounts pa ON pa.user_id=j.employer_id WHERE j.id=? AND pa.platform=?", (job_id, PLATFORM)).fetchone()
        if row:
            try:
                await context.bot.send_message(chat_id=row["platform_uid"], text=f"❌ متأسفانه آگهی استخدام شما با عنوان «{row['title']}» رد شد.\nبرای اطلاعات بیشتر با پشتیبانی تماس بگیرید.")
            except Exception:
                logger.exception("notify employer failed")
        await q.message.reply_text(f"❌ آگهی شماره {job_id} رد شد.")
        return

    # ---------- جستجوی آگهی ----------
    if data == "search_ads":
        context.user_data["ad_search_city"] = None
        context.user_data["flow"] = "ad_search_city"
        await q.message.reply_text(
            " ابتدا نام شهر مورد نظر را بنویسید:"
        )
        return

    if data == "ad_search_city_manual":
        city = context.user_data.get("ad_search_city_query", "").strip()
        if not city:
            return await q.message.reply_text("❌ شهر مشخص نشد.")
        context.user_data["ad_search_city"] = city
        context.user_data["flow"] = None
        await show_ad_search_options(q.message, city)
        return

    if data.startswith("pick:adsearchcity:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        city = values[idx]
        context.user_data["ad_search_city"] = city
        context.user_data["flow"] = None
        await show_ad_search_options(q.message, city)
        return   

    if data.startswith("pick:adsearchspec:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        query = values[idx]
        
        with db_conn() as db:
            ads = db.execute(
                "SELECT * FROM ads WHERE status='approved' AND (title LIKE ? OR description LIKE ? OR subcategory LIKE ? OR category LIKE ?) ORDER BY created_at DESC LIMIT 20",
                (f"%{query}%", f"%{query}%", f"%{query}%", f"%{query}%"),
            ).fetchall()
            
        if not ads:
            await q.message.reply_text(f"هیچ آگهی تأییدشده‌ای با عبارت «{query}» پیدا نشد.", reply_markup=main_keyboard(tg_uid))            
            return
            
        await q.message.reply_text(f"🔎 {len(ads)} آگهی برای «{query}» پیدا شد:")
        
        for ad in ads:
            ad_dict = dict(ad)
            ad_id = ad_dict["id"]
            
            # خواندن عکس‌های این آگهی از دیتابیس
            with db_conn() as db:
                photos = db.execute("SELECT file_id FROM ad_photos WHERE ad_id=? ORDER BY position", (ad_id,)).fetchall()
            photo_ids = [p["file_id"] for p in photos]
            
            title = html.escape(ad_dict.get("title") or "بدون عنوان")
            category = html.escape(ad_dict.get("category") or "")
            subcategory = html.escape(ad_dict.get("subcategory") or "")
            city = html.escape(ad_dict.get("city") or "")
            price = html.escape(ad_dict.get("price") or "توافقی")
            description = html.escape(ad_dict.get("description") or "")
            contact_phone = (ad_dict.get("contact_phone") or "").strip()
            contact_telegram = (ad_dict.get("contact_telegram") or "").strip()
            
            text = (
                f"📢 <b>{title}</b>\n"
                f"━━━━━━━━━━━━━━\n"
                f"📂 {category} - {subcategory}\n"
                f"📍 {city}\n"
                f"💰 {price}\n"
                f"📝 {description}\n"
            )
            if contact_phone:
                text += f"📞 <code>{html.escape(contact_phone)}</code>\n"
            if contact_telegram:
                text += f"✈️ {html.escape(contact_telegram)}\n"
                
            # ساخت کیبورد برای زیر آلبوم
            keyboard = []
            if contact_telegram:
                tg_uname = contact_telegram.replace("@", "").strip()
                if re.fullmatch(r"[A-Za-z0-9_]{4,32}", tg_uname):
                    keyboard.append([InlineKeyboardButton("💬 راه ارتباطی", url=f"https://t.me/{tg_uname}")])
            reply_markup = InlineKeyboardMarkup(keyboard) if keyboard else None

            # 👇 ارسال آگهی دقیقاً مثل تصویر (آلبوم با کپشن)
            if photo_ids:
                try:
                    if len(photo_ids) == 1:
                        # اگر فقط ۱ عکس داشت
                        await q.message.reply_photo(
                            photo=photo_ids[0], caption=text, reply_markup=reply_markup, parse_mode="HTML"
                        )
                    else:
                        # اگر چند عکس داشت (آلبوم)
                        from telegram import InputMediaPhoto
                        media_group = [
                            InputMediaPhoto(media=p, caption=text if i == 0 else "", parse_mode="HTML") 
                            for i, p in enumerate(photo_ids)
                        ]
                        await q.message.reply_media_group(media=media_group)
                        # چون تلگرام اجازه نمی‌دهد روی آلبوم دکمه بگذاریم، دکمه را جداگانه می‌فرستیم
                        if reply_markup:
                            await q.message.reply_text("برای ارتباط با آگهی دهنده کلیک کنید:", reply_markup=reply_markup)
                    continue # برو سراغ آگهی بعدی
                except Exception as e:
                    logger.exception("send ad album failed: %s", e)
            
            # اگر آگهی عکس نداشت، فقط متن بفرست
            await q.message.reply_text(text, reply_markup=reply_markup, parse_mode="HTML")
                
            await q.message.reply_text("پایان نتایج.", reply_markup=main_keyboard(tg_uid))
            return
        
    # ---------- منوی اصلی ----------
    if data == "browse_jobs":
        context.user_data.clear()
        if not user or not user["name"]:
            context.user_data["reg_role"] = "worker"
            context.user_data["flow"] = "register_name"
            await q.message.reply_text(
                "برای استفاده از این بخش، پروفایل خود را تکمیل کنید.\n"
                "این کار فقط چند لحظه طول می‌کشد ولی به ما کمک می‌کند\n"
                "تا بهترین شغل‌ها را به شما پیشنهاد دهیم.\n\n"
                "لطفاً نام و نام خانوادگی خود را بنویسید:"
            )
            return
        context.user_data["flow"] = "job_search_category"
        await q.message.reply_text("🔎 شغل یا تخصص خود را بنویسید:")
        return

    if data == "search_workers":
        context.user_data.clear()
        context.user_data["flow"] = "worker_search_specialty"
        await q.message.reply_text("چه تخصصی را جستجو میکنی ؟")
        return

    if data == "new_job":
        context.user_data.clear()
        context.user_data["flow"] = "job_title"
        await q.message.reply_text(
            "عنوان آگهی استخدام را بنویسید:\n"
            "مثلاً: «استخدام جوشکار آرگون»، «استخدام منشی خانم»"
        )
        return

    if data == "new_ad":
        context.user_data.clear()
        context.user_data["flow"] = "ad_category"
        await q.message.reply_text("لطفاً دسته‌بندی آگهی خود را انتخاب کنید:", reply_markup=ad_category_keyboard())
        return

    # ---------- مشاهده پروفایل ----------
    if data.startswith("view_profile:"):
        try:
            target_uid = int(data.split(":", 1)[1])
        except (ValueError, IndexError):
            return await q.message.reply_text("❌ شناسه کاربر نامعتبر است.")
        await send_profile(q.message, target_uid, owner_view=False)
        return

    # ---------- درخواست همکاری ----------
    if data.startswith("apply:"):
        job_id = int(data.split(":", 1)[1])
        if not user["name"]:
            return await q.message.reply_text("برای درخواست همکاری ابتدا پروفایلت را بساز: /start")
        with db_conn() as db:
            job = db.execute("SELECT * FROM jobs WHERE id=? AND status='open'", (job_id,)).fetchone()
            if not job:
                return await q.message.reply_text("این آگهی دیگر فعال نیست.")
            if job["employer_id"] == uid:
                return await q.message.reply_text("نمی‌توانی برای آگهی خودت درخواست بفرستی.")
            try:
                db.execute("INSERT INTO applications(job_id,applicant_id) VALUES(?,?)", (job_id, uid))
            except sqlite3.IntegrityError:
                return await q.message.reply_text("قبلاً برای این آگهی درخواست فرستاده‌ای.")
            employer_id = job["employer_id"]
            job_title = job["title"]
            employer_tg = db.execute("SELECT platform_uid FROM platform_accounts WHERE user_id=? AND platform=?", (employer_id, PLATFORM)).fetchone()

        await q.message.reply_text("✅ درخواست همکاری‌ات ثبت شد.")

        applicant_phone = user["phone"] or ""
        applicant_tg = user["telegram_username"] or ""
        phone_public = bool(user["phone_public"])
        tg_public = bool(user["telegram_public"])

        notice = (
            f"🔔 <b>درخواست همکاری جدید</b>\n"
            f"━━━━━━━━━━━━━━\n"
            f"📢 آگهی: {html.escape(job_title)}\n"
            f"👤 متقاضی: {html.escape(user['name'] or 'بدون نام')}\n"
            f"📍 شهر: {html.escape(user['city'] or 'نامشخص')} {('- ' + html.escape(user['country'])) if user['country'] else ''}\n"
        )
        if applicant_phone and phone_public:
            href = re.sub(r"[^\d+]", "", applicant_phone)
            notice += f"📞 تلفن: <a href='tel:{href}'>{html.escape(applicant_phone)}</a>\n"
        elif applicant_phone:
            notice += "📞 تلفن: 🔒 (مخفی)\n"
        else:
            notice += "📞 تلفن: ثبت نشده\n"
        if applicant_tg and tg_public:
            clean = applicant_tg.replace("@", "")
            notice += f"✈️ تلگرام: <a href='https://t.me/{html.escape(clean)}'>{html.escape(applicant_tg)}</a>\n"
        elif applicant_tg:
            notice += "✈️ تلگرام: 🔒 (مخفی)\n"
        else:
            notice += "✈️ تلگرام: ثبت نشده\n"
        notice += "━━━━━━━━━━━━━━\nبرای مشاهده رزومه کامل، از دکمه زیر استفاده کنید."

        kb = InlineKeyboardMarkup([[InlineKeyboardButton("📄 مشاهده رزومه متقاضی", callback_data=f"view_profile:{uid}")]])
        if employer_tg:
            try:
                await context.bot.send_message(chat_id=employer_tg["platform_uid"], text=notice, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
            except Exception:
                logger.exception("notify employer failed")
        return

    # ---------- pick: workerspec / jobspec / jobcity / jobsearch / workersearch ----------
    if data.startswith("pick:workerspec:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        chosen = values[idx]
        context.user_data["worker_specialty"] = chosen
        context.user_data["flow"] = "worker_search_city"
        await q.message.reply_text(f"تخصص «{chosen}» انتخاب شد.\n\nلطفاً نام شهر را بنویسید:")        
        return

    if data.startswith("pick:jobspec:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        chosen = values[idx]
        context.user_data["job_specialty"] = chosen
        context.user_data["flow"] = "job_city"
        await q.message.reply_text(f"تخصص «{chosen}» انتخاب شد.\n\nآگهی برای کدام شهر است؟")        
        return

    if data.startswith("pick:jobcity:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        chosen = values[idx]
        context.user_data["job_city"] = chosen
        context.user_data["flow"] = "job_count"
        await q.message.reply_text(f"شهر «{chosen}» ثبت شد.\n\nچند نفر نیروی کار نیاز داری؟ فقط عدد بنویسید:")
        return

    if data.startswith("pick:jobsearchspec:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        chosen = values[idx]
        context.user_data["job_search_specialty"] = chosen
        context.user_data["flow"] = "job_search_city"
        await q.message.reply_text(f"تخصص «{chosen}» انتخاب شد.\n\nحالا نام شهر را بنویسید:")
        return

    if data.startswith("pick:jobsearchcity:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        chosen_city = values[idx]
        specialty = context.user_data.get("job_search_specialty", "")
        with db_conn() as db:
            jobs = db.execute(
                "SELECT * FROM jobs WHERE status='open' AND lower(city)=lower(?) AND lower(specialty) LIKE lower(?) ORDER BY created_at DESC LIMIT 20",
                (chosen_city, f"%{specialty}%"),
            ).fetchall()
        context.user_data.pop("flow", None)
        if not jobs:
            await q.message.reply_text(f"شغلی در «{chosen_city}» با تخصص «{specialty}» پیدا نشد.", reply_markup=main_keyboard(tg_uid))

            return
        await q.message.reply_text(f"🔎 {len(jobs)} آگهی استخدام برای «{specialty}» در «{chosen_city}» پیدا شد:")
        for job in jobs:
            jd = dict(job)
            text = (
                f"📢 <b>{html.escape(jd['title'])}</b>\n"
                f"━━━━━━━━━━━━━━\n"
                f"🧰 {html.escape(jd['specialty'])}\n"
                f"📍 {html.escape(jd['city'])}\n"
                f"👥 تعداد: {jd['headcount']}\n"
                f"💼 همکاری: {html.escape(jd['cooperation'])}\n"
                f"💰 دستمزد: {html.escape(jd['wage'])}\n"
                f"📝 {html.escape(jd['description'])}\n"
            )
            if jd.get("contact_phone"):
                text += f"📞 {html.escape(jd['contact_phone'])}\n"
            if jd.get("contact_telegram"):
                text += f"✈️ {html.escape(jd['contact_telegram'])}\n"
            await q.message.reply_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📨 درخواست همکاری", callback_data=f"apply:{jd['id']}")]]), parse_mode="HTML")
        await q.message.reply_text("پایان نتایج.", reply_markup=main_keyboard(tg_uid))
        return

        # ---------- حالت دستی (شهر تایپ‌شده توسط کاربر) ----------
    if data == "pick:workersearchcity_manual":
        chosen_city = context.user_data.get("worker_search_city", "")
        if not chosen_city:
            return await q.message.reply_text("شهر نامعتبر است؛ دوباره تلاش کن.")
        # فقط اینجا درخواست افزودن به کاتالوگ ارسال شود
        await request_catalog_addition(context, uid, "city", chosen_city)
        specialty = (context.user_data.get("worker_specialty", "") or "").strip()
        context.user_data["flow"] = None
        # ادامه جستجو (کد مشترک)
        query_norm = norm(specialty)
        q_words = [w for w in query_norm.split() if len(w) >= 2]
        with db_conn() as db:
            all_workers = db.execute(
                "SELECT DISTINCT u.id, s.title FROM users u "
                "JOIN specialties s ON s.user_id=u.id "
                "WHERE lower(u.city)=lower(?) "
                "AND u.name != '' AND u.role = 'worker'",
                (chosen_city,),
            ).fetchall()
        workers = []
        for w in all_workers:
            t_norm = norm(w["title"] or "")
            t_words = set(t_norm.split())
            if t_norm == query_norm or (q_words and all(qw in t_words for qw in q_words)):
                workers.append(w["id"])
        if not workers and q_words:
            for w in all_workers:
                t_norm = norm(w["title"] or "")
                if not t_norm:
                    continue
                t_words = set(t_norm.split())
                if difflib.SequenceMatcher(None, query_norm, t_norm).ratio() >= 0.90:
                    workers.append(w["id"])
        workers = workers[:10]
        if not workers:
            await q.message.reply_text(
                f"کاربری با تخصص «{specialty}» در «{chosen_city}» پیدا نشد.",
                reply_markup=main_keyboard(tg_uid),
            )
            return
        await q.message.reply_text(
            f"🔎 {len(workers)} نیروی کار با تخصص «{specialty}» در «{chosen_city}» پیدا شد:"
        )
        for wid in workers:
            await send_profile(q.message, wid, owner_view=False)
        await q.message.reply_text("پایان نتایج.", reply_markup=main_keyboard(tg_uid))
        return

    # ---------- حالت کاتالوگ (شهر از لیست) ----------
    if data.startswith("pick:workersearchcity:"):
        idx = int(data.split(":")[2])
        values = context.user_data.get("last_choices", [])
        if idx < 0 or idx >= len(values):
            return await q.message.reply_text("این گزینه منقضی شده؛ دوباره تلاش کن.")
        chosen_city = values[idx]
        specialty = (context.user_data.get("worker_specialty", "") or "").strip()
        context.user_data["flow"] = None

        query_norm = norm(specialty)
        q_words = [w for w in query_norm.split() if len(w) >= 2]

        with db_conn() as db:
            all_workers = db.execute(
                "SELECT DISTINCT u.id, s.title FROM users u "
                "JOIN specialties s ON s.user_id=u.id "
                "WHERE lower(u.city)=lower(?) "
                "AND u.name != '' AND u.role = 'worker'",
                (chosen_city,),
            ).fetchall()

        workers = []
        for w in all_workers:
            t_norm = norm(w["title"] or "")
            t_words = set(t_norm.split())
            if t_norm == query_norm or (q_words and all(qw in t_words for qw in q_words)):
                workers.append(w["id"])

        if not workers and q_words:
            for w in all_workers:
                t_norm = norm(w["title"] or "")
                if not t_norm:
                    continue
                if difflib.SequenceMatcher(None, query_norm, t_norm).ratio() >= 0.90:
                    workers.append(w["id"])

        workers = workers[:10]

        if not workers:
            await q.message.reply_text(
                f"کاربری با تخصص «{specialty}» در «{chosen_city}» پیدا نشد.",
                reply_markup=main_keyboard(tg_uid),
            )
            return

        await q.message.reply_text(
            f"🔎 {len(workers)} نیروی کار با تخصص «{specialty}» در «{chosen_city}» پیدا شد:"
        )
        for wid in workers:
            await send_profile(q.message, wid, owner_view=False)
        await q.message.reply_text("پایان نتایج.", reply_markup=main_keyboard(tg_uid))
        return
    if data == "use_my_phone":
        context.user_data["job_contact"] = user["phone"] if user else ""
        context.user_data["flow"] = "job_telegram"
        buttons = [[InlineKeyboardButton("مایل نیستم", callback_data="skip_job_telegram")]]
        if q.from_user.username:
            buttons.append([InlineKeyboardButton(f"ثبت آیدی من: @{q.from_user.username}", callback_data="use_my_telegram")])
        else:
            buttons.append([InlineKeyboardButton(f"ثبت آیدی من (ID: {tg_uid})", callback_data="use_my_telegram")])
        await q.message.reply_text("آیدی تلگرام خود را وارد کنید (اختیاری):", reply_markup=InlineKeyboardMarkup(buttons))
        return

    if data == "skip_job_telegram":
        context.user_data["job_telegram"] = ""
        context.user_data["flow"] = "job_confirm"
        preview = _build_job_preview(context.user_data, "")
        await q.message.reply_text(preview, reply_markup=_job_confirm_keyboard(), parse_mode="HTML")
        return

    if data == "use_my_telegram":
        username = q.from_user.username
        tg_value = f"@{username}" if username else f"ID: {tg_uid}"
        context.user_data["job_telegram"] = tg_value
        context.user_data["flow"] = "job_confirm"
        preview = _build_job_preview(context.user_data, tg_value)
        await q.message.reply_text(preview, reply_markup=_job_confirm_keyboard(), parse_mode="HTML")
        return

    if data == "confirm_job":
        d = context.user_data
        job_contact = (d.get("job_contact", "") or "").strip()
        job_telegram = (d.get("job_telegram", "") or "").strip()

        try:
            with db_conn() as db:
                cur = db.execute(
                    "INSERT INTO jobs(employer_id, title, description, specialty, category, city, headcount, cooperation, wage, contact_phone, contact_telegram, status) VALUES(?,?,?,?,?,?,?,?,?,?,?,'pending')",
                    (uid, d.get("job_title", "بدون عنوان"), d.get("job_description", "بدون توضیحات"),
                     d.get("job_specialty", "نامشخص"), d.get("job_category", "عمومی"),
                     d.get("job_city", "نامشخص"), d.get("job_count", 1), d.get("job_cooperation", "توافقی"),
                     d.get("job_wage", "توافقی"), job_contact, job_telegram),
                )
                job_id = cur.lastrowid
        except Exception as e:
            logger.exception("DB error saving job: %s", e)
            await q.message.reply_text(f"❌ خطا در ذخیره آگهی: {e}")
            return

        if ADMIN_ID:
            admin_text = (
                f"📢 <b>آگهی استخدام جدید برای تأیید</b>\n\n"
                f"🆔 <code>{job_id}</code>\n"
                f"👤 {html.escape(q.from_user.full_name)} (ID: <code>{tg_uid}</code>)\n"
                f"📝 {html.escape(d.get('job_title',''))}\n"
                f"📄 {html.escape(d.get('job_description',''))}\n"
                f"🧰 {html.escape(d.get('job_specialty',''))}\n"
                f"📍 {html.escape(d.get('job_city',''))}\n"
                f"👥 {d.get('job_count','')}\n"
                f"💼 {html.escape(d.get('job_cooperation',''))}\n"
                f"💰 {html.escape(d.get('job_wage',''))}\n"
                f"📞 {html.escape(job_contact or 'ثبت نشده')}\n"
                f"✈️ {html.escape(job_telegram or 'ثبت نشده')}\n"
            )
            admin_kb = InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ تأیید و انتشار", callback_data=f"approve_job:{job_id}"),
                InlineKeyboardButton("❌ رد آگهی", callback_data=f"reject_job:{job_id}"),
            ]])
            try:
                await context.bot.send_message(chat_id=ADMIN_ID, text=admin_text, reply_markup=admin_kb, parse_mode="HTML")
            except Exception:
                logger.exception("Failed to send job %s to admin", job_id)

        context.user_data.clear()
        try:
            await q.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await q.message.reply_text(
            "✅ آگهی استخدام شما ثبت شد و برای بررسی به اپراتور ارسال شد.\n"
            "پس از تأیید، آگهی شما منتشر خواهد شد.",
            reply_markup=main_keyboard(tg_uid),
        )
        return

    # ---------- approve_catalog ----------
    if data.startswith("approve_catalog:"):
        if not ADMIN_ID or tg_uid != ADMIN_ID:
            return await q.message.reply_text("اجازه انجام این عملیات را نداری.")
        try:
            request_id = int(data.split(":", 1)[1])
        except (ValueError, IndexError):
            return await q.message.reply_text("درخواست نامعتبر است.")
        with db_conn() as db:
            request = db.execute("SELECT * FROM catalog_requests WHERE id=? AND status='pending'", (request_id,)).fetchone()
            if not request:
                return await q.message.reply_text("این درخواست قبلاً بررسی شده یا وجود ندارد.")
            if request["kind"] == "city":
                db.execute("INSERT OR IGNORE INTO catalog_cities(country,name) VALUES(?,?)", (request["country"], request["value"]))
            elif request["kind"] == "specialty":
                db.execute("INSERT OR IGNORE INTO catalog_specialties(category,name) VALUES(?,?)", (request["category"] or "عمومی", request["value"]))
            db.execute("UPDATE catalog_requests SET status='approved' WHERE id=?", (request_id,))
        await q.message.reply_text("✅ درخواست تأیید و به فهرست اضافه شد.")
        return

    if data == "add_specialty":
        context.user_data["flow"] = "register_specialty_search"
        await q.message.reply_text("نام تخصص جدید را بنویسید:")
        return

    # ---------- انتخاب نقش (در صورت نیاز) ----------
    if data.startswith("pick:role:"):
        role = data.split(":")[2]
        context.user_data["reg_role"] = role
        context.user_data["flow"] = "register_language"
        
        await q.message.reply_text(
            "لطفاً زبان مورد نظر خود را انتخاب کنید:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🇮🇷 فارسی", callback_data="set_lang:fa")],
                [InlineKeyboardButton("🇬🇧 English", callback_data="set_lang:en")],
                [InlineKeyboardButton("🇸🇦 العربية", callback_data="set_lang:ar")],
                [InlineKeyboardButton("🇹🇷 Türkçe", callback_data="set_lang:tr")],
            ])
        )
        return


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
    if q:
        await q.answer()
        target = q.message
    else:
        target = update.message

    if update.effective_user.id != ADMIN_ID:
        return

    per_page = 5
    with db_conn() as db:
        total = db.execute("SELECT COUNT(*) as c FROM ads WHERE status='pending'").fetchone()["c"]
        ads = db.execute(
            "SELECT a.*, u.name as user_name, u.phone as user_phone "
            "FROM ads a JOIN users u ON a.user_id=u.id "
            "WHERE a.status='pending' ORDER BY a.id DESC LIMIT ? OFFSET ?",
            (per_page, page * per_page),
        ).fetchall()

    if not ads:
        await target.reply_text("هیچ آگهی در انتظار تأییدی وجود ندارد.")
        return

    for ad in ads:
        text = (
            f"📢 آگهی #{ad['id']}\n"
            f"👤 {ad['user_name'] or 'بی‌نام'} (ID: {ad['user_id']})\n"
            f"📂 {ad['category']} → {ad['subcategory']}\n"
            f"📝 {ad['title']}\n"
            f"📍 {ad['city']}\n"
            f"💰 {ad['price']}\n"
            f"📞 {ad['contact_phone'] or '—'}\n"
            f"✈️ {ad['contact_telegram'] or '—'}\n"
            f"🗓 {_to_jalali(ad['created_at'])}"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ تأیید", callback_data=f"admin_approve_ad:{ad['id']}"),
             InlineKeyboardButton("❌ رد", callback_data=f"admin_reject_ad:{ad['id']}")],
            [InlineKeyboardButton("🗑 حذف کامل", callback_data=f"admin_delete_ad:{ad['id']}")],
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
    [InlineKeyboardButton("✉️ ارسال پیام به کاربر", callback_data=f"admin_msg_user:{user_id}")],
    [InlineKeyboardButton("🖼 نمونه‌کارها", callback_data=f"show_portfolio:{user_id}")],
    [InlineKeyboardButton("🖼 مشاهده رزومه/پروفایل گرافیکی", callback_data=f"show_profile_admin:{user_id}")],
    [InlineKeyboardButton("🔙 بازگشت به لیست کاربران", callback_data="admin_users:0")],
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
