"""AI yordamchi (yordamchi.py) uchun hisobotlar. Bu yerda AI yo'q: har bir hisobot raqamlarni bazadan
o'zi hisoblaydi va tayyor qatorlar qaytaradi. Ta'riflar Paneldagi bilan bir xil bo'lishi kerak
(tushum - to'lov oyi bo'yicha, qarzdor - shu oyda to'lovi yo'q, reyestr va muzlatilganlar qarzdor emas)."""
import asyncio
import re
from datetime import date, datetime, timedelta

from . import attendance as A, db as D
from .handlers import money
from .kassir import find_students, name_score, norm

MAX_ROWS = 300
DEFAULT_ROWS = 15
STREAK_DAYS = 90  # ketma-ket qoldirilgan darslar shuncha kun ichidan qidiriladi


class ReportError(Exception):
    """Matni foydalanuvchiga ko'rsatsa bo'ladigan xato (masalan, guruh topilmadi)."""


# ---------------- Nom bo'yicha topish ----------------
_NOISE = {"guruh", "guruhi", "guruhda", "filial", "filiali", "filialda", "ustoz", "oqituvchi", "sinf"}


def match(rows, key, text):
    """Nomi mos keladiganlar (eng yaxshi moslik darajasidagilar hammasi). Raqamli so'zlar (9:30, 11)
    aniq mos kelishi shart, aks holda 9:30 o'rniga 9:00 guruhi chiqib qolardi."""
    q = [w for w in norm(text).split() if w not in _NOISE]
    scored = []
    for r in rows:
        words = norm(r[key]).split()
        if q and all(w in words for w in q if re.search(r"\d", w)):
            plain = [w for w in q if not re.search(r"\d", w)]
            sc = name_score(plain, [w for w in words if not re.search(r"\d", w)]) if plain else 1.0
            if sc:
                scored.append((sc, r))
    top = max((sc for sc, _ in scored), default=0)
    floor = 1.0 if top == 1.0 else 0.9 if top >= 0.9 else top
    return [r for sc, r in scored if sc >= floor]


