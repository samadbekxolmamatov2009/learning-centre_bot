import asyncio
import base64
import re
from datetime import date, datetime, timedelta, timezone

import aiohttp
import aiosqlite

from .config import DB_PATH, DIRECTOR_IDS, TURSO_URL, TURSO_TOKEN, TZ_OFFSET

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    tg_id INTEGER PRIMARY KEY, full_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('director','admin','teacher')),
    branch_id INTEGER REFERENCES branches(id));
CREATE TABLE IF NOT EXISTS teachers(
    tg_id INTEGER PRIMARY KEY REFERENCES users(tg_id),
    pay_type TEXT NOT NULL CHECK(pay_type IN ('percent','per_student','fixed')),
    pay_value REAL NOT NULL,
    registry_rate INTEGER NOT NULL DEFAULT 0,
    low_pay_percent INTEGER NOT NULL DEFAULT 40,
    self_checkin_enabled INTEGER NOT NULL DEFAULT 0,
    ref_photo BLOB, ref_photo_left BLOB, ref_photo_right BLOB);
CREATE TABLE IF NOT EXISTS branches(
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
    debt_floor_month TEXT NOT NULL DEFAULT '',
    lat REAL, lng REAL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS teacher_checkins(
    id INTEGER PRIMARY KEY AUTOINCREMENT, teacher_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL, day TEXT NOT NULL,
    distance_m REAL, photo BLOB,
    status TEXT NOT NULL DEFAULT 'present',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(teacher_id, group_id, day));
CREATE TABLE IF NOT EXISTS groups(
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
    teacher_id INTEGER REFERENCES teachers(tg_id), branch_id INTEGER REFERENCES branches(id),
    lesson_days TEXT NOT NULL DEFAULT '', lesson_time TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS students(
    id INTEGER PRIMARY KEY AUTOINCREMENT, first_name TEXT NOT NULL,
    last_name TEXT NOT NULL, grade TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '',
    is_registry INTEGER NOT NULL DEFAULT 0, reg_rate INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0,
    has_189 INTEGER NOT NULL DEFAULT 0, frozen INTEGER NOT NULL DEFAULT 0,
    joined_at TEXT NOT NULL DEFAULT '',
    created_by_name TEXT NOT NULL DEFAULT '', created_by_role TEXT NOT NULL DEFAULT '',
    archived_by_name TEXT NOT NULL DEFAULT '', archived_by_role TEXT NOT NULL DEFAULT '',
    archived_at TEXT NOT NULL DEFAULT '',
    group_id INTEGER NOT NULL REFERENCES groups(id), person_id INTEGER);
CREATE TABLE IF NOT EXISTS payments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL, amount INTEGER NOT NULL,
    month TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_payments_student_month ON payments(student_id, month);
CREATE INDEX IF NOT EXISTS idx_payments_group_month ON payments(group_id, month);
CREATE TABLE IF NOT EXISTS attendance(
    id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL,
    day TEXT NOT NULL, student_id INTEGER NOT NULL, present INTEGER NOT NULL,
    rate INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT '',
    UNIQUE(group_id, day, student_id));
CREATE TABLE IF NOT EXISTS staff_msgs(
    id INTEGER PRIMARY KEY, by_id INTEGER NOT NULL, sender TEXT NOT NULL, text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft', status_mid INTEGER, sent_at TEXT,
    reminded INTEGER NOT NULL DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS staff_msg_to(
    msg_id INTEGER NOT NULL, tg_id INTEGER NOT NULL, name TEXT NOT NULL,
    mid INTEGER, read_at TEXT NOT NULL DEFAULT '', PRIMARY KEY(msg_id, tg_id));
CREATE TABLE IF NOT EXISTS notices(key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS parent_links(
    id INTEGER PRIMARY KEY AUTOINCREMENT, parent_tg_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(parent_tg_id, student_id));
CREATE TABLE IF NOT EXISTS parent_blocks(
    parent_tg_id INTEGER NOT NULL, student_id INTEGER NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(parent_tg_id, student_id));
CREATE TABLE IF NOT EXISTS exams(
    id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL,
    title TEXT NOT NULL, max_score INTEGER NOT NULL, day TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS exam_scores(
    id INTEGER PRIMARY KEY AUTOINCREMENT, exam_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL, score REAL NOT NULL, grade TEXT NOT NULL DEFAULT '',
    UNIQUE(exam_id, student_id));
CREATE INDEX IF NOT EXISTS idx_exams_group ON exams(group_id);
CREATE INDEX IF NOT EXISTS idx_exam_scores_student ON exam_scores(student_id);
CREATE TABLE IF NOT EXISTS certificates(
    id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL,
    subject TEXT NOT NULL, grade TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(student_id, subject));
CREATE INDEX IF NOT EXISTS idx_certificates_student ON certificates(student_id);
CREATE TABLE IF NOT EXISTS leads(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    first_name TEXT NOT NULL, last_name TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '', grade TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '', branch_id INTEGER REFERENCES branches(id),
    group_id INTEGER REFERENCES groups(id),
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','contacted','trial','won','lost')),
    lost_reason TEXT NOT NULL DEFAULT '', trial_at TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP, decided_at TEXT);
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status);
CREATE TABLE IF NOT EXISTS lead_attendance(
    id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL,
    day TEXT NOT NULL, lead_id INTEGER NOT NULL, present INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT '',
    UNIQUE(group_id, day, lead_id));
CREATE TABLE IF NOT EXISTS advances(
    id INTEGER PRIMARY KEY AUTOINCREMENT, teacher_id INTEGER NOT NULL,
    amount INTEGER NOT NULL, month TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_advances_teacher_month ON advances(teacher_id, month);
CREATE TABLE IF NOT EXISTS assistants(
    tg_id INTEGER PRIMARY KEY REFERENCES users(tg_id),
    teacher_id INTEGER NOT NULL REFERENCES users(tg_id),
    created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_assistants_teacher ON assistants(teacher_id);
CREATE TABLE IF NOT EXISTS teacher_branch_registry(
    teacher_id INTEGER NOT NULL REFERENCES users(tg_id),
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    rate INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(teacher_id, branch_id));
"""

PAY_METHODS = {"cash": "Naqd", "card": "Karta", "click": "Click", "payme": "Payme",
               "uzum": "Uzum", "transfer": "O'tkazma"}

LEAD_STATUS_LABELS = {"new": "🆕 Yangi", "contacted": "📞 Bog'lanildi", "trial": "🎓 Sinov darsida",
                      "won": "🎉 O'quvchi bo'ldi", "lost": "❌ Voz kechdi"}
LEAD_OPEN_STATUSES = ("new", "contacted", "trial")
LEAD_NEXT_STATUS = {"new": "contacted", "contacted": "trial"}
LEAD_STALE_DAYS = 5

CERT_SUBJECTS = ["Matematika", "Fizika", "Kimyo", "Biologiya", "Ona tili va adabiyot",
                 "Ingliz tili", "Rus tili", "Tarix", "Geografiya", "Informatika"]
CERT_GRADES = ["A+", "A", "B+", "B", "C+", "C"]


class Database:
    """Ikki backend uchun umumiy interfeys: lokal SQLite yoki Turso (libSQL, HTTP)."""

    async def execute(self, sql, args=()):
        await self.batch([(sql, args)])

    async def fetchall(self, sql, args=()) -> list:
        raise NotImplementedError

    async def fetchone(self, sql, args=()):
        rows = await self.fetchall(sql, args)
        return rows[0] if rows else None

    async def batch(self, stmts):
        """Bir nechta so'rovni bitta tranzaksiyada bajaradi (xato bo'lsa hammasi bekor)."""
        raise NotImplementedError

    async def ddl_without_fk(self, stmts):
        """batch() kabi, lekin FOREIGN KEY tekshiruvini vaqtincha o'chirib bajaradi - boshqa jadval
        tomonidan REFERENCES qilingan jadvalni DROP/RENAME qilish uchun kerak (masalan 'teachers':
        groups.teacher_id unga ishora qiladi, FK yoqilgan holda DROP TABLE uni bekor qiladi)."""
        raise NotImplementedError

    async def commit(self):  # eski chaqiruvlar bilan moslik; har so'rov o'zi saqlanadi
        pass

    async def init_schema(self):
        stmts = [x.strip() for x in SCHEMA.split(";") if x.strip()]
        await self.batch([(x, ()) for x in stmts])
        cols = [r["name"] for r in await self.fetchall("PRAGMA table_info(students)")]
        # To'lovlar o'quvchi o'chirilgandan keyin ham saqlanadi (tushum/oylik hisobi uchun),
        # shuning uchun payments.student_id da FOREIGN KEY bo'lmasligi kerak.
        if await self.fetchall("PRAGMA foreign_key_list(payments)"):
            await self.batch([
                ("DROP TABLE IF EXISTS payments_new", ()),
                ("CREATE TABLE payments_new(id INTEGER PRIMARY KEY AUTOINCREMENT, "
                 "student_id INTEGER NOT NULL, group_id INTEGER NOT NULL, amount INTEGER NOT NULL, "
                 "month TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)", ()),
                ("INSERT INTO payments_new(id,student_id,group_id,amount,month,created_at) "
                 "SELECT id,student_id,group_id,amount,month,created_at FROM payments", ()),
                ("DROP TABLE payments", ()),
                ("ALTER TABLE payments_new RENAME TO payments", ()),
                ("CREATE INDEX IF NOT EXISTS idx_payments_student_month ON payments(student_id, month)", ()),
                ("CREATE INDEX IF NOT EXISTS idx_payments_group_month ON payments(group_id, month)", ())])
        for col, ddl in (("is_registry", "INTEGER NOT NULL DEFAULT 0"), ("reg_rate", "INTEGER NOT NULL DEFAULT 0"),
                         ("hidden", "INTEGER NOT NULL DEFAULT 0"), ("created_by_name", "TEXT NOT NULL DEFAULT ''"),
                         ("created_by_role", "TEXT NOT NULL DEFAULT ''"), ("archived_by_name", "TEXT NOT NULL DEFAULT ''"),
                         ("archived_by_role", "TEXT NOT NULL DEFAULT ''"), ("archived_at", "TEXT NOT NULL DEFAULT ''")):
            if col not in cols:
                await self.execute(f"ALTER TABLE students ADD COLUMN {col} {ddl}")
        tcols = [r["name"] for r in await self.fetchall("PRAGMA table_info(teachers)")]
        if "registry_rate" not in tcols:
            await self.execute("ALTER TABLE teachers ADD COLUMN registry_rate INTEGER NOT NULL DEFAULT 0")
        if "low_pay_percent" not in tcols:
            await self.execute(f"ALTER TABLE teachers ADD COLUMN low_pay_percent INTEGER NOT NULL DEFAULT {LOW_PAY_PERCENT}")
        if "self_checkin_enabled" not in tcols:
            await self.execute("ALTER TABLE teachers ADD COLUMN self_checkin_enabled INTEGER NOT NULL DEFAULT 0")
        if "ref_photo" not in tcols:
            await self.execute("ALTER TABLE teachers ADD COLUMN ref_photo BLOB")
        if "ref_photo_left" not in tcols:
            await self.execute("ALTER TABLE teachers ADD COLUMN ref_photo_left BLOB")
        if "ref_photo_right" not in tcols:
            await self.execute("ALTER TABLE teachers ADD COLUMN ref_photo_right BLOB")
        ucols = [r["name"] for r in await self.fetchall("PRAGMA table_info(users)")]
        if "branch_id" not in ucols:
            await self.execute("ALTER TABLE users ADD COLUMN branch_id INTEGER")
        acols = [r["name"] for r in await self.fetchall("PRAGMA table_info(attendance)")]
        if "status" not in acols:
            await self.execute("ALTER TABLE attendance ADD COLUMN status TEXT NOT NULL DEFAULT ''")
        gcols = [r["name"] for r in await self.fetchall("PRAGMA table_info(groups)")]
        for col in ("lesson_days", "lesson_time"):
            if col not in gcols:
                await self.execute(f"ALTER TABLE groups ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        if "branch_id" not in gcols:
            await self.execute("ALTER TABLE groups ADD COLUMN branch_id INTEGER")
        if "archived" not in gcols:
            await self.execute("ALTER TABLE groups ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        lcols = [r["name"] for r in await self.fetchall("PRAGMA table_info(leads)")]
        if "trial_at" not in lcols:
            await self.execute("ALTER TABLE leads ADD COLUMN trial_at TEXT")
        if "group_id" not in lcols:
            await self.execute("ALTER TABLE leads ADD COLUMN group_id INTEGER")
        await self.execute("CREATE INDEX IF NOT EXISTS idx_leads_group ON leads(group_id)")
        if "rate" not in acols:
            await self.execute("ALTER TABLE attendance ADD COLUMN rate INTEGER NOT NULL DEFAULT 0")
        if "phone" not in cols:  # eski bazani yangilash
            await self.execute("ALTER TABLE students ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
        for col in ("archived", "has_189", "frozen"):
            if col not in cols:
                await self.execute(f"ALTER TABLE students ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
        if "person_id" not in cols:  # bir nechta guruhda o'qiydigan bitta odam (odam.py)
            await self.execute("ALTER TABLE students ADD COLUMN person_id INTEGER")
        await self.execute("CREATE INDEX IF NOT EXISTS idx_students_person ON students(person_id)")
        if "joined_at" not in cols:
            await self.execute("ALTER TABLE students ADD COLUMN joined_at TEXT NOT NULL DEFAULT ''")
        trow = await self.fetchone("SELECT sql FROM sqlite_master WHERE type='table' AND name='teachers'")
        if trow and "'fixed'" not in (trow["sql"] or ""):
            # groups.teacher_id -> teachers(tg_id) FK bor, shuning uchun oddiy batch() bilan DROP TABLE
            # qilinsa "FOREIGN KEY constraint failed" chiqadi - FK vaqtincha o'chirilishi kerak.
            await self.ddl_without_fk([
                ("DROP TABLE IF EXISTS teachers_new", ()),
                ("CREATE TABLE teachers_new(tg_id INTEGER PRIMARY KEY REFERENCES users(tg_id), "
                 "pay_type TEXT NOT NULL CHECK(pay_type IN ('percent','per_student','fixed')), "
                 "pay_value REAL NOT NULL, registry_rate INTEGER NOT NULL DEFAULT 0, "
                 "low_pay_percent INTEGER NOT NULL DEFAULT 40)", ()),
                ("INSERT INTO teachers_new(tg_id,pay_type,pay_value,registry_rate,low_pay_percent) "
                 "SELECT tg_id,pay_type,pay_value,registry_rate,low_pay_percent FROM teachers", ()),
                ("DROP TABLE teachers", ()),
                ("ALTER TABLE teachers_new RENAME TO teachers", ())])
        # method - to'lov usuli (PAY_METHODS kaliti yoki ''), ref - AI kassir yozuvining takrorlanmas
        # belgisi: bir xil tasdiq ikki marta kelsa ham to'lov bir marta yoziladi (oddiy to'lovda NULL).
        pcols = [r["name"] for r in await self.fetchall("PRAGMA table_info(payments)")]
        if "method" not in pcols:
            await self.execute("ALTER TABLE payments ADD COLUMN method TEXT NOT NULL DEFAULT ''")
        if "ref" not in pcols:
            await self.execute("ALTER TABLE payments ADD COLUMN ref TEXT")
        await self.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_ref ON payments(ref)")
        escols = [r["name"] for r in await self.fetchall("PRAGMA table_info(exam_scores)")]
        if "grade" not in escols:
            await self.execute("ALTER TABLE exam_scores ADD COLUMN grade TEXT NOT NULL DEFAULT ''")
        brcols = [r["name"] for r in await self.fetchall("PRAGMA table_info(branches)")]
        if "debt_floor_month" not in brcols:
            await self.execute("ALTER TABLE branches ADD COLUMN debt_floor_month TEXT NOT NULL DEFAULT ''")
        if "lat" not in brcols:
            await self.execute("ALTER TABLE branches ADD COLUMN lat REAL")
        if "lng" not in brcols:
            await self.execute("ALTER TABLE branches ADD COLUMN lng REAL")
        tccols = [r["name"] for r in await self.fetchall("PRAGMA table_info(teacher_checkins)")]
        if "status" not in tccols:
            await self.execute("ALTER TABLE teacher_checkins ADD COLUMN status TEXT NOT NULL DEFAULT 'present'")

    async def close(self):
        pass


class SqliteDB(Database):
    def __init__(self, conn):
        self.conn = conn
        self.lock = asyncio.Lock()

    @classmethod
    async def open(cls, path):
        conn = await aiosqlite.connect(path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA foreign_keys=ON")  # Turso kabi
        return cls(conn)

    async def fetchall(self, sql, args=()):
        async with self.conn.execute(sql, tuple(args)) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def batch(self, stmts):
        async with self.lock:
            try:
                for sql, args in stmts:
                    await self.conn.execute(sql, tuple(args))
                await self.conn.commit()
            except Exception:
                await self.conn.rollback()
                raise

    async def ddl_without_fk(self, stmts):
        async with self.lock:
            await self.conn.execute("PRAGMA foreign_keys=OFF")
            try:
                for sql, args in stmts:
                    await self.conn.execute(sql, tuple(args))
                await self.conn.commit()
            except Exception:
                await self.conn.rollback()
                raise
            finally:
                await self.conn.execute("PRAGMA foreign_keys=ON")

    async def close(self):
        await self.conn.close()


def _enc(v):
    if v is None:
        return {"type": "null"}
    if isinstance(v, bool):
        return {"type": "integer", "value": str(int(v))}
    if isinstance(v, int):
        return {"type": "integer", "value": str(v)}
    if isinstance(v, float):
        return {"type": "float", "value": v}
    if isinstance(v, bytes):
        return {"type": "blob", "base64": base64.b64encode(v).decode()}
    return {"type": "text", "value": str(v)}


def _dec(c):
    t = c["type"]
    if t == "null":
        return None
    if t == "integer":
        return int(c["value"])
    if t == "float":
        return float(c["value"])
    if t == "blob":
        s = c["base64"]
        return base64.b64decode(s + "=" * (-len(s) % 4))  # Turso ba'zan "="paddingsiz qaytaradi
    return c["value"]


class TursoDB(Database):
    """Turso HTTP API (/v2/pipeline) - qo'shimcha kutubxona kerak emas."""

    def __init__(self, url, token):
        url = url.strip().rstrip("/")
        if url.startswith("libsql://"):
            url = "https://" + url[len("libsql://"):]
        self.endpoint = url + "/v2/pipeline"
        self.headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))

    async def _pipeline(self, requests):
        body = {"requests": requests + [{"type": "close"}]}
        last = None
        for attempt in range(3):
            try:
                async with self.session.post(self.endpoint, json=body, headers=self.headers) as r:
                    if r.status >= 500:
                        raise aiohttp.ClientError(f"Turso HTTP {r.status}")
                    data = await r.json(content_type=None)
                    if r.status != 200:
                        raise RuntimeError(f"Turso HTTP {r.status}: {data}")
                break
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                last = e
                await asyncio.sleep(1 + attempt)
        else:
            raise RuntimeError(f"Turso bilan aloqa yo'q: {last}")
        results = data["results"]
        for res in results:
            if res["type"] == "error":
                raise RuntimeError(f"Turso xatosi: {res['error'].get('message')}")
        return results

    @staticmethod
    def _stmt(sql, args):
        return {"type": "execute", "stmt": {"sql": sql, "args": [_enc(a) for a in args]}}

    async def fetchall(self, sql, args=()):
        res = await self._pipeline([self._stmt(sql, args)])
        result = res[0]["response"]["result"]
        cols = [c["name"] for c in result["cols"]]
        return [dict(zip(cols, (_dec(c) for c in row))) for row in result["rows"]]

    async def batch(self, stmts):
        reqs = [self._stmt("BEGIN", ())] + [self._stmt(s, a) for s, a in stmts] + \
               [self._stmt("COMMIT", ())]
        await self._pipeline(reqs)  # xatoda stream yopiladi -> tranzaksiya bekor

    async def ddl_without_fk(self, stmts):
        # PRAGMA foreign_keys faqat tranzaksiyadan tashqarida o'zgaradi, shuning uchun BEGIN'dan
        # oldin/COMMIT'dan keyin, bitta pipeline (bitta ulanish) ichida yuboriladi.
        reqs = ([self._stmt("PRAGMA foreign_keys=OFF", ())] + [self._stmt("BEGIN", ())] +
                [self._stmt(s, a) for s, a in stmts] + [self._stmt("COMMIT", ())] +
                [self._stmt("PRAGMA foreign_keys=ON", ())])
        await self._pipeline(reqs)

    async def close(self):
        await self.session.close()


def now_local() -> datetime:
    """Toshkent vaqti (server UTC da bo'lsa ham)."""
    return datetime.now(timezone(timedelta(hours=TZ_OFFSET)))


def today_local() -> date:
    return now_local().date()


def utc_str_to_local(s: str) -> datetime | None:
    """SQLite CURRENT_TIMESTAMP (UTC, 'YYYY-MM-DD HH:MM:SS') satrini mahalliy vaqtga o'tkazadi."""
    if not s:
        return None
    try:
        dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return dt.astimezone(timezone(timedelta(hours=TZ_OFFSET)))


def show_time(s) -> str:
    """Bazadagi UTC vaqtni odamga ko'rsatish uchun: Toshkent vaqti, 'YYYY-MM-DD HH:MM'.
    Bazadan olingan created_at/decided_at doim shu orqali ko'rsatilishi kerak."""
    dt = utc_str_to_local(str(s or ""))
    return dt.strftime("%Y-%m-%d %H:%M") if dt else str(s or "")


def current_month() -> str:
    return today_local().strftime("%Y-%m")


def parse_lesson_time_map(lesson_time):
    """lesson_time ustunida '=' bo'lsa - har hafta kuni uchun alohida vaqt xaritasi
    ('1=09:00,3=15:00,5=16:30' -> {'1':'09:00','3':'15:00','5':'16:30'}). Bo'lmasa (eski format -
    hamma kunga bitta vaqt), bo'sh dict qaytaradi."""
    m = {}
    if lesson_time and "=" in lesson_time:
        for part in lesson_time.split(","):
            if "=" in part:
                d, t = part.split("=", 1)
                if d:
                    m[d] = t
    return m


def lesson_time_for_day(lesson_days, lesson_time, weekday_str):
    """Shu hafta kuni (masalan '3' - chorshanba) uchun amaldagi dars boshlanish vaqtini qaytaradi,
    yoki o'sha kun dars kuni sifatida belgilanmagan/vaqti yo'q bo'lsa None."""
    if not lesson_days or not lesson_time or weekday_str not in lesson_days.split(","):
        return None
    per_day = parse_lesson_time_map(lesson_time)
    return per_day.get(weekday_str) if per_day else lesson_time


def format_lesson_schedule(lesson_days, lesson_time, day_labels):
    """Ko'rsatish uchun matn hosil qiladi. Har kuni bir xil vaqt bo'lsa (eski format)
    'Du Ch Ju 15:00' kabi qisqa, kunlar bo'yicha vaqt har xil bo'lsa
    'Du 09:00, Ch 15:00, Ju 16:30' kabi batafsil ko'rsatadi. day_labels -
    {hafta_kuni_raqami: qisqa_nom} lug'ati (masalan {'1':'Du', ...})."""
    if not lesson_days:
        return ""
    days = sorted((d for d in lesson_days.split(",") if d in day_labels), key=int)
    if not days:
        return ""
    per_day = parse_lesson_time_map(lesson_time)
    if per_day:
        return ", ".join(f"{day_labels[d]} {per_day[d]}" if per_day.get(d) else day_labels[d] for d in days)
    names = " ".join(day_labels[d] for d in days)
    return (names + (" " + lesson_time if lesson_time else "")).strip()


def haversine_m(lat1, lng1, lat2, lng2) -> float:
    """Ikki GPS nuqta orasidagi masofa (metrda), Yer radiusini hisobga olib."""
    import math
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * (2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)))


def lesson_day_ok(lesson_days, day) -> bool:
    """Guruhda dars kunlari belgilangan bo'lsa, shu kun ulardan biriga to'g'ri kelishini tekshiradi
    (vaqtga qaramasdan - o'tgan/kelgusi kunlar uchun ham). Dars kunlari belgilanmagan bo'lsa
    cheklovsiz - har doim True."""
    if not lesson_days:
        return True
    return str(day.isoweekday()) in lesson_days.split(",")


def lesson_window_ok(lesson_days, lesson_time, day) -> bool:
    """Guruhda dars jadvali (kun+vaqt) belgilangan bo'lsa, davomat faqat o'sha dars kunida,
    dars vaqtidan boshlab 3 soat ichida kiritilishi mumkin (har hafta kuni o'z vaqtiga ega
    bo'lishi mumkin). Jadval belgilanmagan bo'lsa (kun yoki vaqt bo'sh) cheklovsiz - har doim True."""
    if not lesson_days or not lesson_time:
        return True
    t = lesson_time_for_day(lesson_days, lesson_time, str(day.isoweekday()))
    if not t:
        return False
    try:
        h, mi = (int(x) for x in t.split(":"))
    except Exception:
        return True
    tz = timezone(timedelta(hours=TZ_OFFSET))
    start = datetime(day.year, day.month, day.day, h, mi, tzinfo=tz)
    return start <= now_local() <= start + timedelta(hours=3)


def checkin_window_ok(lesson_days, lesson_time, day) -> bool:
    """O'qituvchi 'Men keldim' orqali o'zini tasdiqlashi faqat guruhning dars kunida mumkin -
    o'sha kun davomida istalgan vaqtda (dars soatiga bog'liq emas). Dars kunlari
    belgilanmagan bo'lsa cheklovsiz - har doim True."""
    return lesson_day_ok(lesson_days, day)


CHECKIN_OPEN_BEFORE_MIN = 10  # Face ID dars boshlanishidan necha daqiqa oldin ochiladi


def checkin_opens_in(lesson_days, lesson_time, day, now, open_before_min=CHECKIN_OPEN_BEFORE_MIN):
    """Guruhning aniq dars vaqti belgilangan bo'lsa, Face ID faqat shu vaqtdan open_before_min
    daqiqa oldin ochiladi (xuddi telefonda Face ID kabi) va shundan keyin kun davomida ochiq
    qoladi (kech qolgan bo'lsa ham checkin qilib qolish uchun). Hali ochilmagan bo'lsa
    (necha daqiqa qoldi, dars vaqti) qaytaradi, ochiq bo'lsa yoki vaqt belgilanmagan bo'lsa None."""
    t = lesson_time_for_day(lesson_days, lesson_time, str(day.isoweekday()))
    if not t:
        return None
    try:
        hh, mm = map(int, t.split(":"))
    except ValueError:
        return None
    start = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    opens_at = start - timedelta(minutes=open_before_min)
    if now >= opens_at:
        return None
    return round((opens_at - now).total_seconds() / 60), t


def checkin_arrival_status(lesson_days, lesson_time, day, now, late_after_min=10) -> str:
    """Checkin qilingan payt guruhning dars boshlanish vaqtidan necha daqiqa keyin bo'lganiga
    qarab 'present' (o'z vaqtida) yoki 'late' (kech qoldi) qaytaradi. Guruhda aniq dars vaqti
    belgilanmagan bo'lsa (yoki shu kun dars kuni emas) har doim 'present'."""
    t = lesson_time_for_day(lesson_days, lesson_time, str(day.isoweekday()))
    if not t:
        return "present"
    try:
        hh, mm = map(int, t.split(":"))
    except ValueError:
        return "present"
    start = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    late_min = (now - start).total_seconds() / 60
    return "late" if late_min > late_after_min else "present"


async def save_teacher_checkin(db, teacher_id, group_id, day, distance_m, photo, status):
    """Face ID'dan o'tishni yozadi. Avval avtomatik 'absent' deb belgilangan bo'lsa, holat bilan
    birga vaqt ham yangilanadi. Bugun allaqachon o'tgan bo'lsa, birinchi kelgan vaqti saqlanib
    qoladi (keyin yana bosish kelgan vaqtni o'zgartirmaydi)."""
    await db.execute(
        "INSERT INTO teacher_checkins(teacher_id, group_id, day, distance_m, photo, status) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(teacher_id, group_id, day) DO UPDATE SET distance_m=excluded.distance_m, "
        "photo=excluded.photo, status=excluded.status, created_at=CURRENT_TIMESTAMP "
        "WHERE teacher_checkins.status='absent'",
        (teacher_id, group_id, day.isoformat(), distance_m, photo, status))


GRADE_SUGGESTED_PAY = {
    "11": 600000, "10": 550000, "9": 500000, "8": 450000,
    "7": 450000, "6": 400000, "5": 400000,
}


def suggested_payment(grade):
    """O'quvchi sinfiga qarab tavsiya etilgan to'lov summasi (5-11 sinflar uchun). Boshqa
    sinflar (yoki noma'lum format) uchun None qaytaradi - tavsiya ko'rsatilmaydi."""
    m = re.match(r"\s*(\d+)", str(grade or ""))
    return GRADE_SUGGESTED_PAY.get(m.group(1)) if m else None


async def connect() -> Database:
    db = TursoDB(TURSO_URL, TURSO_TOKEN) if TURSO_URL else await SqliteDB.open(DB_PATH)
    await db.init_schema()
    for d in DIRECTOR_IDS:
        await db.execute(
            "INSERT INTO users(tg_id, full_name, role) VALUES(?,?,'director') "
            "ON CONFLICT(tg_id) DO UPDATE SET role='director'", (d, "Direktor"))
    return db


async def fetchall(db, sql, args=()):
    return await db.fetchall(sql, args)


async def fetchone(db, sql, args=()):
    return await db.fetchone(sql, args)


async def get_role(db, tg_id):
    row = await fetchone(db, "SELECT role FROM users WHERE tg_id=?", (tg_id,))
    return row["role"] if row else None


async def is_assistant(db, uid):
    """uid yordamchi o'qituvchimi (o'zining guruhlari/oyligi yo'q, katta o'qituvchiga yordam beradi)."""
    return bool(await fetchone(db, "SELECT 1 FROM assistants WHERE tg_id=?", (uid,)))


async def effective_teacher_id(db, uid):
    """uid haqiqiy o'qituvchi bo'lsa - o'zining tg_id'si, yordamchi o'qituvchi bo'lsa - yordam
    beradigan katta o'qituvchining tg_id'si qaytadi. Boshqa holatda (hali biriktirilmagan
    yordamchi, yoki teacher/assistant emas) None."""
    if await fetchone(db, "SELECT 1 FROM teachers WHERE tg_id=?", (uid,)):
        return uid
    row = await fetchone(db, "SELECT teacher_id FROM assistants WHERE tg_id=?", (uid,))
    return row["teacher_id"] if row else None


async def admin_branch_scope(db, uid, role):
    """Agar 'admin' roli bitta filialga biriktirilgan bo'lsa, shu filial ID'sini qaytaradi -
    o'sha admin faqat shu filial ma'lumotlarini ko'rishi/boshqarishi kerak. Direktor va
    filialga biriktirilmagan (ixtiyoriy) admin uchun None (cheklovsiz, hammasini ko'radi)."""
    if role != "admin":
        return None
    row = await fetchone(db, "SELECT branch_id FROM users WHERE tg_id=?", (uid,))
    return row["branch_id"] if row else None


async def branch_staff_tg_ids(db, branch_id):
    """O'qituvchi o'quvchi ustida harakat qilganda xabar ketishi kerak bo'lgan xodimlar:
    shu filialga biriktirilgan (yoki filialga biriktirilmagan, hammasini ko'radigan) adminlar + direktor(lar)."""
    rows = await fetchall(db, "SELECT tg_id FROM users WHERE role='director' OR "
                              "(role='admin' AND (branch_id=? OR branch_id IS NULL))", (branch_id,))
    return [r["tg_id"] for r in rows]


# Ota-ona bolaning istalgan guruhidagi qatoriga ulangan bo'lishi mumkin (odam.py); s - students taxallusi.
PARENT_COUNT_SQL = ("(SELECT COUNT(DISTINCT pl.parent_tg_id) FROM parent_links pl JOIN students px ON px.id=pl.student_id "
                    "WHERE COALESCE(px.person_id,px.id)=COALESCE(s.person_id,s.id)) AS parent_count")


async def parents_of(db, sid):
    """Shu bolaga (istalgan guruhi orqali) ulangan ota-onalar."""
    return await db.fetchall(
        "SELECT DISTINCT pl.parent_tg_id FROM parent_links pl JOIN students x ON x.id=pl.student_id "
        "WHERE COALESCE(x.person_id,x.id)=(SELECT COALESCE(person_id,id) FROM students WHERE id=?) "
        "AND NOT EXISTS(SELECT 1 FROM parent_blocks b WHERE b.parent_tg_id=pl.parent_tg_id AND b.student_id=?)",
        (sid, sid))


async def group_students(db, group_id, month=None):
    """Guruh o'quvchilari; paid = shu oyda to'lov kiritilganmi (summasi qanday bo'lishidan qat'iy nazar).
    Reyestr o'quvchilari (davlat to'laydi) hech qachon qarzdor emas, shuning uchun paid=1.
    Muzlatilgan (tanaffusga chiqqan) o'quvchilar ham hech qachon qarzdor hisoblanmaydi."""
    month = month or current_month()
    return await fetchall(db, f"""
        SELECT s.*, COALESCE(SUM(p.amount),0) AS paid_sum,
               (COUNT(p.id) > 0 OR s.is_registry = 1 OR s.frozen = 1) AS paid,
               {PARENT_COUNT_SQL}
        FROM students s LEFT JOIN payments p
             ON p.student_id=s.id AND p.month=?
        WHERE s.group_id=? AND s.hidden=0 GROUP BY s.id ORDER BY s.last_name, s.first_name
    """, (month, group_id))


# Bot shu oydan ishga tushgan - undan oldingi oylar uchun hech qachon qarzdorlik
# hisoblanmaydi (chunki o'sha paytda tizim ishlatilmagan, ma'lumot yo'qligi qarzdorlik
# emas). "qarzdorlik_boshlanish_oyi" sozlamasi orqali direktor buni o'zgartirishi mumkin.
DEBT_FLOOR_MONTH_DEFAULT = "2026-11"


def _consecutive_unpaid(paid_months_set, month, floor_month=DEBT_FLOOR_MONTH_DEFAULT):
    y, m, count = *(int(x) for x in month.split("-")), 0
    for _ in range(12):
        mo = f"{y}-{m:02d}"
        if mo < floor_month:
            break
        if mo in paid_months_set:
            break
        count += 1
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return count


async def get_debt_floor_month(db, branch_id):
    """Shu filial qachondan boshlab qarzdorlik hisoblanishini qaytaradi. Avval filialning o'ziga
    belgilangan boshlanish oyi (branches.debt_floor_month) tekshiriladi - har bir filial o'z
    vaqtida ishga tushgan bo'lsa, shu orqali alohida belgilanadi. Bo'lmasa, umumiy
    "qarzdorlik_boshlanish_oyi" sozlamasiga, undan keyin DEBT_FLOOR_MONTH_DEFAULT'ga tushadi."""
    if branch_id:
        b = await fetchone(db, "SELECT debt_floor_month FROM branches WHERE id=?", (branch_id,))
        if b and b["debt_floor_month"]:
            return b["debt_floor_month"]
    return await get_setting(db, "qarzdorlik_boshlanish_oyi", DEBT_FLOOR_MONTH_DEFAULT)


def _student_floor_month(branch_floor, joined_at):
    """Filialning boshlanish oyi va o'quvchining o'zi qo'shilgan oyidan QAYSI BIRI KEYINROQ bo'lsa,
    o'sha qo'llanadi - o'quvchi hali qo'shilmagan oylar uchun hech qachon qarzdor bo'lmasligi kerak
    (masalan 1-dekabrda qo'shilgan o'quvchi noyabr uchun qarzdor bo'lmaydi, garchi filial noyabrdan
    ishlagan bo'lsa ham)."""
    joined_month = (joined_at or "")[:7]
    if len(joined_month) == 7 and joined_month > branch_floor:
        return joined_month
    return branch_floor


async def group_debt_months(db, group_id, month=None):
    """Guruhdagi har bir qarzdor o'quvchi uchun, joriy oydan orqaga qarab ketma-ket
    necha oydan beri to'lov kiritilmaganini hisoblaydi (masalan 2 - demak shu oy va
    undan oldingi oy ham to'lanmagan). Faqat kamida 1 oy qarzi bo'lganlar qaytariladi
    (reyestr/muzlatilganlar hisobga kirmaydi, filialning (yoki umumiy) boshlanish oyidan HAM,
    o'quvchining o'zi qo'shilgan oyidan oldingi oylar HAM hisobga kirmaydi). {student_id: oylar_soni}."""
    month = month or current_month()
    g = await fetchone(db, "SELECT branch_id FROM groups WHERE id=?", (group_id,))
    branch_floor = await get_debt_floor_month(db, g["branch_id"] if g else None)
    studs = await fetchall(db, "SELECT id, joined_at FROM students WHERE group_id=? AND hidden=0 "
                              "AND is_registry=0 AND frozen=0", (group_id,))
    if not studs:
        return {}
    ids = [s["id"] for s in studs]
    ph = ",".join("?" * len(ids))
    rows = await fetchall(db, f"SELECT DISTINCT student_id, month FROM payments "
                              f"WHERE student_id IN ({ph})", tuple(ids))
    paid_months = {}
    for r in rows:
        paid_months.setdefault(r["student_id"], set()).add(r["month"])
    result = {}
    for s in studs:
        floor_month = _student_floor_month(branch_floor, s["joined_at"])
        count = _consecutive_unpaid(paid_months.get(s["id"], set()), month, floor_month)
        if count >= 1:
            result[s["id"]] = count
    return result


async def student_debt_months(db, student_id, month=None):
    """Bitta o'quvchi uchun group_debt_months bilan bir xil hisob-kitob (yagona so'rov)."""
    month = month or current_month()
    s = await fetchone(db, "SELECT g.branch_id, s.joined_at FROM students s JOIN groups g ON g.id=s.group_id "
                           "WHERE s.id=?", (student_id,))
    branch_floor = await get_debt_floor_month(db, s["branch_id"] if s else None)
    floor_month = _student_floor_month(branch_floor, s["joined_at"] if s else "")
    rows = await fetchall(db, "SELECT DISTINCT month FROM payments WHERE student_id=?", (student_id,))
    return _consecutive_unpaid({r["month"] for r in rows}, month, floor_month)


def prev_month(month: str) -> str:
    """'2026-12' -> '2026-11' (oy oldini qaytaradi)."""
    y, m = (int(x) for x in month.split("-"))
    m -= 1
    if m == 0:
        y, m = y - 1, 12
    return f"{y}-{m:02d}"


async def group_last_month_paid(db, group_id, month=None):
    """Guruhdagi har bir o'quvchi hozirgi oydan BIR OY OLDIN qancha to'lagani (reyestr/muzlatilganlar
    hisobga kirmaydi). Bu joriy oy uchun qarzdor bo'lsa ham, o'tgan oy to'lovini to'lov tarixini
    ochmasdan ro'yxatda ko'rsatish uchun ishlatiladi. {student_id: summa}."""
    pm = prev_month(month or current_month())
    studs = await fetchall(db, "SELECT id FROM students WHERE group_id=? AND hidden=0 "
                              "AND is_registry=0 AND frozen=0", (group_id,))
    if not studs:
        return {}
    ids = [s["id"] for s in studs]
    ph = ",".join("?" * len(ids))
    rows = await fetchall(db, f"SELECT student_id, SUM(amount) AS t FROM payments "
                              f"WHERE month=? AND student_id IN ({ph}) GROUP BY student_id",
                           (pm, *ids))
    return {r["student_id"]: r["t"] for r in rows}


async def archive_or_delete_student(db, sid, by_name="", by_role="", drop_month=None):
    """O'quvchi "o'chirilganda" hech qachon butunlay o'chmaydi - har doim yashirin/arxiv holatiga
    o'tkaziladi (to'lov, davomat, nazorat, sertifikat tarixi saqlanib qoladi - direktor keyinchalik
    "Arxiv" bo'limidan kim/qachon o'chirgani va qaysi guruhda bo'lgani bilan ko'rishi mumkin).
    drop_month berilsa, faqat shu oydagi to'lovlari ham o'chiriladi (xato kiritilgan o'quvchi uchun)."""
    stmts = [("DELETE FROM payments WHERE student_id=? AND month=?", (sid, drop_month))] if drop_month else []
    await db.batch(stmts + [(
        "UPDATE students SET archived=1, hidden=1, archived_by_name=?, archived_by_role=?, "
        "archived_at=? WHERE id=?",
        (by_name, by_role, today_local().strftime("%Y-%m-%d"), sid))])


async def student_month_paid(db, sid, month=None):
    """O'quvchining shu oy uchun kiritilgan to'lovlari yig'indisi."""
    row = await fetchone(db, "SELECT COALESCE(SUM(amount),0) t FROM payments WHERE student_id=? AND month=?",
                         (sid, month or current_month()))
    return row["t"]


async def archived_students(db, scope=None):
    """Direktorning 'Arxiv' bo'limi uchun: barcha o'chirilgan (arxivlangan) o'quvchilar, oxirgi
    guruhi/filiali bilan birga. scope berilsa, faqat shu filialdagilar qaytariladi."""
    sql = ("SELECT s.*, g.name AS gname, g.branch_id AS gbranch, b.name AS branch_name FROM students s "
           "LEFT JOIN groups g ON g.id=s.group_id LEFT JOIN branches b ON b.id=g.branch_id "
           "WHERE s.archived=1")
    args = []
    if scope is not None:
        sql += " AND g.branch_id=?"
        args.append(scope)
    sql += " ORDER BY s.last_name, s.first_name"
    return await fetchall(db, sql, tuple(args))


async def archive_or_delete_group_students(db, group_id):
    for r in await fetchall(db, "SELECT id FROM students WHERE group_id=?", (group_id,)):
        await archive_or_delete_student(db, r["id"])


def parse_lead_date(text):
    """Lid uchun sinov darsi sanasini tekshiradi (YYYY-MM-DD). Bo'sh/'-' -> "" (tozalash),
    noto'g'ri format -> None (xato)."""
    t = (text or "").strip()
    if not t or t == "-":
        return ""
    try:
        date.fromisoformat(t)
    except ValueError:
        return None
    return t


async def leads_trial_today(db):
    """Bugun sinov darsi rejalashtirilgan, hali ochiq (status='trial') lidlar."""
    today = today_local().isoformat()
    return await fetchall(db, "SELECT * FROM leads WHERE status='trial' AND trial_at=? ORDER BY id", (today,))


async def group_trial_leads(db, group_id):
    """Shu guruhga sinov uchun biriktirilgan, hali ochiq (yopilmagan) lidlar - o'qituvchiga va
    davomatga guruh o'quvchilari qatorida '🧲 lid' sifatida ko'rsatish uchun."""
    ph = ",".join("?" * len(LEAD_OPEN_STATUSES))
    return await fetchall(db, f"SELECT * FROM leads WHERE group_id=? AND status IN ({ph}) ORDER BY id",
                          (group_id, *LEAD_OPEN_STATUSES))


async def lead_day_statuses(db, group_id, day):
    """Shu guruh+kun uchun lidlar davomati: {lead_id: status}."""
    rows = await fetchall(db, "SELECT lead_id, present, status FROM lead_attendance WHERE group_id=? AND day=?",
                          (group_id, day))
    from . import attendance as A
    return {r["lead_id"]: A.norm_status(r["status"], r["present"]) for r in rows}


async def lead_stats(db, branch_id=None):
    """Manba bo'yicha konversiya (jami/o'quvchi bo'lgan) va voz kechish sabablari bo'yicha hisob.
    branch_id berilsa, faqat shu filialga tegishli (yoki filialsiz) lidlar hisobga olinadi."""
    bcond = " AND (branch_id=? OR branch_id IS NULL)" if branch_id else ""
    bargs = (branch_id,) if branch_id else ()
    sources = await fetchall(db, f"""
        SELECT COALESCE(NULLIF(source,''),'(manba kiritilmagan)') AS source, COUNT(*) AS total,
               SUM(CASE WHEN status='won' THEN 1 ELSE 0 END) AS won
        FROM leads WHERE 1=1{bcond} GROUP BY source ORDER BY total DESC""", bargs)
    reasons = await fetchall(db, f"""
        SELECT COALESCE(NULLIF(lost_reason,''),'(sabab yozilmagan)') AS reason, COUNT(*) AS n
        FROM leads WHERE status='lost'{bcond} GROUP BY reason ORDER BY n DESC""", bargs)
    return sources, reasons


async def stale_leads(db):
    """Hali qaror qilinmagan (yangi/bog'lanildi/sinov darsida) lidlardan qaysilari eslatmaga tushishi kerak:
    - sinov darsi sanasi (trial_at) belgilangan bo'lsa - LEAD_STALE_DAYS kutilmaydi, sinov darsi kuni
      check_trial_today orqali alohida eslatiladi, shu sana o'tib ketgandan keyin (natija bo'lmasa)
      bu yerda har kuni qaytadan eslatiladi;
    - sinov darsi sanasi belgilanmagan bo'lsa - qo'shilganidan LEAD_STALE_DAYS kun o'tgach eslatiladi."""
    cutoff = (now_local() - timedelta(days=LEAD_STALE_DAYS)).isoformat()
    today = today_local().isoformat()
    return await fetchall(db, "SELECT * FROM leads WHERE status IN ('new','contacted','trial') AND ("
                             "(trial_at IS NOT NULL AND trial_at<>'' AND trial_at<?) OR "
                             "((trial_at IS NULL OR trial_at='') AND created_at<=?)) ORDER BY created_at",
                          (today, cutoff))


async def archive_or_delete_group(db, group_id):
    """Guruhni o'chiradi - lekin agar unda to'lov yoki davomat tarixi bo'lsa, butunlay
    o'chirilmaydi, balki arxivlangan holatda saqlanadi (nomi o'zgartiriladi, chunki nom
    UNIQUE - shunda xuddi shu nomda yangi guruh ochish mumkin bo'ladi). Shunday qilinmasa,
    o'tgan oylardagi o'qituvchi oyligi va hisobotlardagi shu guruhga tegishli summalar
    guruh o'chirilgandan keyin butunlay yo'qolib qoladi."""
    g = await fetchone(db, "SELECT name FROM groups WHERE id=?", (group_id,))
    if not g:
        return
    has_history = (await fetchone(db, "SELECT 1 FROM payments WHERE group_id=?", (group_id,)) or
                   await fetchone(db, "SELECT 1 FROM attendance WHERE group_id=?", (group_id,)) or
                   await fetchone(db, "SELECT 1 FROM students WHERE group_id=?", (group_id,)))
    if has_history:
        new_name = f"{g['name']} (arxiv, {today_local().isoformat()})"
        await db.execute("UPDATE groups SET archived=1, name=? WHERE id=?", (new_name, group_id))
    else:
        await db.execute("DELETE FROM groups WHERE id=?", (group_id,))


async def get_setting(db, key, default=""):
    row = await fetchone(db, "SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


async def set_setting(db, key, value):
    await db.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def registry_setting_key(branch_id):
    """Har bir filial (va filialsiz guruhlar) uchun alohida 'reyestr yashirin' sozlamasi kaliti."""
    return f"registry_hidden_b{branch_id}" if branch_id else "registry_hidden_none"


async def registry_hidden_for_branch(db, branch_id):
    return await get_setting(db, registry_setting_key(branch_id)) == "1"


async def registry_branch_stats(db):
    """Har bir filial (va filialsiz guruhlar) bo'yicha reyestr o'quvchilar soni, yashiringanlari soni
    va shu filial uchun 'yashirin rejim' yoqilgan-yoqilmaganligi - [{branch_id, branch_name, total,
    hidden_count, hidden_mode}, ...]. branch_id=None - filialsiz guruhlardagi reyestr o'quvchilar."""
    rows = await fetchall(db, "SELECT g.branch_id AS bid, COUNT(*) n, COALESCE(SUM(s.hidden),0) h "
                              "FROM students s JOIN groups g ON g.id=s.group_id "
                              "WHERE s.is_registry=1 AND s.archived=0 GROUP BY g.branch_id")
    by_branch = {r["bid"]: r for r in rows}
    branches = await fetchall(db, "SELECT id, name FROM branches ORDER BY name")
    out = []
    for b in branches:
        r = by_branch.get(b["id"])
        out.append({"branch_id": b["id"], "branch_name": b["name"], "total": r["n"] if r else 0,
                   "hidden_count": r["h"] if r else 0, "hidden_mode": await registry_hidden_for_branch(db, b["id"])})
    r = by_branch.get(None)
    out.append({"branch_id": None, "branch_name": "Filialsiz", "total": r["n"] if r else 0,
               "hidden_count": r["h"] if r else 0, "hidden_mode": await registry_hidden_for_branch(db, None)})
    return out


async def set_registry_hidden_branch(db, branch_id, hide):
    """Faqat shu filial (yoki filialsiz guruhlar, branch_id=None) reyestr o'quvchilarini yashirish/ochish."""
    if branch_id:
        await db.execute("UPDATE students SET hidden=? WHERE is_registry=1 AND archived=0 AND group_id IN "
                         "(SELECT id FROM groups WHERE branch_id=?)", (int(hide), branch_id))
    else:
        await db.execute("UPDATE students SET hidden=? WHERE is_registry=1 AND archived=0 AND group_id IN "
                         "(SELECT id FROM groups WHERE branch_id IS NULL)", (int(hide),))
    await set_setting(db, registry_setting_key(branch_id), "1" if hide else "0")


async def group_income(db, group_id, month=None):
    month = month or current_month()
    row = await fetchone(db, "SELECT COALESCE(SUM(amount),0) t FROM payments "
                             "WHERE group_id=? AND month=?", (group_id, month))
    return row["t"]


async def group_payment_rows(db, group_id, month=None):
    """Guruhda shu oyda har bir o'quvchi qancha to'lagani - to'g'ridan-to'g'ri to'lovlar
    jadvalidan (hozirgi o'quvchilar ro'yxatidan emas). Shuning uchun o'quvchi keyinroq
    guruhdan chiqarilsa/o'chirilsa ham, o'tgan oylardagi to'lovi oylik hisobidan tushib
    qolmaydi (masalan dekabr boshida oylik hisoblanganda, noyabr to'lovi saqlanadi)."""
    month = month or current_month()
    return await fetchall(db, "SELECT student_id, SUM(amount) AS paid_sum FROM payments "
                             "WHERE group_id=? AND month=? GROUP BY student_id", (group_id, month))


# "O'quvchi boshiga" oylik qoidasi: o'quvchi to'lovi stavkaning LOW_PAY_MULT baravaridan
# oshmasa (masalan stavka 200 000 bo'lsa 400 000 gacha) o'qituvchi shu to'lovning
# LOW_PAY_PERCENT foizini oladi, undan ko'p to'lasa - stavkaning o'zini.
LOW_PAY_MULT = 2
LOW_PAY_PERCENT = 40


def per_student_pay(rate: float, paid_sum: float, low_pay_percent=None) -> float:
    if paid_sum <= 0:
        return 0.0
    pct = LOW_PAY_PERCENT if low_pay_percent is None else low_pay_percent
    if paid_sum <= rate * LOW_PAY_MULT:
        return paid_sum * pct / 100
    return float(rate)


async def teacher_registry_rate(db, teacher_id, branch_id):
    """O'qituvchining shu FILIALdagi reyestr o'quvchisi bitta darsga kelganda oladigan summasi.
    Agar shu filial uchun alohida belgilangan bo'lsa - o'shani, aks holda o'qituvchining umumiy
    (filialsiz guruhlar uchun ham ishlatiladigan) reyestr narxini qaytaradi. Shu orqali bir
    o'qituvchi 2 ta filialda ham reyestr o'qitsa-yu, faqat bittasidan pul olishi mumkin bo'ladi."""
    if branch_id:
        row = await fetchone(db, "SELECT rate FROM teacher_branch_registry WHERE teacher_id=? AND branch_id=?",
                             (teacher_id, branch_id))
        if row is not None:
            return row["rate"]
    t = await fetchone(db, "SELECT registry_rate FROM teachers WHERE tg_id=?", (teacher_id,))
    return t["registry_rate"] if t else 0


async def teacher_registry_has_override(db, teacher_id, branch_id):
    """Shu (o'qituvchi, filial) juftligi uchun reyestr narxi ataylab (hatto 0 qilib) belgilanganmi -
    shunda narx 0 bo'lsa ham 'narx kiritilmagan' ogohlantirishi chiqmasligi kerak, chunki bu
    'shu filialdan pul olmasin' degan ataylab qilingan tanlov."""
    if not branch_id:
        return False
    row = await fetchone(db, "SELECT 1 FROM teacher_branch_registry WHERE teacher_id=? AND branch_id=?",
                         (teacher_id, branch_id))
    return row is not None


async def teacher_registry_branches(db, teacher_id):
    """O'qituvchi guruh olib boradigan barcha filiallar (faol guruhlar bo'yicha), har biri uchun
    joriy amaldagi reyestr narxi (alohida belgilangan yoki umumiy narx) bilan birga."""
    branches = await fetchall(db, "SELECT DISTINCT b.id, b.name FROM groups g JOIN branches b ON b.id=g.branch_id "
                                  "WHERE g.teacher_id=? AND g.archived=0 ORDER BY b.name", (teacher_id,))
    out = []
    for b in branches:
        rate = await teacher_registry_rate(db, teacher_id, b["id"])
        out.append({"id": b["id"], "name": b["name"], "rate": rate})
    return out


async def registry_rows(db, teacher_id, month=None, branch_id=None):
    """Reyestr o'quvchilari: [(guruh, kelgan darslar soni, summa)]. Summa har bir dars paytidagi
    stavka bo'yicha (attendance.rate) hisoblanadi, o'qituvchiga 100% beriladi."""
    month = month or current_month()
    sql = """
        SELECT g.name AS name, COUNT(*) AS lessons, COALESCE(SUM(a.rate),0) AS total
        FROM attendance a JOIN groups g ON g.id=a.group_id
        WHERE g.teacher_id=? AND a.present=1 AND a.rate>0 AND a.day LIKE ?"""
    args = [teacher_id, month + "-%"]
    if branch_id:
        sql += " AND g.branch_id=?"
        args.append(branch_id)
    sql += " GROUP BY g.id ORDER BY g.name"
    rows = await fetchall(db, sql, tuple(args))
    return [(r["name"], r["lessons"], r["total"]) for r in rows]


async def registry_total(db, month=None):
    month = month or current_month()
    row = await fetchone(db, "SELECT COALESCE(SUM(rate),0) t FROM attendance "
                             "WHERE present=1 AND day LIKE ?", (month + "-%",))
    return row["t"]


async def teacher_advance_total(db, teacher_id, month=None):
    """O'qituvchi shu oy uchun oldindan olgan avanslari yig'indisi - oylikdan ayrilishi kerak."""
    month = month or current_month()
    row = await fetchone(db, "SELECT COALESCE(SUM(amount),0) t FROM advances WHERE teacher_id=? AND month=?",
                         (teacher_id, month))
    return row["t"]


async def teacher_salary(db, teacher_id, month=None, branch_id=None):
    """Return (pay_type, pay_value, [(group, income, paid_count)], salary).
    branch_id berilsa, faqat shu filialdagi guruhlar bo'yicha hisoblanadi."""
    month = month or current_month()
    t = await fetchone(db, "SELECT tg_id, pay_type, pay_value, registry_rate, low_pay_percent "
                       "FROM teachers WHERE tg_id=?", (teacher_id,))
    if not t:
        return None
    rows, total = [], 0.0
    sql = "SELECT * FROM groups WHERE teacher_id=?"
    args = [teacher_id]
    if branch_id:
        sql += " AND branch_id=?"
        args.append(branch_id)
    groups = await fetchall(db, sql, tuple(args))
    for g in groups:
        income = await group_income(db, g["id"], month)
        pay_rows = await group_payment_rows(db, g["id"], month)
        rows.append((g["name"], income, len(pay_rows)))
        if t["pay_type"] == "percent":
            total += income * t["pay_value"] / 100
        elif t["pay_type"] == "per_student":
            total += sum(per_student_pay(t["pay_value"], r["paid_sum"], t["low_pay_percent"]) for r in pay_rows)
    if t["pay_type"] == "fixed" and (branch_id is None or groups):
        # aniq oylik - guruhlar/to'lovlardan qat'i nazar har oy belgilangan summa. Filial bo'yicha
        # hisoblanganda faqat shu filialda guruhi bo'lsa qo'shiladi (boshqa filialda takrorlanmasin).
        total += t["pay_value"]
    total += sum(r[2] for r in await registry_rows(db, teacher_id, month, branch_id))  # reyestr: 100%
    return t["pay_type"], t["pay_value"], rows, total