# ---------------- So'rov ----------------
class Query:
    """AI qaytargan parametrlar + bazadan topilgan guruh/filial/o'qituvchi."""

    def __init__(self, raw):
        self.raw = raw
        self.month = self._month(raw.get("month"))
        self.by = raw.get("by") if raw.get("by") in ("group", "branch", "teacher", "student") else ""
        self.asc = raw.get("order") == "asc"
        self.min = max(self._int(raw.get("min")), 0)
        n = self._int(raw.get("limit"))
        self.limit = min(n, MAX_ROWS) if n > 0 else MAX_ROWS if n < 0 else DEFAULT_ROWS
        self.limit_given = n != 0
        self.has_day = bool(raw.get("day_from"))
        self.day_from = self._day(raw.get("day_from")) or D.today_local()
        self.day_to = self._day(raw.get("day_to")) or self.day_from
        if self.day_to < self.day_from:
            self.day_from, self.day_to = self.day_to, self.day_from
        self.branch = self.teacher = None
        self.gids = None  # None - filtr yo'q
        self.group_filter = False
        self.labels = []

    @staticmethod
    def _int(v):
        try:
            return int(v or 0)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _day(v):
        if not v:
            return None
        try:
            d = date.fromisoformat(str(v))
        except ValueError:
            raise ReportError("Sanani tushunmadim, masalan \"20-dekabr\" deb yozing")
        if d > D.today_local():
            raise ReportError(f"{d.isoformat()} hali kelmagan")
        return d

    @staticmethod
    def _month(v):
        v, cur = str(v or ""), D.current_month()
        if not v:
            return cur
        if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", v):
            raise ReportError("Oyni tushunmadim, masalan \"noyabr\" deb yozing")
        if v > cur:
            raise ReportError(f"{v} oyi hali kelmagan")
        return v

    async def load(self, db):
        self.groups = await db.fetchall(
            "SELECT g.id, g.name, g.teacher_id, g.branch_id, g.archived, g.lesson_days, g.lesson_time, "
            "COALESCE(u.full_name,'O''qituvchisiz') AS teacher, COALESCE(b.name,'Filialsiz') AS branch "
            "FROM groups g LEFT JOIN users u ON u.tg_id=g.teacher_id LEFT JOIN branches b ON b.id=g.branch_id "
            "ORDER BY g.name")
        self.by_id = {g["id"]: g for g in self.groups}
        keep = self.groups
        if self.raw.get("branch"):
            self.branch = await self._one(db, "SELECT id, name FROM branches", "name", self.raw["branch"], "filial")
            self.labels.append(f"🏢 {self.branch['name']}")
            keep = [g for g in keep if g["branch_id"] == self.branch["id"]]
        if self.raw.get("teacher"):
            self.teacher = await self._one(db, "SELECT u.tg_id AS id, u.full_name AS name FROM users u "
                                           "JOIN teachers t ON t.tg_id=u.tg_id", "name", self.raw["teacher"],
                                           "o'qituvchi")
            self.labels.append(f"👨‍🏫 {self.teacher['name']}")
            keep = [g for g in keep if g["teacher_id"] == self.teacher["id"]]
        if self.raw.get("group") and not self.raw.get("student"):
            found = match([g for g in keep if not g["archived"]], "name", self.raw["group"])
            if not found:
                raise ReportError(f"\"{self.raw['group']}\" degan guruh topilmadi")
            self.group_filter, keep = True, found
            names = [g["name"] for g in found]
            self.labels.append("📚 " + ", ".join(names[:4]) + (f" va yana {len(names) - 4} ta" if len(names) > 4 else ""))
        if self.branch or self.teacher or self.group_filter:
            self.gids = {g["id"] for g in keep}
        return self

    @staticmethod
    async def _one(db, sql, key, text, what):
        found = match(await db.fetchall(sql), key, text)
        if not found:
            raise ReportError(f"\"{text}\" degan {what} topilmadi")
        if len(found) > 1:
            raise ReportError(f"\"{text}\" bir nechta {what}ga mos keldi: " +
                              ", ".join(r[key] for r in found[:6]) + ". To'liqroq yozing")
        return found[0]

    def has(self, gid):
        return self.gids is None or gid in self.gids

    def bucket(self, gid):
        """Guruhni tanlangan kesim (guruh/filial/o'qituvchi) nomiga aylantiradi."""
        g = self.by_id.get(gid)
        if not g:
            return "O'chirilgan guruhlar"
        return g[{"branch": "branch", "teacher": "teacher"}.get(self.by, "name")]

    def cut(self, lines):
        rest = len(lines) - self.limit
        return lines if rest <= 0 else lines[:self.limit] + [
            f"… va yana {rest} ta" + (" (hammasi kerak bo'lsa: \"hammasini ko'rsat\")" if self.limit < MAX_ROWS else "")]


def _pct(a, b):
    return round(a * 100 / b) if b else None


def _p(v):
    return "—" if v is None else f"{v}%"


def _full(s):
    return f"{s['last_name']} {s['first_name']}"


async def _active_students(db, q):
    rows = await db.fetchall(
        "SELECT s.*, g.name AS gname, g.branch_id AS gbranch FROM students s JOIN groups g ON g.id=s.group_id "
        "WHERE s.hidden=0 AND g.archived=0 ORDER BY g.name, s.last_name, s.first_name")
    return [s for s in rows if q.has(s["group_id"])]


async def _debts(db, q, month, students):
    """{student_id: ketma-ket to'lanmagan oylar soni} - D.group_debt_months bilan bir xil hisob,
    lekin hamma guruh uchun bir yo'la."""
    default = await D.get_setting(db, "qarzdorlik_boshlanish_oyi", D.DEBT_FLOOR_MONTH_DEFAULT)
    floors = {b["id"]: b["debt_floor_month"] or default for b in await db.fetchall("SELECT * FROM branches")}
    paid = {}
    for r in await db.fetchall("SELECT DISTINCT student_id, month FROM payments"):
        paid.setdefault(r["student_id"], set()).add(r["month"])
    out = {}
    for s in students:
        if s["is_registry"] or s["frozen"]:
            continue
        floor = D._student_floor_month(floors.get(s["gbranch"], default), s["joined_at"])
        n = D._consecutive_unpaid(paid.get(s["id"], set()), month, floor)
        if n:
            out[s["id"]] = n
    return out


async def _income(db, q, month):
    """{group_id: tushum} (o'chirilgan guruhlar faqat filtrsiz so'rovda)."""
    rows = await db.fetchall("SELECT group_id, SUM(amount) AS t FROM payments WHERE month=? GROUP BY group_id", (month,))
    return {r["group_id"]: r["t"] for r in rows if q.has(r["group_id"])}


async def _att(db, q, month):
    """{group_id: (kelgan, jami)}"""
    rows = await db.fetchall("SELECT group_id, SUM(present) AS p, COUNT(*) AS n FROM attendance WHERE day LIKE ? "
                             "GROUP BY group_id", (month + "-%",))
    return {r["group_id"]: (r["p"], r["n"]) for r in rows if q.has(r["group_id"])}


def _utc_range(first, last):
    """Mahalliy kunlar oralig'ini created_at (UTC) bilan solishtirish uchun chegaralar."""
    start = datetime(first.year, first.month, first.day) - timedelta(hours=D.TZ_OFFSET)
    end = datetime(last.year, last.month, last.day) + timedelta(days=1) - timedelta(hours=D.TZ_OFFSET)
    return start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S")


def _days_label(q):
    a, b = q.day_from.isoformat(), q.day_to.isoformat()
    return a if a == b else f"{a} – {b}"


# ---------------- Hisobotlar: har biri (sarlavha, davr, qatorlar) qaytaradi ----------------
async def overview(db, q):
    prev = D.prev_month(q.month)
    students = await _active_students(db, q)

    async def one(month):
        inc, att, debts = await asyncio.gather(_income(db, q, month), _att(db, q, month),
                                               _debts(db, q, month, students))
        reg = await db.fetchall("SELECT group_id, SUM(rate) AS t FROM attendance WHERE present=1 AND day LIKE ? "
                                "GROUP BY group_id", (month + "-%",))
        sal = None
        if not q.group_filter and not q.teacher:
            ts = await db.fetchall("SELECT tg_id FROM teachers")
            res = await asyncio.gather(*(D.teacher_salary(db, t["tg_id"], month, q.branch and q.branch["id"])
                                         for t in ts))
            sal = sum(r[3] for r in res if r)
        return {"inc": sum(inc.values()), "reg": sum(r["t"] or 0 for r in reg if q.has(r["group_id"])), "sal": sal,
                "debt": len(debts), "att": _pct(sum(p for p, _ in att.values()), sum(n for _, n in att.values()))}
    cur, old = await one(q.month), await one(prev)
    diff = cur["inc"] - old["inc"]
    out = [f"💵 Tushum: {money(cur['inc'])}",
           f"     {prev}: {money(old['inc'])} ({'▲ +' if diff >= 0 else '▼ -'}{money(abs(diff))})"]
    if cur["reg"]:
        out.append(f"🏛 Reyestr (davlat): {money(cur['reg'])}")
    if cur["sal"] is not None:
        out += [f"👨‍🏫 O'qituvchilar oyligi: {money(cur['sal'])}",
                f"🏦 Qolgan: {money(cur['inc'] + cur['reg'] - cur['sal'])}"]
    out += [f"👥 O'quvchilar (hozir): {len(students)} ta",
            f"❌ Qarzdorlar: {cur['debt']} ta ({prev}: {old['debt']} ta)",
            f"📋 Davomat: {_p(cur['att'])} ({prev}: {_p(old['att'])})"]
    if q.month == D.current_month():
        out += ["", f"ℹ️ {q.month} hali tugamagan, {prev} esa to'liq oy."]
    return "Umumiy holat", q.month, out


async def income(db, q):
    data = {}
    for gid, t in (await _income(db, q, q.month)).items():
        data[q.bucket(gid)] = data.get(q.bucket(gid), 0) + t
    if q.asc:  # "eng kam" so'ralganda tushumi umuman yo'qlar ham chiqishi kerak
        for g in q.groups:
            if not g["archived"] and q.has(g["id"]):
                data.setdefault(q.bucket(g["id"]), 0)
    rows = sorted(data.items(), key=lambda x: (x[1] if q.asc else -x[1], x[0]))
    out = [f"Jami: {money(sum(data.values()))}", ""]
    return "Tushum", q.month, out + q.cut([f"{n}. {name}: {money(t)}" for n, (name, t) in enumerate(rows, 1)])


async def payments(db, q):
    lo, hi = _utc_range(q.day_from, q.day_to)
    rows = [r for r in await db.fetchall(
        "SELECT p.*, s.first_name, s.last_name FROM payments p LEFT JOIN students s ON s.id=p.student_id "
        "WHERE p.created_at>=? AND p.created_at<? ORDER BY p.id DESC", (lo, hi)) if q.has(r["group_id"])]
    out = [f"Jami: {money(sum(r['amount'] for r in rows))} ({len(rows)} ta to'lov)"]
    ways = {}
    for r in rows:
        k = D.PAY_METHODS.get(r["method"], "Usuli yozilmagan")
        ways[k] = ways.get(k, 0) + r["amount"]
    if len(ways) > 1:
        out += [f"• {k}: {money(v)}" for k, v in sorted(ways.items(), key=lambda x: -x[1])]
    if rows:
        out.append("")
    lines = [f"{D.show_time(r['created_at'])[5:]} · {_full(r) if r['last_name'] is not None else 'Nomaʼlum'}: "
             f"{money(r['amount'])}" + (f" ({r['month']} uchun)" if r["month"] != D.current_month() else "")
             for r in rows]
    return "Kiritilgan to'lovlar", _days_label(q), out + q.cut(lines)


async def debtors(db, q):
    students = await _active_students(db, q)
    debts = {k: v for k, v in (await _debts(db, q, q.month, students)).items() if v >= max(q.min, 1)}
    people = [s for s in students if s["id"] in debts]
    out = [f"Jami: {len(people)} ta" + (f" ({q.min} oy va undan ko'p)" if q.min > 1 else ""), ""]
    if q.by in ("group", "branch", "teacher"):
        n, total = {}, {}
        for s in students:
            k = q.bucket(s["group_id"])
            total[k] = total.get(k, 0) + 1
            n[k] = n.get(k, 0) + (s["id"] in debts)
        rows = sorted(n.items(), key=lambda x: (x[1] if q.asc else -x[1], x[0]))
        lines = [f"{i}. {k}: {v} ta ({total[k]} o'quvchidan, {_p(_pct(v, total[k]))})" for i, (k, v) in enumerate(rows, 1)]
    else:
        people.sort(key=lambda s: -debts[s["id"]])
        lines = [f"{i}. {_full(s)} ({s['gname']}) - {debts[s['id']]} oy" + (f" · {s['phone']}" if s["phone"] else "")
                 for i, s in enumerate(people, 1)]
    return "Qarzdorlar", q.month, out + q.cut(lines)


async def attendance(db, q):
    if q.by == "student":
        students = {s["id"]: s for s in await _active_students(db, q)}
        rows = [(students[r["student_id"]], r["p"], r["n"]) for r in await db.fetchall(
            "SELECT student_id, SUM(present) AS p, COUNT(*) AS n FROM attendance WHERE day LIKE ? GROUP BY student_id",
            (q.month + "-%",)) if r["student_id"] in students and r["n"] - r["p"] >= q.min]
        rows.sort(key=lambda x: (x[1] / x[2] if q.asc else -x[1] / x[2], -x[2]))
        lines = [f"{i}. {_full(s)} ({s['gname']}): {_p(_pct(p, n))}, {n} darsdan {n - p} tasida yo'q"
                 for i, (s, p, n) in enumerate(rows, 1)]
        return "O'quvchilar davomati", q.month, q.cut(lines) or ["Mos o'quvchi topilmadi."]
    data = {}
    for gid, (p, n) in (await _att(db, q, q.month)).items():
        a, b = data.get(q.bucket(gid), (0, 0))
        data[q.bucket(gid)] = (a + p, b + n)
    if not data:
        return "Davomat", q.month, ["Bu davrda davomat olinmagan."]
    rows = sorted(data.items(), key=lambda x: (x[1][0] / x[1][1] * (1 if q.asc else -1), x[0]))
    out = [f"O'rtacha: {_p(_pct(sum(p for p, _ in data.values()), sum(n for _, n in data.values())))}", ""]
    return "Davomat", q.month, out + q.cut([f"{i}. {k}: {_p(_pct(p, n))}" for i, (k, (p, n)) in enumerate(rows, 1)])


async def absence_streak(db, q):
    need = q.min or 3
    students = {s["id"]: s for s in await _active_students(db, q) if not s["frozen"]}
    since = (D.today_local() - timedelta(days=STREAK_DAYS)).isoformat()
    streak, closed = {}, set()
    for r in await db.fetchall("SELECT student_id, day, present, status FROM attendance WHERE day>=? "
                               "ORDER BY day DESC, id DESC", (since,)):
        sid = r["student_id"]
        if sid not in students or sid in closed:
            continue
        st = A.norm_status(r["status"], r["present"])
        if st in ("absent", "excused"):
            streak.setdefault(sid, []).append((r["day"], st))
        else:
            closed.add(sid)
    rows = sorted(((students[k], v) for k, v in streak.items() if len(v) >= need), key=lambda x: -len(x[1]))
    lines = []
    for i, (s, v) in enumerate(rows, 1):
        exc = sum(1 for _, st in v if st == "excused")
        lines.append(f"{i}. {_full(s)} ({s['gname']}): {len(v)} ta dars, {A.fmt_day(v[-1][0])} dan beri" +
                     (f" ({exc} tasi sababli)" if exc else "") + (f" · {s['phone']}" if s["phone"] else ""))
    return f"Oxirgi {need} va undan ko'p darsga ketma-ket kelmaganlar", "hozirgi holat", \
        q.cut(lines) or ["Bunday o'quvchi yo'q 👍"]


async def absent_list(db, q):
    rows = [r for r in await db.fetchall(
        "SELECT a.group_id, a.day, a.present, a.status, s.first_name, s.last_name, s.phone FROM attendance a "
        "JOIN students s ON s.id=a.student_id WHERE s.hidden=0 AND a.day>=? AND a.day<=? ORDER BY a.day DESC, s.last_name",
        (q.day_from.isoformat(), q.day_to.isoformat())) if q.has(r["group_id"])]
    if not rows:
        return "Darsga kelmaganlar", _days_label(q), ["Bu kunda davomat olinmagan."]
    miss = [(r, A.norm_status(r["status"], r["present"])) for r in rows]
    miss = [(r, st) for r, st in miss if st in ("absent", "excused")]
    one = q.day_from == q.day_to
    lines = [f"{i}. {_full(r)} ({q.by_id[r['group_id']]['name'] if r['group_id'] in q.by_id else '-'})" +
             ("" if one else f" {A.fmt_day(r['day'])}") + (" - sababli" if st == "excused" else "") +
             (f" · {r['phone']}" if r["phone"] else "") for i, (r, st) in enumerate(miss, 1)]
    return "Darsga kelmaganlar", _days_label(q), [f"Jami: {len(miss)} ta ({len(rows)} belgidan)", ""] + q.cut(lines)


async def salary(db, q):
    ts = await db.fetchall("SELECT u.tg_id, u.full_name FROM users u JOIN teachers t ON t.tg_id=u.tg_id "
                           "ORDER BY u.full_name")
    if q.teacher:
        ts = [t for t in ts if t["tg_id"] == q.teacher["id"]]
    elif q.group_filter:
        own = {q.by_id[g]["teacher_id"] for g in q.gids}
        ts = [t for t in ts if t["tg_id"] in own]
    res = await asyncio.gather(*(D.teacher_salary(db, t["tg_id"], q.month, q.branch and q.branch["id"]) for t in ts))
    adv = {r["teacher_id"]: r["t"] for r in await db.fetchall(
        "SELECT teacher_id, SUM(amount) AS t FROM advances WHERE month=? GROUP BY teacher_id", (q.month,))}
    rows = [(t, r[3]) for t, r in zip(ts, res) if r and (r[3] or not q.branch)]
    rows.sort(key=lambda x: x[1] if q.asc else -x[1])
    lines = []
    for i, (t, s) in enumerate(rows, 1):
        a = adv.get(t["tg_id"], 0)
        lines.append(f"{i}. {t['full_name']}: {money(s)}" +
                     (f"\n     avans {money(a)}, qo'lga {money(s - a)}" if a and not q.branch else ""))
    return "O'qituvchilar oyligi", q.month, [f"Jami: {money(sum(s for _, s in rows))}", ""] + q.cut(lines)


# Shart: (sarlavha, tekshiruv). s["parents"] - botga ulangan ota-onalar soni.
STUDENT_FILTERS = {
    "no_phone": ("Telefon raqami yozilmagan o'quvchilar", lambda s: len(re.sub(r"\D", "", s["phone"] or "")) < 7),
    "no_parent": ("Ota-onasi botga ulanmagan o'quvchilar", lambda s: not s["parents"]),
    "parent": ("Ota-onasi botga ulangan o'quvchilar", lambda s: s["parents"]),
    "frozen": ("Muzlatilgan o'quvchilar", lambda s: s["frozen"]),
    "registry": ("Reyestr o'quvchilari", lambda s: s["is_registry"]),
    "": ("O'quvchilar ro'yxati", lambda s: True),
}


async def students(db, q):
    flt = q.raw.get("filter") if q.raw.get("filter") in STUDENT_FILTERS else ""
    title, ok = STUDENT_FILTERS[flt]
    grade = re.sub(r"\D", "", str(q.raw.get("grade") or ""))
    people = await _active_students(db, q)
    if grade:
        people = [s for s in people if re.sub(r"\D", "", str(s["grade"])) == grade]
        q.labels.append(f"🏫 {grade}-sinf")
    linked = {r["student_id"]: r["n"] for r in await db.fetchall(
        "SELECT student_id, COUNT(*) AS n FROM parent_links GROUP BY student_id")}
    found = [s for s in people if ok({**s, "parents": linked.get(s["id"], 0)})]
    out = [f"Jami: {len(found)} ta" + (f" ({len(people)} o'quvchidan)" if flt else ""), ""]
    if q.by in ("group", "branch", "teacher"):
        n = {}
        for s in found:
            n[q.bucket(s["group_id"])] = n.get(q.bucket(s["group_id"]), 0) + 1
        rows = sorted(n.items(), key=lambda x: (x[1] if q.asc else -x[1], x[0]))
        lines = [f"{i}. {k}: {v} ta" for i, (k, v) in enumerate(rows, 1)]
    else:
        if not q.limit_given:  # ro'yxat so'ralgan, qisqartirilmaydi
            q.limit = MAX_ROWS
        lines = [f"{i}. {_full(s)} ({s['grade']}-sinf, {s['gname']})" +
                 (f" · {s['phone']}" if s["phone"] and flt != "no_phone" else "") for i, s in enumerate(found, 1)]
    return title, "hozirgi holat", out + q.cut(lines)


async def groups(db, q):
    students = await _active_students(db, q)
    n = {}
    for s in students:
        n[s["group_id"]] = n.get(s["group_id"], 0) + 1
    rows = [g for g in q.groups if not g["archived"] and q.has(g["id"])]
    if q.by in ("branch", "teacher"):
        data = {}
        for g in rows:
            a, b = data.get(q.bucket(g["id"]), (0, 0))
            data[q.bucket(g["id"])] = (a + 1, b + n.get(g["id"], 0))
        items = sorted(data.items(), key=lambda x: (x[1][1] if q.asc else -x[1][1], x[0]))
        lines = [f"{i}. {k}: {b} o'quvchi, {a} guruh" for i, (k, (a, b)) in enumerate(items, 1)]
    else:
        rows.sort(key=lambda g: (n.get(g["id"], 0) if q.asc else -n.get(g["id"], 0), g["name"]))
        lines = [f"{i}. {g['name']}: {n.get(g['id'], 0)} o'quvchi · {g['teacher']} · {g['branch']}"
                 for i, g in enumerate(rows, 1)]
    return "Guruhlar va o'quvchilar", "hozirgi holat", \
        [f"Jami: {len(rows)} guruh, {len(students)} o'quvchi", ""] + q.cut(lines)


async def movement(db, q):
    rows = [r for r in await db.fetchall(
        "SELECT s.first_name, s.last_name, s.group_id, s.joined_at, s.archived, s.archived_at, g.name AS gname "
        "FROM students s LEFT JOIN groups g ON g.id=s.group_id WHERE (s.hidden=0 OR s.archived=1) AND "
        "(s.joined_at LIKE ? OR (s.archived=1 AND s.archived_at LIKE ?)) ORDER BY s.last_name", (q.month + "%", q.month + "%"))
        if q.has(r["group_id"])]
    new = [r for r in rows if (r["joined_at"] or "").startswith(q.month)]
    gone = [r for r in rows if r["archived"] and (r["archived_at"] or "").startswith(q.month)]
    out = [f"➕ Qo'shildi: {len(new)} ta"] + q.cut([f"• {_full(r)} ({r['gname'] or '-'})" for r in new])
    out += ["", f"➖ Ketdi (o'chirilgan): {len(gone)} ta"] + q.cut([f"• {_full(r)} ({r['gname'] or '-'})" for r in gone])
    return "Yangi kelgan va ketgan o'quvchilar", q.month, out


async def exams(db, q):
    rows = [r for r in await db.fetchall(
        "SELECT e.group_id, e.max_score, es.student_id, es.score, s.first_name, s.last_name FROM exam_scores es "
        "JOIN exams e ON e.id=es.exam_id JOIN students s ON s.id=es.student_id "
        "WHERE e.day LIKE ? AND s.hidden=0", (q.month + "-%",)) if q.has(r["group_id"]) and r["max_score"]]
    if not rows:
        return "Nazorat natijalari", q.month, ["Bu oyda nazorat natijasi kiritilmagan."]
    data = {}
    for r in rows:
        k = (r["student_id"], f"{_full(r)} ({q.bucket(r['group_id'])})") if q.by == "student" else q.bucket(r["group_id"])
        data.setdefault(k, []).append(r["score"] * 100 / r["max_score"])
    items = sorted(((k[1] if isinstance(k, tuple) else k, sum(v) / len(v), len(v)) for k, v in data.items()),
                   key=lambda x: (x[1] if q.asc else -x[1], x[0]))
    return "Nazorat natijalari (o'rtacha foiz)", q.month, \
        q.cut([f"{i}. {k}: {round(p)}% ({n} ta natija)" for i, (k, p, n) in enumerate(items, 1)])


async def teacher_checkins(db, q):
    lo, hi = (q.day_from.isoformat(), q.day_to.isoformat()) if q.has_day else (q.month + "-01", q.month + "-31")
    rows = [r for r in await db.fetchall(
        "SELECT tc.teacher_id, tc.group_id, tc.day, tc.status, tc.created_at, "
        "COALESCE(u.full_name,'Noma''lum') AS name FROM teacher_checkins tc LEFT JOIN users u ON u.tg_id=tc.teacher_id "
        "WHERE tc.day>=? AND tc.day<=? ORDER BY tc.day DESC, tc.created_at", (lo, hi)) if q.has(r["group_id"])]
    title, when = "O'qituvchilar davomati (Face ID)", _days_label(q) if q.has_day else q.month
    if not rows:
        return title, when, ["Bu davrda yozuv yo'q."]
    if q.has_day and q.day_from == q.day_to:
        lines = []
        for r in rows:
            g = q.by_id.get(r["group_id"])
            st = "❌ kelmagan" if r["status"] == "absent" else \
                f"{'🕒 kechikkan' if r['status'] == 'late' else '✅ vaqtida'}, {D.show_time(r['created_at'])[11:]}"
            lines.append(f"• {r['name']} ({g['name'] if g else '-'}): {st}")
        return title, when, q.cut(lines)
    data = {}
    for r in rows:
        d = data.setdefault(r["teacher_id"], {"name": r["name"], "present": 0, "late": 0, "absent": 0})
        d[r["status"] if r["status"] in ("late", "absent") else "present"] += 1
    items = sorted(data.values(), key=lambda d: ((d["late"] + d["absent"]) * (1 if q.asc else -1), d["name"]))
    return title, when, q.cut([f"{i}. {d['name']}: ✅ {d['present']} vaqtida, 🕒 {d['late']} kechikkan, "
                               f"❌ {d['absent']} kelmagan" for i, d in enumerate(items, 1)])


async def leads(db, q):
    y, m = map(int, q.month.split("-"))
    first = date(y, m, 1)
    lo, hi = _utc_range(first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1))
    cond, args = (" AND (branch_id=? OR branch_id IS NULL)", (q.branch["id"],)) if q.branch else ("", ())
    cnt = {r["status"]: r["n"] for r in await db.fetchall(
        f"SELECT status, COUNT(*) AS n FROM leads WHERE created_at>=? AND created_at<?{cond} GROUP BY status",
        (lo, hi) + args)}
    out = [f"Shu oyda yozilganlar: {sum(cnt.values())} ta"]
    out += [f"• {label}: {cnt[k]} ta" for k, label in D.LEAD_STATUS_LABELS.items() if cnt.get(k)]
    sources, reasons = await D.lead_stats(db, q.branch and q.branch["id"])
    if sources:
        out += ["", "Manbalar (hamma vaqt uchun):"] + [
            f"• {r['source']}: {r['total']} ta, {r['won']} tasi o'quvchi bo'ldi ({_p(_pct(r['won'], r['total']))})"
            for r in sources[:8]]
    if reasons:
        out += ["", "Voz kechish sabablari (hamma vaqt uchun):"] + [f"• {r['reason']}: {r['n']} ta" for r in reasons[:8]]
    return "Lidlar", q.month, out


async def student_card(db, sid):
    s = await db.fetchone("SELECT s.*, g.name AS gname, u.full_name AS tname FROM students s "
                          "JOIN groups g ON g.id=s.group_id LEFT JOIN users u ON u.tg_id=g.teacher_id "
                          "WHERE s.id=? AND s.hidden=0", (sid,))
    if not s:
        return "O'quvchi topilmadi (o'chirilgan bo'lishi mumkin)."
    month = D.current_month()
    if s["is_registry"] or s["frozen"]:
        debt = "reyestr (davlat to'laydi)" if s["is_registry"] else "muzlatilgan"
    else:
        n = await D.student_debt_months(db, sid)
        debt = f"❌ {n} oy qarzi bor" if n else "✅ qarzi yo'q"
    out = [f"👤 {_full(s)}", f"🏫 {s['grade']}-sinf · 📚 {s['gname']}" + (f" · {s['tname']}" if s["tname"] else "")]
    if s["phone"]:
        out.append(f"📞 {s['phone']}")
    if s["joined_at"]:
        out.append(f"📅 Qo'shilgan: {s['joined_at']}")
    out.append(f"💳 {debt}")
    pays = await db.fetchall("SELECT month, SUM(amount) AS t FROM payments WHERE student_id=? GROUP BY month "
                             "ORDER BY month DESC LIMIT 6", (sid,))
    if pays:
        out += ["", "To'lovlari:"] + [f"• {p['month']}: {money(p['t'])}" for p in pays]
    att = await db.fetchall("SELECT day, present, status FROM attendance WHERE student_id=? ORDER BY day DESC LIMIT 40",
                            (sid,))
    cur = [a for a in att if a["day"].startswith(month)]
    if att:
        came = sum(1 for a in cur if a["present"])
        marks = " ".join(A.fmt_day(a["day"]) + A.STATUSES[A.norm_status(a["status"], a["present"])][0]
                         for a in reversed(att[:6]))
        out += ["", f"📋 Shu oy: {len(cur)} darsdan {came} tasiga kelgan ({_p(_pct(came, len(cur)))})",
                f"Oxirgi darslar: {marks}"]
    ex = await db.fetchall("SELECT e.title, e.day, e.max_score, es.score FROM exam_scores es JOIN exams e "
                           "ON e.id=es.exam_id WHERE es.student_id=? ORDER BY e.day DESC LIMIT 5", (sid,))
    if ex:
        out += ["", "📝 Nazoratlar:"] + [f"• {A.fmt_day(e['day'])} {e['title']}: {e['score']:g}/{e['max_score']}" for e in ex]
    return "\n".join(out)


REPORTS = {f.__name__: f for f in (overview, income, payments, debtors, attendance, absence_streak, absent_list,
                                   salary, students, groups, movement, exams, teacher_checkins, leads)}


async def run(db, raw):
    """-> (matn, [o'quvchi tugmalari]). Xato bo'lsa ReportError."""
    q = await Query(raw).load(db)
    if raw.get("report") == "student" or raw.get("student"):
        if not raw.get("student"):
            raise ReportError("Qaysi o'quvchi? Ismini ham yozing")
        found, sure = find_students(await _active_students(db, q), raw["student"], str(raw.get("group") or ""))
        if not found:
            raise ReportError(f"\"{raw['student']}\" degan o'quvchi topilmadi")
        if sure:
            return await student_card(db, found[0]["id"]), []
        return f"❓ \"{raw['student']}\" - qaysi o'quvchi?", found[:8]
    title, when, lines = await REPORTS[raw["report"]](db, q)
    return "\n".join([f"📊 {title}", " · ".join([f"📅 {when}", *q.labels]), "", *lines]), []
