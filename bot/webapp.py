"""Telegram Mini App uchun veb-server: davomat sahifasi va direktor paneli.

Autentifikatsiya: Telegram WebApp initData imzosi (BOT_TOKEN bilan HMAC) tekshiriladi,
rol bazadan olinadi. Hech qanday parol yoki alohida login yo'q.
"""
import asyncio
import base64
import calendar
import hashlib
import hmac
import html
import io
import json
import logging
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, quote

from aiohttp import web

from . import attendance as A
from . import db as D
from . import faceverify as FV
from . import jadval as J
from . import maplink
from . import odam as O
from .config import BOT_TOKEN, CENTER_NAME, CHECKIN_RADIUS_M
from .handlers import normalize_phone, can_access_group

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
MAX_AUTH_AGE = 24 * 3600
WD_SHORT = {"1": "Du", "2": "Se", "3": "Ch", "4": "Pa", "5": "Ju", "6": "Sh", "7": "Ya"}


def verify_init_data(init_data: str, token: str, max_age: int = MAX_AUTH_AGE):
    """initData to'g'ri imzolangan bo'lsa user dict qaytaradi, aks holda None."""
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        got = pairs.pop("hash", "")
        if not got:
            return None
        check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, got):
            return None
        if time.time() - int(pairs.get("auth_date", "0")) > max_age:
            return None
        return json.loads(pairs["user"])
    except Exception:
        return None


@web.middleware
async def errors_mw(request, handler):
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except Exception as e:
        log.exception("Veb xatosi: %s", request.path)
        return web.json_response({"error": f"Server xatosi: {e}"}, status=500)


async def auth(request):
    uid = None
    dl = request.query.get("dl")
    if dl:
        from .dltoken import verify as verify_dl
        uid = verify_dl(dl)
    if uid is None:
        user = verify_init_data(request.headers.get("X-Init-Data", ""), BOT_TOKEN)
        if not user:
            raise web.HTTPUnauthorized(text=json.dumps({"error": "Telegram orqali qayta oching"}),
                                       content_type="application/json")
        uid = user["id"]
    db = request.app["db"]
    row = await db.fetchone("SELECT full_name, role FROM users WHERE tg_id=?", (uid,))
    if not row:
        raise web.HTTPForbidden(text=json.dumps({"error": "Siz ro'yxatda yo'qsiz"}),
                                content_type="application/json")
    return uid, row["role"], row["full_name"]


async def api_dl_token(request):
    uid, _, _ = await auth(request)
    from .dltoken import make as make_dl
    return web.json_response({"token": make_dl(uid)})


async def auth_any(request):
    """Faqat Telegram imzosini tekshiradi, users jadvalida bo'lishi shart emas (ota-ona sahifasi uchun)."""
    user = verify_init_data(request.headers.get("X-Init-Data", ""), BOT_TOKEN)
    if not user:
        raise web.HTTPUnauthorized(text=json.dumps({"error": "Telegram orqali qayta oching"}),
                                   content_type="application/json")
    return user["id"]


async def can_access(db, uid, role, gid) -> bool:
    return await can_access_group(db, uid, gid)


async def debtor_counts_by_group(db, paid_ids):
    """Har guruhdagi qarzdorlar soni (reyestrsiz, muzlatilmagan, to'lamagan). paid_ids bo'sh bo'lsa ham
    to'g'ri ishlaydi ('NOT IN ()' SQL'da bo'sh ro'yxat bilan ishlamaydi, shuning uchun shart emas bo'lsa
    qo'shilmaydi). Muzlatilgan (tanaffusdagi) o'quvchilar hech qachon qarzdor hisoblanmaydi."""
    if paid_ids:
        ph = ",".join("?" * len(paid_ids))
        rows = await db.fetchall(
            f"SELECT group_id, COUNT(*) n FROM students WHERE hidden=0 AND is_registry=0 AND frozen=0 "
            f"AND id NOT IN ({ph}) GROUP BY group_id", tuple(paid_ids))
    else:
        rows = await db.fetchall(
            "SELECT group_id, COUNT(*) n FROM students WHERE hidden=0 AND is_registry=0 AND frozen=0 GROUP BY group_id")
    return {r["group_id"]: r["n"] for r in rows}


def bad(msg, status=400):
    return web.json_response({"error": msg}, status=status)


# ---------------- sahifa ----------------
async def index(request):
    return web.FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


async def parent_index(request):
    return web.FileResponse(STATIC / "parent.html", headers={"Cache-Control": "no-store"})


async def health(request):
    return web.Response(text="ok")


# ---------------- API ----------------
async def api_me(request):
    uid, role, name = await auth(request)
    db = request.app["db"]
    today = D.today_local().isoformat()
    if role == "teacher":
        groups = await db.fetchall("SELECT id, name, lesson_days, lesson_time FROM groups "
                                   "WHERE teacher_id=? AND archived=0 ORDER BY name",
                                   (await D.effective_teacher_id(db, uid),))
    else:
        groups = await db.fetchall("SELECT g.id, g.name, g.lesson_days, g.lesson_time FROM groups g "
                                   "WHERE g.archived=0 ORDER BY g.name")
    counts = {r["group_id"]: r["n"] for r in await db.fetchall(
        "SELECT group_id, COUNT(*) n FROM students WHERE hidden=0 GROUP BY group_id")}
    taken = {r["group_id"] for r in await db.fetchall(
        "SELECT DISTINCT group_id FROM attendance WHERE day=?", (today,))}

    def group_out(g):
        return {"id": g["id"], "name": g["name"], "students": counts.get(g["id"], 0),
                "taken_today": g["id"] in taken, "days": g["lesson_days"], "time": g["lesson_time"],
                "schedule": D.format_lesson_schedule(g["lesson_days"], g["lesson_time"], WD_SHORT)}

    also_teaches = False
    teaching_groups = []
    if role != "teacher" and await db.fetchone("SELECT 1 FROM teachers WHERE tg_id=?", (uid,)):
        also_teaches = True
        tg_rows = await db.fetchall("SELECT id, name, lesson_days, lesson_time FROM groups "
                                    "WHERE teacher_id=? AND archived=0 ORDER BY name", (uid,))
        teaching_groups = [group_out(g) for g in tg_rows]
    is_assistant = role == "teacher" and await D.is_assistant(db, uid)
    self_checkin_enabled = False
    self_checkin_branches = []
    if not is_assistant and (role == "teacher" or also_teaches):
        t = await db.fetchone("SELECT ref_photo FROM teachers WHERE tg_id=?", (uid,))
        self_checkin_enabled = bool(t and t["ref_photo"])
        if self_checkin_enabled:
            self_checkin_branches = [dict(b) for b in await db.fetchall(
                "SELECT DISTINCT b.id, b.name FROM groups g JOIN branches b ON b.id=g.branch_id "
                "WHERE g.teacher_id=? AND g.archived=0 ORDER BY b.name", (uid,))]
    return web.json_response({
        "role": role, "name": name, "today": today,
        "is_assistant": is_assistant,
        "also_teaches": also_teaches, "teaching_groups": teaching_groups,
        "self_checkin_enabled": self_checkin_enabled, "self_checkin_branches": self_checkin_branches,
        "groups": [group_out(g) for g in groups]})


async def _checkin_status(db, g, uid, role, day, today):
    """Shu guruhda, shu kunda o'qituvchi (yoki o'zi dars beradigan direktor/admin) 'Men keldim'
    orqali o'zini tasdiqlashi kerakmi va agar kerak bo'lsa, buni bugun allaqachon qilganmi.
    Faqat bugungi kun uchun va aynan guruhning o'ziga biriktirilgan shaxs (yordamchi emas,
    rolidan qat'i nazar) submit qilayotganda ishlaydi. Namuna rasmi yuklangan har bir xodim
    uchun avtomatik talab qilinadi (alohida yoqish/o'chirish tugmasi yo'q)."""
    if day != today or not g["teacher_id"] or uid != g["teacher_id"]:
        return False, True
    t = await db.fetchone("SELECT ref_photo FROM teachers WHERE tg_id=?", (g["teacher_id"],))
    if not t or not t["ref_photo"]:
        return False, True
    if not D.checkin_window_ok(g["lesson_days"], g["lesson_time"], day):
        return False, True
    done = await db.fetchone(
        "SELECT 1 FROM teacher_checkins WHERE teacher_id=? AND day=? AND status<>'absent'",
        (g["teacher_id"], day.isoformat()))
    return True, bool(done)


async def api_attendance_get(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        gid = int(request.query.get("group", ""))
    except ValueError:
        return bad("group kerak")
    if not await can_access(db, uid, role, gid):
        return bad("Bu sizning guruhingiz emas", 403)
    today = D.today_local()
    try:
        day = date.fromisoformat(request.query.get("day") or today.isoformat())
    except ValueError:
        return bad("Sana noto'g'ri")
    g = await db.fetchone("SELECT id, name, teacher_id, lesson_days, lesson_time FROM groups WHERE id=?", (gid,))
    checkin_required, checkin_done = await _checkin_status(db, g, uid, role, day, today)
    studs = [s for s in await D.group_students(db, gid) if not s["frozen"]]
    days, hist = await A.history(db, gid, before=day.isoformat(), n=20)
    existing = await A.day_statuses(db, gid, day.isoformat())
    recent = await A.lesson_days(db, gid, 8)
    can_submit = (role != "teacher" or day != today or
                 D.lesson_window_ok(g["lesson_days"], g["lesson_time"], day))
    day_time = D.lesson_time_for_day(g["lesson_days"], g["lesson_time"], str(day.isoweekday()))
    leads = await D.group_trial_leads(db, gid)
    lead_existing = await D.lead_day_statuses(db, gid, day.isoformat())
    return web.json_response({
        "group": {"id": g["id"], "name": g["name"]}, "day": day.isoformat(), "today": today.isoformat(),
        "can_submit": can_submit, "lesson_time": day_time,
        "checkin_required": checkin_required, "checkin_done": checkin_done,
        "has_record": bool(existing), "hist_days": days, "recent_days": recent,
        "students": [{"id": s["id"], "name": f"{s['last_name']} {s['first_name']}", "grade": s["grade"],
                      "phone": s["phone"], "status": existing.get(s["id"], "present"),
                      "hist": hist.get(s["id"], {})} for s in studs],
        "leads": [{"id": r["id"], "name": f"{r['last_name']} {r['first_name']}", "grade": r["grade"],
                  "phone": r["phone"], "status": lead_existing.get(r["id"], "present")} for r in leads]})


async def api_attendance_post(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        body = await request.json()
        gid = int(body["group"])
        day = date.fromisoformat(body["day"])
        statuses = {int(k): v for k, v in body["statuses"].items()}
        lead_statuses = {int(k): v for k, v in body.get("lead_statuses", {}).items()}
    except Exception:
        return bad("So'rov noto'g'ri")
    if not await can_access(db, uid, role, gid):
        return bad("Bu sizning guruhingiz emas", 403)
    today = D.today_local()
    if day > today:
        return bad("Kelajak sanasiga davomat olib bo'lmaydi")
    if role == "teacher" and day < today - timedelta(days=30):
        return bad("30 kundan eski davomatni faqat admin o'zgartira oladi")
    if role == "teacher":
        g = await db.fetchone("SELECT teacher_id, lesson_days, lesson_time FROM groups WHERE id=?", (gid,))
        if g and not D.lesson_day_ok(g["lesson_days"], day):
            return bad("Bu kun guruhning dars kuni emas")
        if day == today and g and not D.lesson_window_ok(g["lesson_days"], g["lesson_time"], day):
            return bad("Davomat faqat dars kunida, dars vaqtidan keyingi 3 soat ichida kiritiladi")
        if g:
            checkin_required, checkin_done = await _checkin_status(db, {**g, "id": gid}, uid, role, day, today)
            if checkin_required and not checkin_done:
                return bad("Avval \"📍 Men keldim\" orqali o'zingizni tasdiqlang")
    if any(v not in A.STATUSES for v in statuses.values()) or any(v not in A.STATUSES for v in lead_statuses.values()):
        return bad("Holat noto'g'ri")
    res = await A.save_attendance(db, request.app.get("bot"), uid, gid, day, statuses, lead_statuses)
    return web.json_response({"ok": True, **res})


async def api_group_checkin_post(request):
    """'Men keldim' tugmasi (o'qituvchi yoki o'zi dars beradigan direktor/admin): joylashuvini
    va selfisini yuboradi, server filial joylashuvi bilan masofani va yuzini namuna rasm bilan
    solishtirib tasdiqlaydi."""
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        gid = int(request.match_info["gid"])
        body = await request.json()
        lat, lng = float(body["lat"]), float(body["lng"])
        photo = base64.b64decode(body["photo"])
        assert photo
    except Exception:
        return bad("So'rov noto'g'ri")
    if not await can_access_group(db, uid, gid):
        return bad("Bu sizning guruhingiz emas", 403)
    g = await db.fetchone("SELECT id, teacher_id, branch_id, lesson_days, lesson_time FROM groups WHERE id=?", (gid,))
    if not g or g["teacher_id"] != uid:
        return bad("Bu sizning guruhingiz emas", 403)
    try:
        t = await db.fetchone("SELECT ref_photo, ref_photo_left, ref_photo_right FROM teachers WHERE tg_id=?", (uid,))
    except Exception:
        log.exception("Namuna rasmni o'qishda xato: %s", uid)
        return bad("Namuna rasmda texnik xato bor, direktordan uni qayta yuklashini so'rang")
    if not t:
        return bad("Bu funksiya siz uchun yoqilmagan")
    if not D.checkin_window_ok(g["lesson_days"], g["lesson_time"], D.today_local()):
        return bad("Bugun bu guruh uchun dars kuni emas.")
    if not t["ref_photo"]:
        return bad("Direktor hali namuna rasmingizni yuklamagan")
    wait = D.checkin_opens_in(g["lesson_days"], g["lesson_time"], D.today_local(), D.now_local())
    if wait is not None:
        wait_min, lt = wait
        return bad(f"Face ID hali ochilmagan. {lt} dagi darsingizdan {D.CHECKIN_OPEN_BEFORE_MIN} daqiqa "
                   f"oldin ochiladi - {wait_min} daqiqadan keyin qayta urinib ko'ring.")
    b = await db.fetchone("SELECT lat, lng FROM branches WHERE id=?", (g["branch_id"],)) if g["branch_id"] else None
    dist = None
    if b and b["lat"] is not None and b["lng"] is not None:
        dist = D.haversine_m(lat, lng, b["lat"], b["lng"])
        if dist > CHECKIN_RADIUS_M:
            return bad(f"Siz filialdan juda uzoqdasiz ({round(dist)} m). Filial yaqinida qayta urinib ko'ring.")
    ref_photos = [p for p in (t["ref_photo"], t["ref_photo_left"], t["ref_photo_right"]) if p]
    matched, note = await FV.verify_same_person(ref_photos, photo)
    if not matched:
        return bad(note or "Yuzingiz tasdiqlanmadi, qayta urinib ko'ring")
    now = D.now_local()
    today = now.date()
    status = D.checkin_arrival_status(g["lesson_days"], g["lesson_time"], today, now)
    await D.save_teacher_checkin(db, uid, gid, today, dist, photo, status)
    return web.json_response({"ok": True})


async def api_self_checkin_post(request):
    """Alohida 'O'zimni davomat qilish' bo'limi (o'qituvchi yoki o'zi dars beradigan
    direktor/admin): biror guruhni ochmasdan, o'zi filialini tanlab, joylashuvi va selfisi
    orqali tasdiqlaydi - bu shu kungi barcha guruhlari uchun 'Men keldim' talabini birdaniga
    qondiradi."""
    uid, role, _ = await auth(request)
    db = request.app["db"]
    if await D.is_assistant(db, uid):
        return bad("Bu funksiya faqat o'qituvchining o'zi uchun", 403)
    try:
        body = await request.json()
        branch_id = int(body["branch_id"])
        lat, lng = float(body["lat"]), float(body["lng"])
        photo = base64.b64decode(body["photo"])
        assert photo
    except Exception:
        return bad("So'rov noto'g'ri")
    try:
        t = await db.fetchone("SELECT ref_photo, ref_photo_left, ref_photo_right FROM teachers WHERE tg_id=?", (uid,))
    except Exception:
        log.exception("Namuna rasmni o'qishda xato: %s", uid)
        return bad("Namuna rasmda texnik xato bor, direktordan uni qayta yuklashini so'rang")
    if not t:
        return bad("Bu funksiya siz uchun yoqilmagan")
    if not t["ref_photo"]:
        return bad("Direktor hali namuna rasmingizni yuklamagan")
    groups = await db.fetchall(
        "SELECT id, lesson_days, lesson_time FROM groups WHERE teacher_id=? AND branch_id=? AND archived=0",
        (uid, branch_id))
    if not groups:
        return bad("Siz bu filialda dars bermaysiz")
    now = D.now_local()
    today = now.date()
    today_groups = [g for g in groups if D.checkin_window_ok(g["lesson_days"], g["lesson_time"], today)]
    if not today_groups:
        return bad("Bugun bu filialdagi guruhlaringiz uchun dars kuni emas.")
    group = next((g for g in today_groups
                 if D.checkin_opens_in(g["lesson_days"], g["lesson_time"], today, now) is None), None)
    if group is None:
        wait_min, lt = min((D.checkin_opens_in(g["lesson_days"], g["lesson_time"], today, now)
                            for g in today_groups), key=lambda w: w[0])
        return bad(f"Face ID hali ochilmagan. {lt} dagi darsingizdan {D.CHECKIN_OPEN_BEFORE_MIN} daqiqa "
                   f"oldin ochiladi - {wait_min} daqiqadan keyin qayta urinib ko'ring.")
    b = await db.fetchone("SELECT lat, lng FROM branches WHERE id=?", (branch_id,))
    dist = None
    if b and b["lat"] is not None and b["lng"] is not None:
        dist = D.haversine_m(lat, lng, b["lat"], b["lng"])
        if dist > CHECKIN_RADIUS_M:
            return bad(f"Siz filialdan juda uzoqdasiz ({round(dist)} m). Filial yaqinida qayta urinib ko'ring.")
    ref_photos = [p for p in (t["ref_photo"], t["ref_photo_left"], t["ref_photo_right"]) if p]
    matched, note = await FV.verify_same_person(ref_photos, photo)
    if not matched:
        return bad(note or "Yuzingiz tasdiqlanmadi, qayta urinib ko'ring")
    status = D.checkin_arrival_status(group["lesson_days"], group["lesson_time"], today, now)
    await D.save_teacher_checkin(db, uid, group["id"], today, dist, photo, status)
    return web.json_response({"ok": True})


def _month_range(month_str):
    """'YYYY-MM' -> (oyning 1-kuni, oyning oxirgi kuni) date obyektlari."""
    y, m = map(int, month_str.split("-"))
    first = date(y, m, 1)
    last = date(y, m, calendar.monthrange(y, m)[1])
    return first, last


async def api_staff_attendance_get(request):
    """Xodimlar (namuna rasmi yuklangan o'qituvchi/direktor/admin) davomati bo'yicha
    oylik qisqa hisobot: har bir kishi uchun necha dars kuni kutilgan, nechtasida o'z vaqtida
    keldi, nechtasida kech qoldi, nechtasida umuman kelmadi."""
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    scope = await D.admin_branch_scope(db, uid, role)
    month = request.query.get("month") or D.current_month()
    try:
        first, last = _month_range(month)
    except Exception:
        return bad("Oy noto'g'ri")
    today = D.today_local()
    end = min(last, today - timedelta(days=1))
    sql = ("SELECT t.tg_id AS id, u.full_name AS name, "
           "GROUP_CONCAT(DISTINCT g.lesson_days) AS all_days "
           "FROM teachers t JOIN users u ON u.tg_id=t.tg_id "
           "LEFT JOIN groups g ON g.teacher_id=t.tg_id AND g.archived=0")
    args = ()
    if scope is not None:
        sql += " AND g.branch_id=?"
        args = (scope,)
    sql += " WHERE t.ref_photo IS NOT NULL GROUP BY t.tg_id ORDER BY u.full_name"
    teachers = await db.fetchall(sql, args)
    rows = await db.fetchall(
        "SELECT teacher_id, day, status FROM teacher_checkins WHERE day BETWEEN ? AND ?",
        (first.isoformat(), last.isoformat()))
    by_day = {}
    for r in rows:
        by_day.setdefault((r["teacher_id"], r["day"]), []).append(r["status"])

    def best(statuses):
        if "present" in statuses:
            return "present"
        if "late" in statuses:
            return "late"
        return "absent"

    out = []
    for t in teachers:
        days_set = {d for d in (t["all_days"] or "").split(",") if d}
        total = present = late = absent = 0
        d = first
        while d <= end:
            if str(d.isoweekday()) in days_set:
                total += 1
                statuses = by_day.get((t["id"], d.isoformat()))
                st = best(statuses) if statuses else "absent"
                if st == "present":
                    present += 1
                elif st == "late":
                    late += 1
                else:
                    absent += 1
            d += timedelta(days=1)
        pct = round((present + late) * 100 / total) if total else None
        out.append({"id": t["id"], "name": t["name"], "total": total,
                   "present": present, "late": late, "absent": absent, "pct": pct})
    return web.json_response({"month": month, "teachers": out})


async def api_staff_attendance_detail_get(request):
    """Bitta xodim uchun tanlangan oydagi har bir dars kuni bo'yicha davomat holati."""
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        tid = int(request.match_info["tid"])
    except ValueError:
        return bad("ID noto'g'ri")
    month = request.query.get("month") or D.current_month()
    try:
        first, last = _month_range(month)
    except Exception:
        return bad("Oy noto'g'ri")
    t = await db.fetchone("SELECT u.full_name AS name FROM teachers t JOIN users u ON u.tg_id=t.tg_id "
                          "WHERE t.tg_id=?", (tid,))
    if not t:
        return bad("Topilmadi", 404)
    today = D.today_local()
    gcols = await db.fetchall(
        "SELECT lesson_days FROM groups WHERE teacher_id=? AND archived=0", (tid,))
    days_set = set()
    for g in gcols:
        days_set |= {d for d in (g["lesson_days"] or "").split(",") if d}
    rows = await db.fetchall(
        "SELECT day, status FROM teacher_checkins WHERE teacher_id=? AND day BETWEEN ? AND ?",
        (tid, first.isoformat(), last.isoformat()))
    by_day = {}
    for r in rows:
        prev = by_day.get(r["day"])
        if prev is None or (prev == "absent") or (prev == "late" and r["status"] == "present"):
            by_day[r["day"]] = r["status"]
    days_out = []
    d = first
    end = min(last, today)
    while d <= end:
        if str(d.isoweekday()) in days_set:
            if d == today and d.isoformat() not in by_day:
                st = "pending"
            else:
                st = by_day.get(d.isoformat(), "absent")
            days_out.append({"day": d.isoformat(), "weekday": WD_SHORT[str(d.isoweekday())], "status": st})
        d += timedelta(days=1)
    return web.json_response({"month": month, "name": t["name"], "days": days_out})


async def _gather_salaries(db, month, branch_id=None):
    teachers = await db.fetchall("SELECT tg_id FROM teachers")
    res = await asyncio.gather(*(D.teacher_salary(db, t["tg_id"], month, branch_id) for t in teachers))
    return sum(r[3] for r in res if r)


async def api_dashboard(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    scope = await D.admin_branch_scope(db, uid, role)
    branch_id = scope
    if scope is None and request.query.get("branch"):
        try:
            branch_id = int(request.query["branch"])
        except Exception:
            return bad("Filial noto'g'ri")
    today = D.today_local()
    months, y, m = [], today.year, today.month
    for _ in range(6):
        months.append(f"{y}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    months.reverse()
    cur = request.query.get("month") or D.current_month()
    if cur not in months:
        return bad("Oy noto'g'ri")
    ph = ",".join("?" * len(months))
    bcond = " AND g.branch_id=?" if branch_id else ""
    bargs = (branch_id,) if branch_id else ()
    inc = {r["month"]: r["t"] for r in await db.fetchall(
        f"SELECT p.month, SUM(p.amount) t FROM payments p LEFT JOIN groups g ON g.id=p.group_id "
        f"WHERE p.month IN ({ph}){bcond} GROUP BY p.month", tuple(months) + bargs)}
    reg = {}
    for r in await db.fetchall(
            f"SELECT substr(a.day,1,7) mo, SUM(a.rate) t FROM attendance a LEFT JOIN groups g ON g.id=a.group_id "
            f"WHERE a.present=1 AND substr(a.day,1,7) IN ({ph}){bcond} GROUP BY mo", tuple(months) + bargs):
        reg[r["mo"]] = r["t"]
    gcond = " WHERE g.archived=0 AND g.branch_id=?" if branch_id else " WHERE g.archived=0"
    groups = await db.fetchall(f"""
        SELECT g.id, g.name, u.full_name AS teacher, COUNT(s.id) AS n,
               COALESCE(SUM(CASE WHEN s.is_registry=1 OR s.frozen=1 OR EXISTS(
                   SELECT 1 FROM payments p WHERE p.student_id=s.id AND p.month=?) THEN 1 ELSE 0 END),0) AS paid
        FROM groups g LEFT JOIN students s ON s.group_id=g.id AND s.hidden=0
        LEFT JOIN users u ON u.tg_id=g.teacher_id{gcond} GROUP BY g.id ORDER BY g.name""",
        (cur,) + bargs)
    g_inc = {r["group_id"]: r["t"] for r in await db.fetchall(
        "SELECT group_id, SUM(amount) t FROM payments WHERE month=? GROUP BY group_id", (cur,))}
    g_att = {r["group_id"]: (r["p"], r["n"]) for r in await db.fetchall(
        "SELECT group_id, SUM(present) p, COUNT(*) n FROM attendance WHERE day LIKE ? GROUP BY group_id",
        (cur + "-%",))}
    out_groups = []
    for g in groups:
        p, n = g_att.get(g["id"], (0, 0))
        out_groups.append({"id": g["id"], "name": g["name"], "teacher": g["teacher"] or "-", "students": g["n"],
                           "debtors": g["n"] - g["paid"], "income": g_inc.get(g["id"], 0),
                           "att": round(p * 100 / n) if n else None})
    # Jami sonda ikki guruhda o'qiydigan o'quvchi bitta sanaladi (guruhlar kesimida har birida ko'rinadi).
    heads = await db.fetchone(
        "SELECT COUNT(DISTINCT COALESCE(s.person_id,s.id)) n, COUNT(DISTINCT CASE WHEN s.is_registry=0 AND s.frozen=0 "
        "AND NOT EXISTS(SELECT 1 FROM payments p WHERE p.student_id=s.id AND p.month=?) "
        f"THEN COALESCE(s.person_id,s.id) END) debt FROM students s JOIN groups g ON g.id=s.group_id{gcond} AND s.hidden=0",
        (cur,) + bargs)
    total_students, total_debtors = heads["n"], heads["debt"]
    att_all = await db.fetchone(
        f"SELECT COALESCE(SUM(a.present),0) p, COUNT(*) n FROM attendance a LEFT JOIN groups g ON g.id=a.group_id "
        f"WHERE a.day LIKE ?{bcond}", (cur + "-%",) + bargs)
    orphan = await db.fetchone(
        "SELECT COALESCE(SUM(p.amount),0) t FROM payments p "
        "WHERE p.month=? AND NOT EXISTS(SELECT 1 FROM groups g WHERE g.id=p.group_id)", (cur,))
    data = {
        "role": role, "month": cur, "branch": branch_id, "orphan_income": orphan["t"],
        "months": [{"month": mo, "income": inc.get(mo, 0), "registry": reg.get(mo, 0)} for mo in months],
        "groups": out_groups, "students": total_students, "debtors": total_debtors,
        "att": round(att_all["p"] * 100 / att_all["n"]) if att_all["n"] else None}
    if role == "director":
        sal = await _gather_salaries(db, cur, branch_id)
        data["salaries"] = round(sal)
        data["remaining"] = round(inc.get(cur, 0) + reg.get(cur, 0) - sal)
    return web.json_response(data)


STUDENT_FIELDS = ("last", "first", "grade", "phone")


def student_out(s, gname=None, paid=None, debt_months=0, last_month_paid=0):
    if paid is None:
        paid = bool(s["is_registry"]) or bool(s.get("frozen")) or bool(s.get("paid"))
    return {"id": s["id"], "last": s["last_name"], "first": s["first_name"], "grade": s["grade"],
            "phone": s["phone"], "is_registry": bool(s["is_registry"]), "group": s["group_id"],
            "group_name": gname or s.get("gname"), "hidden": bool(s["hidden"]), "frozen": bool(s["frozen"]),
            "joined_at": s["joined_at"], "paid": paid, "debt_months": debt_months,
            "last_month_paid": last_month_paid if not paid else 0,
            "parent_linked": bool(s.get("parent_count", 0)),
            "created_by_name": s.get("created_by_name") or "", "created_by_role": s.get("created_by_role") or ""}


PARENT_COUNT_SQL = D.PARENT_COUNT_SQL

ROLE_LABELS = {"teacher": "o'qituvchi", "admin": "admin", "director": "direktor"}


async def _notify_student_action(db, bot, branch_id, text):
    """O'qituvchi o'quvchi ustida harakat qilganda (qo'shish/o'zgartirish) shu filial adminiga va
    direktorga xabar yuboradi, u o'qituvchi ekanligini bilsin."""
    if not bot:
        return
    for tg_id in await D.branch_staff_tg_ids(db, branch_id):
        try:
            await bot.send_message(tg_id, text, parse_mode="HTML")
        except Exception:
            log.warning("O'quvchi harakati haqida xabar yuborilmadi: %s", tg_id, exc_info=True)


def clean_text(v, maxlen=60):
    return str(v or "").strip()[:maxlen]


async def api_groups(request):
    """Mini App uchun guruhlar ro'yxati: admin/direktorga hammasi + o'qituvchi tanlash, o'qituvchiga o'ziniki."""
    uid, role, _ = await auth(request)
    db = request.app["db"]
    if role == "teacher":
        groups = await db.fetchall("SELECT g.id, g.name, g.lesson_days, g.lesson_time, g.branch_id, "
                                   "b.name AS branch_name FROM groups g LEFT JOIN branches b ON b.id=g.branch_id "
                                   "WHERE g.teacher_id=? AND g.archived=0 ORDER BY g.name",
                                   (await D.effective_teacher_id(db, uid),))
    else:
        scope = await D.admin_branch_scope(db, uid, role)
        view_filter = scope
        if view_filter is None and request.query.get("branch"):
            try:
                view_filter = int(request.query["branch"])
            except Exception:
                return bad("Filial noto'g'ri")
        sql = ("SELECT g.id, g.name, g.teacher_id AS teacherId, u.full_name AS teacher, "
              "g.lesson_days, g.lesson_time, g.branch_id, b.name AS branch_name FROM groups g "
              "LEFT JOIN users u ON u.tg_id=g.teacher_id "
              "LEFT JOIN branches b ON b.id=g.branch_id WHERE g.archived=0")
        args = ()
        if view_filter is not None:
            sql += " AND g.branch_id=?"
            args = (view_filter,)
        sql += " ORDER BY g.name"
        groups = await db.fetchall(sql, args)
    counts = {r["group_id"]: r["n"] for r in await db.fetchall(
        "SELECT group_id, COUNT(*) n FROM students WHERE hidden=0 GROUP BY group_id")}
    paid_ids = {r["student_id"] for r in await db.fetchall(
        "SELECT DISTINCT student_id FROM payments WHERE month=?", (D.current_month(),))}
    debt = await debtor_counts_by_group(db, paid_ids)
    last_att = {r["group_id"]: r["d"] for r in await db.fetchall(
        "SELECT group_id, MAX(day) AS d FROM attendance GROUP BY group_id")}
    out = {"groups": [{**dict(g), "students": counts.get(g["id"], 0), "debtors": debt.get(g["id"], 0),
                       "last_attendance": last_att.get(g["id"])} for g in groups]}
    if role in ("admin", "director"):
        out["teachers"] = [dict(t) for t in await db.fetchall(
            "SELECT u.tg_id AS id, u.full_name AS name FROM users u JOIN teachers t ON t.tg_id=u.tg_id "
            "ORDER BY u.full_name")]
        if scope is not None:
            out["branches"] = [dict(b) for b in await db.fetchall(
                "SELECT id, name FROM branches WHERE id=?", (scope,))]
        else:
            out["branches"] = [dict(b) for b in await db.fetchall("SELECT id, name FROM branches ORDER BY name")]
    return web.json_response(out)


# ---------------- Filiallar (faqat direktor) ----------------
async def api_branches_get(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    scope = await D.admin_branch_scope(db, uid, role)
    sql = ("SELECT b.id, b.name, b.debt_floor_month, b.lat, b.lng, "
          "(SELECT COUNT(*) FROM groups g WHERE g.branch_id=b.id AND g.archived=0) AS groups "
          "FROM branches b")
    args = ()
    if scope is not None:
        sql += " WHERE b.id=?"
        args = (scope,)
    sql += " ORDER BY b.name"
    rows = await db.fetchall(sql, args)
    return web.json_response({"branches": [dict(r) for r in rows]})


def _clean_floor_month(raw):
    """'' -> '' (umumiy sozlamaga tushadi), 'YYYY-MM' -> o'zi, aks holda ValueError."""
    v = (raw or "").strip()
    if not v:
        return ""
    date.fromisoformat(v + "-01")
    return v


def _clean_latlng(body):
    """body'dan 'lat'/'lng' o'qiydi. Ikkisi ham bo'sh/yo'q bo'lsa (None, None) - joylashuv
    belgilanmagan. Noto'g'ri qiymat bo'lsa ValueError."""
    lat, lng = body.get("lat"), body.get("lng")
    if lat in (None, "") and lng in (None, ""):
        return None, None
    lat, lng = float(lat), float(lng)
    assert -90 <= lat <= 90 and -180 <= lng <= 180
    return lat, lng


async def api_map_link(request):
    """Xarita havolasi yoki koordinata matnidan filial joylashuvini aniqlaydi (faqat direktor)."""
    _, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    try:
        text = str((await request.json())["text"])[:2000]
    except Exception:
        return bad("So'rov noto'g'ri")
    try:
        lat, lng = await maplink.resolve(text)
    except ValueError as e:
        return bad(str(e))
    return web.json_response({"lat": lat, "lng": lng})


async def api_branch_post(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        body = await request.json()
        name = clean_text(body.get("name"), 60)
        floor_month = _clean_floor_month(body.get("debt_floor_month"))
        lat, lng = _clean_latlng(body)
    except Exception:
        return bad("So'rov noto'g'ri")
    if not name:
        return bad("Filial nomini kiriting")
    if await db.fetchone("SELECT 1 FROM branches WHERE name=?", (name,)):
        return bad("Bunday nomli filial bor")
    await db.execute("INSERT INTO branches(name, debt_floor_month, lat, lng) VALUES(?,?,?,?)",
                     (name, floor_month, lat, lng))
    b = await db.fetchone("SELECT id FROM branches WHERE name=?", (name,))
    return web.json_response({"ok": True, "id": b["id"]})


async def api_branch_patch(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        bid = int(request.match_info["bid"])
        body = await request.json()
        name = clean_text(body.get("name"), 60)
        floor_month = _clean_floor_month(body.get("debt_floor_month"))
        lat, lng = _clean_latlng(body)
    except Exception:
        return bad("So'rov noto'g'ri")
    if not name:
        return bad("Filial nomini kiriting")
    if not await db.fetchone("SELECT 1 FROM branches WHERE id=?", (bid,)):
        return bad("Topilmadi", 404)
    if await db.fetchone("SELECT 1 FROM branches WHERE name=? AND id<>?", (name, bid)):
        return bad("Bunday nomli filial bor")
    await db.execute("UPDATE branches SET name=?, debt_floor_month=?, lat=?, lng=? WHERE id=?",
                     (name, floor_month, lat, lng, bid))
    return web.json_response({"ok": True})


async def api_branch_assign_unassigned(request):
    """Hozirgi filialsiz (branch_id bo'sh) barcha guruhlarni shu filialga biriktiradi -
    masalan, filiallar qo'shishdan oldingi eski/asosiy guruhlarni bitta marta ko'chirish uchun."""
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        bid = int(request.match_info["bid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    if not await db.fetchone("SELECT 1 FROM branches WHERE id=?", (bid,)):
        return bad("Topilmadi", 404)
    n = (await db.fetchone("SELECT COUNT(*) n FROM groups WHERE branch_id IS NULL"))["n"]
    await db.execute("UPDATE groups SET branch_id=? WHERE branch_id IS NULL", (bid,))
    return web.json_response({"ok": True, "moved": n})


async def api_branch_delete(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        bid = int(request.match_info["bid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    if not await db.fetchone("SELECT 1 FROM branches WHERE id=?", (bid,)):
        return bad("Topilmadi", 404)
    await db.execute("UPDATE groups SET branch_id=NULL WHERE branch_id=?", (bid,))
    await db.execute("DELETE FROM branches WHERE id=?", (bid,))
    return web.json_response({"ok": True})


async def api_groups_post(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        body = await request.json()
        name = clean_text(body.get("name"), 40)
        teacher = body.get("teacher")
        teacher = int(teacher) if teacher else None
        branch = body.get("branch")
        branch = int(branch) if branch else None
    except Exception:
        return bad("So'rov noto'g'ri")
    if not name:
        return bad("Guruh nomini kiriting")
    scope = await D.admin_branch_scope(db, uid, role)
    if scope is not None:
        if branch and branch != scope:
            return bad("Faqat o'z filialingizga guruh yaratishingiz mumkin", 403)
        branch = scope
    if teacher and not await db.fetchone("SELECT 1 FROM teachers WHERE tg_id=?", (teacher,)):
        return bad("O'qituvchi topilmadi")
    if branch and not await db.fetchone("SELECT 1 FROM branches WHERE id=?", (branch,)):
        return bad("Filial topilmadi")
    if await db.fetchone("SELECT 1 FROM groups WHERE name=?", (name,)):
        return bad("Bunday nomli guruh bor")
    await db.execute("INSERT INTO groups(name, teacher_id, branch_id) VALUES(?,?,?)", (name, teacher, branch))
    g = await db.fetchone("SELECT id FROM groups WHERE name=?", (name,))
    return web.json_response({"ok": True, "id": g["id"]})


async def api_students_get(request):
    """Guruh tanlansa shu guruh, aks holda (q bilan) ruxsatli guruhlar bo'yicha qidiruv."""
    uid, role, _ = await auth(request)
    db = request.app["db"]
    gid = request.query.get("group")
    q = clean_text(request.query.get("q", ""), 60).casefold()
    if gid:
        gid = int(gid)
        if not await can_access(db, uid, role, gid):
            return bad("Bu sizning guruhingiz emas", 403)
        month = clean_text(request.query.get("month"), 7) or D.current_month()
        studs = await D.group_students(db, gid, month)
        g = await db.fetchone("SELECT name FROM groups WHERE id=?", (gid,))
        debt_months = await D.group_debt_months(db, gid, month)
        last_month_paid = await D.group_last_month_paid(db, gid, month)
        leads = await D.group_trial_leads(db, gid)
        return web.json_response({"month": month, "students": [
            student_out(s, g["name"], bool(s["paid"]), debt_months.get(s["id"], 0),
                        last_month_paid.get(s["id"], 0))
            for s in studs],
            "leads": [{"id": r["id"], "last": r["last_name"], "first": r["first_name"],
                      "grade": r["grade"], "phone": r["phone"]} for r in leads]})
    if not q or len(q) < 2:
        return bad("Qidiruv uchun kamida 2 ta belgi kerak")
    sql = (f"SELECT s.*, g.name AS gname, {PARENT_COUNT_SQL} FROM students s "
          "JOIN groups g ON g.id=s.group_id WHERE s.hidden=0")
    args = []
    if role == "teacher":
        sql += " AND g.teacher_id=?"
        args.append(await D.effective_teacher_id(db, uid))
    else:
        scope = await D.admin_branch_scope(db, uid, role)
        if scope is not None:
            sql += " AND g.branch_id=?"
            args.append(scope)
    paid_ids = {r["student_id"] for r in await db.fetchall(
        "SELECT DISTINCT student_id FROM payments WHERE month=?", (D.current_month(),))}
    last_month_paid = {r["student_id"]: r["t"] for r in await db.fetchall(
        "SELECT student_id, SUM(amount) AS t FROM payments WHERE month=? GROUP BY student_id",
        (D.prev_month(D.current_month()),))}
    found = []
    for s in await db.fetchall(sql, tuple(args)):
        names = f"{s['first_name']} {s['last_name']} {s['last_name']} {s['first_name']}".casefold()
        digits = "".join(ch for ch in q if ch.isdigit())
        if q in names or (len(digits) >= 3 and digits in "".join(ch for ch in s["phone"] if ch.isdigit())):
            paid = s["id"] in paid_ids or bool(s["is_registry"]) or bool(s["frozen"])
            found.append(student_out(s, paid=paid, last_month_paid=last_month_paid.get(s["id"], 0)))
    return web.json_response({"students": found[:40]})


async def api_students_post(request):
    uid, role, full_name = await auth(request)
    db = request.app["db"]
    try:
        body = await request.json()
        gid = int(body["group"])
    except Exception:
        return bad("Guruh tanlanmagan")
    if not await can_access(db, uid, role, gid):
        return bad("Bu sizning guruhingiz emas", 403)
    last, first = clean_text(body.get("last")), clean_text(body.get("first"))
    grade = clean_text(body.get("grade"), 20) or "-"
    if len(last) < 2 or len(first) < 2:
        return bad("Ism va familiyani to'liq kiriting")
    phone_raw = (body.get("phone") or "").strip()
    if not phone_raw:
        return bad("Telefon raqamini kiriting")
    phone = normalize_phone(phone_raw)
    if not phone:
        return bad("Telefon raqami noto'g'ri")
    try:
        joined_at = date.fromisoformat(clean_text(body.get("joined_at"), 10)).isoformat()
    except Exception:
        return bad("O'quvchi qo'shilgan sanani kiriting")
    is_reg = 1 if body.get("is_registry") else 0
    g = await db.fetchone("SELECT branch_id, name FROM groups WHERE id=?", (gid,))
    hidden = 1 if (is_reg and await D.registry_hidden_for_branch(db, g["branch_id"] if g else None)) else 0
    await db.execute("INSERT INTO students(first_name,last_name,grade,phone,is_registry,hidden,joined_at,"
                     "created_by_name,created_by_role,group_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (first, last, grade, phone, is_reg, hidden, joined_at, full_name, role, gid))
    row = await db.fetchone("SELECT * FROM students WHERE id=(SELECT MAX(id) FROM students WHERE group_id=?)",
                            (gid,))
    if role == "teacher":
        text = (f"👤 <b>Yangi o'quvchi</b>\n{html.escape(last)} {html.escape(first)} — "
               f"\"{html.escape(g['name'] if g else '-')}\" guruhiga qo'shildi.\n"
               f"Qo'shdi: {html.escape(full_name)} (o'qituvchi)")
        await _notify_student_action(db, request.app.get("bot"), g["branch_id"] if g else None, text)
    return web.json_response({"ok": True, "student": student_out(row)})


async def api_student_groups(request):
    """O'quvchining boshqa guruhlari (yoki boshqa guruhdagi, hali bog'lanmagan adashi)."""
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        sid = int(request.match_info["sid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    if not await _student_access(db, uid, role, sid):
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    out = []
    for m in await O.members(db, sid):
        if m["id"] == sid:
            continue
        ok = await can_access(db, uid, role, m["group_id"])
        item = {"id": m["id"], "group_name": m["gname"], "teacher": m["tname"] or "", "student": None}
        if ok:  # to'lov holati faqat shu guruhga ruxsati borlarga
            row = next((r for r in await D.group_students(db, m["group_id"]) if r["id"] == m["id"]), None)
            if row:
                debt = await D.student_debt_months(db, m["id"]) if not row["paid"] else 0
                item["student"] = student_out(row, m["gname"], bool(row["paid"]), debt)
        out.append(item)
    return web.json_response({"others": out})


async def api_student_enroll(request):
    """Bor o'quvchini yana bitta guruhga qo'shadi (har guruhning to'lovi va davomati alohida)."""
    uid, role, full_name = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        sid, gid = int(request.match_info["sid"]), int((await request.json())["group"])
    except Exception:
        return bad("Guruh tanlanmagan")
    if not await _student_access(db, uid, role, sid) or not await can_access(db, uid, role, gid):
        return bad("Topilmadi yoki ruxsat yo'q", 403)
    try:
        new = await O.enroll(db, sid, gid, full_name, role)
    except O.OdamError as e:
        return bad(str(e))
    return web.json_response({"ok": True, "id": new})


async def api_student_unlink(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        sid = int(request.match_info["sid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    if not await _student_access(db, uid, role, sid):
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    await O.unlink(db, sid)
    return web.json_response({"ok": True})


async def _scope_students(db, uid, role):
    scope = await D.admin_branch_scope(db, uid, role)
    return await db.fetchall(
        "SELECT s.*, g.name AS gname, u.full_name AS tname FROM students s JOIN groups g ON g.id=s.group_id "
        "LEFT JOIN users u ON u.tg_id=g.teacher_id WHERE s.hidden=0 AND g.archived=0" +
        (" AND g.branch_id=?" if scope is not None else "") + " ORDER BY s.last_name, s.first_name, g.name",
        (scope,) if scope is not None else ())


async def api_persons_get(request):
    """Turli guruhlarda alohida yozilgan, bitta odam bo'lishi mumkin bo'lgan o'quvchilar."""
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    found = O.suggest(await _scope_students(request.app["db"], uid, role))
    return web.json_response({"clusters": [{"clash": c["clash"], "rows": [
        {"id": s["id"], "name": f"{s['last_name']} {s['first_name']}", "grade": s["grade"], "phone": s["phone"],
         "group": s["gname"], "teacher": s["tname"] or "", "on": s["id"] in c["on"]} for s in c["rows"]]} for c in found]})


async def api_persons_link(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        links = [[int(i) for i in ids] for ids in (await request.json())["links"]]
    except Exception:
        return bad("So'rov noto'g'ri")
    if not links or any(len(set(ids)) < 2 for ids in links):
        return bad("Kamida ikkita o'quvchi tanlang")
    allowed = {s["id"] for s in await _scope_students(db, uid, role)}
    if not {i for ids in links for i in ids} <= allowed:
        return bad("O'quvchi topilmadi yoki ruxsat yo'q", 403)
    try:
        await O.link(db, links)
    except O.OdamError as e:
        return bad(str(e))
    return web.json_response({"ok": True, "linked": len(links)})


async def _student_access(db, uid, role, sid):
    s = await db.fetchone("SELECT * FROM students WHERE id=?", (sid,))
    if not s or not await can_access(db, uid, role, s["group_id"]):
        return None
    return s


async def api_student_patch(request):
    uid, role, full_name = await auth(request)
    db = request.app["db"]
    try:
        sid = int(request.match_info["sid"])
        body = await request.json()
    except Exception:
        return bad("So'rov noto'g'ri")
    s = await _student_access(db, uid, role, sid)
    if not s:
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    sets, args, changed = [], [], []
    new_gname = None
    if "last" in body:
        v = clean_text(body["last"])
        if len(v) < 2:
            return bad("Familiya qisqa")
        sets.append("last_name=?"); args.append(v); changed.append("familiya")
    if "first" in body:
        v = clean_text(body["first"])
        if len(v) < 2:
            return bad("Ism qisqa")
        sets.append("first_name=?"); args.append(v); changed.append("ism")
    if "grade" in body:
        sets.append("grade=?"); args.append(clean_text(body["grade"], 20) or "-"); changed.append("sinf")
    if "phone" in body:
        phone = normalize_phone(body["phone"] or "")
        if phone is None:
            return bad("Telefon raqami noto'g'ri")
        sets.append("phone=?"); args.append(phone); changed.append("telefon")
    if "group" in body:
        new_gid = int(body["group"])
        if not await can_access(db, uid, role, new_gid):
            return bad("Yangi guruhga ruxsat yo'q", 403)
        new_g = await db.fetchone("SELECT name FROM groups WHERE id=? AND archived=0", (new_gid,))
        if not new_g:
            return bad("Bu guruh arxivlangan, o'quvchi ko'chirib bo'lmaydi")
        if await O.in_group(db, sid, new_gid):
            return bad("O'quvchi bu guruhda allaqachon bor")
        new_gname = new_g["name"]
        sets.append("group_id=?"); args.append(new_gid)
        changed.append(f"guruh (→ {new_gname})")
        await db.execute("UPDATE payments SET group_id=? WHERE student_id=? AND month=?",
                         (new_gid, sid, D.current_month()))
    if "is_registry" in body and role in ("admin", "director"):
        sets.append("is_registry=?"); args.append(1 if body["is_registry"] else 0); changed.append("reyestr holati")
    if "frozen" in body:
        sets.append("frozen=?"); args.append(1 if body["frozen"] else 0); changed.append("muzlatish holati")
    if not sets:
        return bad("O'zgartiriladigan narsa yo'q")
    args.append(sid)
    await db.execute(f"UPDATE students SET {', '.join(sets)} WHERE id=?", tuple(args))
    row = await db.fetchone("SELECT * FROM students WHERE id=?", (sid,))
    if s["person_id"]:  # ism, sinf, telefon - odamniki: o'zgargani boshqa guruhlariga ham yoziladi
        diff = [c for c in ("first_name", "last_name", "grade", "phone") if row[c] != s[c]]
        if diff:
            await db.execute(f"UPDATE students SET {', '.join(c + '=?' for c in diff)} WHERE person_id=? AND archived=0",
                             (*(row[c] for c in diff), s["person_id"]))
    row = await db.fetchone(f"SELECT s.*, {PARENT_COUNT_SQL} FROM students s WHERE s.id=?", (sid,))
    if role == "teacher" and changed:
        g = await db.fetchone("SELECT branch_id FROM groups WHERE id=?", (row["group_id"],))
        text = (f"✏️ <b>O'quvchi ma'lumoti o'zgartirildi</b>\n"
               f"{html.escape(row['last_name'])} {html.escape(row['first_name'])}\n"
               f"O'zgardi: {html.escape(', '.join(changed))}\n"
               f"O'zgartirdi: {html.escape(full_name)} (o'qituvchi)")
        await _notify_student_action(db, request.app.get("bot"), g["branch_id"] if g else None, text)
    return web.json_response({"ok": True, "student": student_out(row)})


async def api_student_delete(request):
    uid, role, full_name = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        sid = int(request.match_info["sid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    s = await _student_access(db, uid, role, sid)
    if not s:
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    mode = request.query.get("payments")
    paid = await D.student_month_paid(db, sid)
    if paid and mode not in ("keep", "drop"):  # avval xodimdan so'raladi
        return web.json_response({"ok": False, "confirm_paid": paid, "month": D.current_month()})
    await D.archive_or_delete_student(db, sid, full_name, role,
                                      drop_month=D.current_month() if mode == "drop" else None)
    return web.json_response({"ok": True})


async def api_payment_post(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        body = await request.json()
        sid = int(body["student"])
        amount = int(body["amount"])
        assert amount > 0
    except Exception:
        return bad("Summa noto'g'ri")
    s = await _student_access(db, uid, role, sid)
    if not s:
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    mo = clean_text(body.get("month"), 7) or D.current_month()
    try:
        date.fromisoformat(mo + "-01")
        assert len(mo) == 7 and mo <= D.current_month()
    except Exception:
        return bad("Oy noto'g'ri")
    await db.execute("INSERT INTO payments(student_id,group_id,amount,month) VALUES(?,?,?,?)",
                     (sid, s["group_id"], amount, mo))
    return web.json_response({"ok": True})


async def api_payment_receipt(request):
    """To'lov cheki (PDF) ixtiyoriy ravishda, talab bo'yicha yuboriladi (avtomatik emas)."""
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        pid = int(request.match_info["pid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    if not await db.fetchone("SELECT 1 FROM payments WHERE id=?", (pid,)):
        return bad("Topilmadi", 404)
    from .receipts import send_receipt
    await send_receipt(request.app.get("bot"), db, pid, uid)
    return web.json_response({"ok": True})


async def api_payments_get(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        sid = int(request.query["student"])
    except Exception:
        return bad("student kerak")
    s = await _student_access(db, uid, role, sid)
    if not s:
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    rows = await db.fetchall("SELECT * FROM payments WHERE student_id=? ORDER BY id DESC LIMIT 10", (sid,))
    return web.json_response({"payments": [{"id": r["id"], "amount": r["amount"], "month": r["month"],
                                            "method": D.PAY_METHODS.get(r["method"], ""),
                                            "created_at": D.show_time(r["created_at"])} for r in rows]})


async def api_group_payments(request):
    """Guruhning shu oydagi tushumi qaysi to'lovlardan yig'ilgani. Tushumga arxivlangan yoki boshqa
    guruhga o'tgan o'quvchilarning to'lovi ham kiradi, ular o'quvchilar ro'yxatida ko'rinmaydi -
    shuning uchun har biriga izoh (note) qo'shiladi. Faqat direktor uchun."""
    _, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        gid = int(request.match_info["gid"])
        month = request.query.get("month") or D.current_month()
        date.fromisoformat(month + "-01")
    except Exception:
        return bad("So'rov noto'g'ri")
    rows = await db.fetchall(
        "SELECT p.id, p.student_id, p.amount, p.method, p.created_at, s.first_name, s.last_name, s.archived, "
        "s.hidden, s.group_id AS cur_gid, g.name AS cur_gname FROM payments p "
        "LEFT JOIN students s ON s.id=p.student_id LEFT JOIN groups g ON g.id=s.group_id "
        "WHERE p.group_id=? AND p.month=? ORDER BY p.id", (gid, month))
    counts = {}
    for r in rows:
        counts[r["student_id"]] = counts.get(r["student_id"], 0) + 1
    out = []
    for r in rows:
        notes = []
        if r["last_name"] is None:
            notes.append("o'quvchi bazada yo'q")
        elif r["archived"]:
            notes.append("o'chirilgan o'quvchi (arxivda)")
        elif r["hidden"]:
            notes.append("yashirilgan o'quvchi")
        elif r["cur_gid"] != gid:
            notes.append(f"hozir boshqa guruhda: {r['cur_gname'] or '-'}")
        if counts[r["student_id"]] > 1:
            notes.append(f"shu oyda {counts[r['student_id']]} ta to'lovi bor")
        out.append({"id": r["id"], "amount": r["amount"], "method": D.PAY_METHODS.get(r["method"], ""),
                    "name": f"{r['last_name']} {r['first_name']}" if r["last_name"] is not None else "Noma'lum",
                    "created_at": D.show_time(r["created_at"]), "note": ", ".join(notes)})
    return web.json_response({"month": month, "payments": out})


async def api_payment_delete(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        pid = int(request.match_info["pid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    p = await db.fetchone("SELECT * FROM payments WHERE id=?", (pid,))
    if not p:
        return bad("Topilmadi", 404)
    await db.execute("DELETE FROM payments WHERE id=?", (pid,))
    return web.json_response({"ok": True})


async def api_salary(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    target = uid
    if role in ("admin", "director") and request.query.get("teacher"):
        target = int(request.query["teacher"])
    elif role == "teacher":
        target = uid
    elif role in ("admin", "director"):
        return bad("teacher parametri kerak")
    month = request.query.get("month") or D.current_month()
    res = await D.teacher_salary(db, target, month)
    if not res:
        return bad("O'qituvchi topilmadi", 404)
    pay_type, pay_value, rows, total = res
    reg = await D.registry_rows(db, target, month)
    months = []
    y, m = (int(x) for x in D.current_month().split("-"))
    for _ in range(6):
        months.append(f"{y}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12

    groups_out = []
    for g in await db.fetchall("SELECT * FROM groups WHERE teacher_id=? ORDER BY name", (target,)):
        studs = await D.group_students(db, g["id"], month)
        reg_cnt = sum(1 for s in studs if s["is_registry"])
        frozen_cnt = sum(1 for s in studs if s["frozen"] and not s["is_registry"])
        debtors = sum(1 for s in studs if not s["is_registry"] and not s["paid"])
        pay_rows = await D.group_payment_rows(db, g["id"], month)
        paid = len({s["id"] for s in studs if not s["is_registry"] and not s["frozen"] and s["paid"]} |
                   {r["student_id"] for r in pay_rows})
        income = await D.group_income(db, g["id"], month)
        att = await db.fetchone("SELECT COALESCE(SUM(present),0) p, COUNT(*) n FROM attendance "
                                "WHERE group_id=? AND day LIKE ?", (g["id"], month + "-%"))
        groups_out.append({
            "id": g["id"], "name": g["name"], "income": income, "paid": paid, "students": len(studs),
            "debtors": debtors, "frozen": frozen_cnt,
            "att": round(att["p"] * 100 / att["n"]) if att["n"] else None})

    advance = await D.teacher_advance_total(db, target, month)
    return web.json_response({
        "pay_type": pay_type, "pay_value": pay_value, "month": month, "months": list(reversed(months)),
        "groups": groups_out,
        "registry": [{"group": n, "lessons": l, "total": t} for n, l, t in reg], "total": round(total),
        "advance": round(advance), "net_total": round(total - advance)})


# ---------------- Avanslar (admin/direktor) ----------------
async def api_advances_get(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        tid = int(request.query["teacher"])
    except Exception:
        return bad("teacher kerak")
    month = request.query.get("month") or D.current_month()
    rows = await db.fetchall("SELECT * FROM advances WHERE teacher_id=? AND month=? ORDER BY created_at DESC",
                             (tid, month))
    return web.json_response({"advances": [{"id": r["id"], "amount": r["amount"], "note": r["note"],
                                            "created_at": D.show_time(r["created_at"])} for r in rows]})


async def api_advance_post(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        body = await request.json()
        tid = int(body["teacher"])
        amount = int(body["amount"])
        assert amount > 0
    except Exception:
        return bad("Ma'lumotlar noto'g'ri")
    if not await db.fetchone("SELECT 1 FROM teachers WHERE tg_id=?", (tid,)):
        return bad("O'qituvchi topilmadi", 404)
    month = clean_text(body.get("month"), 7) or D.current_month()
    note = clean_text(body.get("note"), 200)
    await db.execute("INSERT INTO advances(teacher_id,amount,month,note) VALUES(?,?,?,?)",
                     (tid, amount, month, note))
    return web.json_response({"ok": True})


async def api_advance_delete(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        aid = int(request.match_info["aid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    if not await db.fetchone("SELECT 1 FROM advances WHERE id=?", (aid,)):
        return bad("Topilmadi", 404)
    await db.execute("DELETE FROM advances WHERE id=?", (aid,))
    return web.json_response({"ok": True})


async def api_teacher_ranking(request):
    """O'qituvchilarni solishtirish (faqat direktor): har bir o'qituvchi uchun joriy oy bo'yicha
    o'quvchilar soni, tushum, qarzdorlar foizi, davomat foizi. branch berilsa, faqat shu filialdagi
    guruhlar bo'yicha hisoblanadi, boshqa guruhlari bo'lsa ham ular inobatga olinmaydi."""
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    branch_id = None
    if request.query.get("branch"):
        try:
            branch_id = int(request.query["branch"])
        except Exception:
            return bad("Filial noto'g'ri")
    month = D.current_month()
    out = []
    for t in await db.fetchall(
            "SELECT u.tg_id, u.full_name FROM users u JOIN teachers t ON t.tg_id=u.tg_id ORDER BY u.full_name"):
        sql = "SELECT * FROM groups WHERE teacher_id=?"
        args = [t["tg_id"]]
        if branch_id:
            sql += " AND branch_id=?"
            args.append(branch_id)
        tgroups = await db.fetchall(sql, tuple(args))
        if not tgroups:
            continue
        students = debtors = income = att_p = att_n = 0
        for g in tgroups:
            studs = await D.group_students(db, g["id"], month)
            reg_cnt = sum(1 for s in studs if s["is_registry"])
            paid = sum(1 for s in studs if s["paid"]) - reg_cnt
            students += len(studs)
            debtors += len(studs) - paid - reg_cnt
            income += await D.group_income(db, g["id"], month)
            att = await db.fetchone("SELECT COALESCE(SUM(present),0) p, COUNT(*) n FROM attendance "
                                    "WHERE group_id=? AND day LIKE ?", (g["id"], month + "-%"))
            att_p += att["p"]; att_n += att["n"]
        out.append({
            "id": t["tg_id"], "name": t["full_name"], "groups": len(tgroups), "students": students,
            "debtors": debtors, "income": income, "att": round(att_p * 100 / att_n) if att_n else None})
    out.sort(key=lambda x: (x["debtors"] / x["students"] if x["students"] else 0))
    return web.json_response({"teachers": out, "month": month, "branch": branch_id})


# ---------------- Nazorat/sinov natijalari ----------------
def exam_out(e, avg=None, count=None):
    return {"id": e["id"], "group": e["group_id"], "title": e["title"], "max_score": e["max_score"],
            "day": e["day"], "avg": avg, "count": count}


async def api_exams_get(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        gid = int(request.query["group"])
    except Exception:
        return bad("group kerak")
    if not await can_access(db, uid, role, gid):
        return bad("Bu sizning guruhingiz emas", 403)
    exams = await db.fetchall("SELECT * FROM exams WHERE group_id=? ORDER BY day DESC, id DESC", (gid,))
    out = []
    for e in exams:
        agg = await db.fetchone("SELECT AVG(score) a, COUNT(*) n FROM exam_scores WHERE exam_id=?", (e["id"],))
        out.append(exam_out(e, round(agg["a"], 1) if agg["a"] is not None else None, agg["n"]))
    return web.json_response({"exams": out})


async def api_exam_post(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        body = await request.json()
        gid = int(body["group"])
        title = clean_text(body.get("title"), 60)
        max_score = int(body["max_score"])
        day = clean_text(body.get("day"), 10) or D.today_local().isoformat()
        assert max_score > 0
    except Exception:
        return bad("So'rov noto'g'ri")
    if not title:
        return bad("Nazorat nomini kiriting")
    if not await can_access(db, uid, role, gid):
        return bad("Bu sizning guruhingiz emas", 403)
    await db.execute("INSERT INTO exams(group_id, title, max_score, day) VALUES(?,?,?,?)",
                     (gid, title, max_score, day))
    e = await db.fetchone("SELECT id FROM exams WHERE group_id=? ORDER BY id DESC LIMIT 1", (gid,))
    return web.json_response({"ok": True, "id": e["id"]})


async def api_exam_get(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        eid = int(request.match_info["eid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    e = await db.fetchone("SELECT * FROM exams WHERE id=?", (eid,))
    if not e or not await can_access(db, uid, role, e["group_id"]):
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    studs = await D.group_students(db, e["group_id"])
    rows = {r["student_id"]: r for r in await db.fetchall(
        "SELECT student_id, score, grade FROM exam_scores WHERE exam_id=?", (eid,))}
    return web.json_response({
        "exam": exam_out(e),
        "students": [{"id": s["id"], "name": f"{s['last_name']} {s['first_name']}",
                      "score": rows[s["id"]]["score"] if s["id"] in rows else None,
                      "grade": rows[s["id"]]["grade"] if s["id"] in rows else ""} for s in studs],
        "grades": D.CERT_GRADES})


async def api_exam_scores_post(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        eid = int(request.match_info["eid"])
        body = await request.json()
        scores = body["scores"]
        grades = body.get("grades") or {}
    except Exception:
        return bad("So'rov noto'g'ri")
    e = await db.fetchone("SELECT * FROM exams WHERE id=?", (eid,))
    if not e or not await can_access(db, uid, role, e["group_id"]):
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    stmts = []
    for sid, sc in scores.items():
        try:
            sid = int(sid)
            if sc is None or sc == "":
                continue
            sc = float(sc)
            assert 0 <= sc <= e["max_score"]
        except Exception:
            return bad("Baho noto'g'ri")
        gr = clean_text(grades.get(str(sid)) or "", 4)
        if gr and gr not in D.CERT_GRADES:
            return bad("Daraja noto'g'ri")
        stmts.append(("INSERT INTO exam_scores(exam_id, student_id, score, grade) VALUES(?,?,?,?) "
                      "ON CONFLICT(exam_id, student_id) DO UPDATE SET score=excluded.score, grade=excluded.grade",
                      (eid, sid, sc, gr)))
    if stmts:
        await db.batch(stmts)
    return web.json_response({"ok": True})


async def api_exam_notify_parents(request):
    """Shu nazorat natijasini ulangan ota-onalarga yuboradi.
    Ota-onasi ulanmagan o'quvchilar ro'yxati qaytariladi (o'qituvchiga ko'rsatish uchun)."""
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        eid = int(request.match_info["eid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    e = await db.fetchone("SELECT * FROM exams WHERE id=?", (eid,))
    if not e or not await can_access(db, uid, role, e["group_id"]):
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    rows = await db.fetchall(
        "SELECT es.student_id, es.score, es.grade, s.first_name, s.last_name FROM exam_scores es "
        "JOIN students s ON s.id=es.student_id WHERE es.exam_id=? ORDER BY s.last_name, s.first_name", (eid,))
    bot = request.app.get("bot")
    sent, not_linked = 0, []
    for r in rows:
        name = f"{r['last_name']} {r['first_name']}"
        parents = await D.parents_of(db, r["student_id"])
        if not parents:
            not_linked.append(name)
            continue
        if not bot:
            continue
        grade_part = f" ({html.escape(r['grade'])})" if r["grade"] else ""
        text = (f"📝 <b>{html.escape(name)}</b> natijasi\n"
               f"{html.escape(e['title'])}: <b>{r['score']:g}/{e['max_score']}</b>{grade_part}\n{e['day']}")
        for p in parents:
            try:
                await bot.send_message(p["parent_tg_id"], text, parse_mode="HTML")
                sent += 1
            except Exception:
                log.warning("Ota-onaga natija yuborilmadi: %s", p["parent_tg_id"], exc_info=True)
    return web.json_response({"ok": True, "sent": sent, "not_linked": not_linked})


# ---------------- Lidlar (potentsial o'quvchilar) ----------------
async def _resolve_lead_group(db, uid, role, body):
    """body'dan 'group' maydonini o'qiydi va tekshiradi (lid shu guruhga sinov uchun biriktiriladi,
    guruh nomi fan vazifasini bajaradi). Bo'sh bo'lsa (None, None) - lid hali hech qaysi guruhga
    biriktirilmagan. Xato bo'lsa (None, bad-javob)."""
    if not body.get("group"):
        return None, None
    try:
        gid = int(body["group"])
    except Exception:
        return None, bad("Guruh noto'g'ri")
    g = await db.fetchone("SELECT id FROM groups WHERE id=? AND archived=0", (gid,))
    if not g:
        return None, bad("Guruh topilmadi", 404)
    if not await can_access(db, uid, role, gid):
        return None, bad("Bu sizning guruhingiz emas", 403)
    return gid, None


def lead_out(r, gname=None):
    return {"id": r["id"], "first": r["first_name"], "last": r["last_name"], "phone": r["phone"],
            "grade": r["grade"], "source": r["source"], "branch_id": r["branch_id"], "note": r["note"],
            "status": r["status"], "status_label": D.LEAD_STATUS_LABELS[r["status"]],
            "group_id": r["group_id"], "group_name": gname,
            "lost_reason": r["lost_reason"], "trial_at": r["trial_at"], "created_at": D.show_time(r["created_at"]),
            "decided_at": D.show_time(r["decided_at"]) if r["decided_at"] else None}


async def api_leads_get(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    scope = await D.admin_branch_scope(db, uid, role)
    bcond = " AND (branch_id=? OR branch_id IS NULL)" if scope is not None else ""
    bargs = (scope,) if scope is not None else ()
    status = request.query.get("status")
    if status == "open":
        rows = await db.fetchall(
            f"SELECT * FROM leads WHERE status IN ('new','contacted','trial'){bcond} ORDER BY created_at",
            bargs)
    elif status:
        rows = await db.fetchall(f"SELECT * FROM leads WHERE status=?{bcond} ORDER BY created_at DESC",
                                 (status,) + bargs)
    else:
        rows = await db.fetchall(f"SELECT * FROM leads WHERE 1=1{bcond} ORDER BY created_at DESC", bargs)
    if scope is not None:
        branches = await db.fetchall("SELECT id, name FROM branches WHERE id=?", (scope,))
    else:
        branches = await db.fetchall("SELECT id, name FROM branches ORDER BY name")
    gnames = {g["id"]: g["name"] for g in await db.fetchall("SELECT id, name FROM groups")}
    return web.json_response({"leads": [lead_out(r, gnames.get(r["group_id"])) for r in rows],
                              "branches": [dict(b) for b in branches]})


async def api_leads_stats(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    scope = await D.admin_branch_scope(db, uid, role)
    sources, reasons = await D.lead_stats(db, scope)
    return web.json_response({
        "sources": [{"source": s["source"], "total": s["total"], "won": s["won"],
                    "pct": round(s["won"] * 100 / s["total"]) if s["total"] else 0} for s in sources],
        "reasons": [{"reason": r["reason"], "n": r["n"]} for r in reasons]})


async def api_leads_post(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        body = await request.json()
    except Exception:
        return bad("So'rov noto'g'ri")
    first = clean_text(body.get("first"))
    if len(first) < 2:
        return bad("Ismni to'liq kiriting")
    last = clean_text(body.get("last"))
    grade = clean_text(body.get("grade"), 20)
    phone_raw = body.get("phone") or ""
    phone = normalize_phone(phone_raw) if phone_raw.strip() else ""
    if phone is None:
        return bad("Telefon raqami noto'g'ri")
    source = clean_text(body.get("source"), 60)
    note = clean_text(body.get("note"), 500)
    branch_id = int(body["branch"]) if body.get("branch") else None
    scope = await D.admin_branch_scope(db, uid, role)
    if scope is not None:
        if branch_id and branch_id != scope:
            return bad("Faqat o'z filialingiz uchun lid qo'shishingiz mumkin", 403)
        branch_id = scope
    if branch_id and not await db.fetchone("SELECT 1 FROM branches WHERE id=?", (branch_id,)):
        return bad("Filial topilmadi")
    group_id, err = await _resolve_lead_group(db, uid, role, body)
    if err:
        return err
    await db.execute(
        "INSERT INTO leads(first_name,last_name,phone,grade,source,branch_id,group_id,note) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (first, last, phone, grade, source, branch_id, group_id, note))
    row = await db.fetchone("SELECT * FROM leads WHERE id=(SELECT MAX(id) FROM leads)")
    gname = (await db.fetchone("SELECT name FROM groups WHERE id=?", (group_id,)))["name"] if group_id else None
    return web.json_response({"ok": True, "lead": lead_out(row, gname)})


async def api_lead_patch(request):
    """Holatni 'new'->'contacted'->'trial' siljitish uchun: {status: 'contacted'|'trial'}.
    Shuningdek maydonlarni tahrirlash uchun: first/last/grade/phone/source/note/branch/trial_at
    (berilganlari yangilanadi, qolganlari o'zgarmaydi)."""
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        lid = int(request.match_info["lid"])
        body = await request.json()
    except Exception:
        return bad("So'rov noto'g'ri")
    r = await db.fetchone("SELECT * FROM leads WHERE id=?", (lid,))
    if not r:
        return bad("Topilmadi", 404)
    scope = await D.admin_branch_scope(db, uid, role)
    if scope is not None and r["branch_id"] not in (None, scope):
        return bad("Bu lid sizning filialingizga tegishli emas", 403)
    status = body.get("status")
    if status:
        if r["status"] not in D.LEAD_NEXT_STATUS or status != D.LEAD_NEXT_STATUS[r["status"]]:
            return bad("Bu holatga o'tib bo'lmaydi")
        await db.execute("UPDATE leads SET status=? WHERE id=?", (status, lid))
    fields = {}
    if "first" in body:
        first = clean_text(body.get("first"))
        if len(first) < 2:
            return bad("Ismni to'liq kiriting")
        fields["first_name"] = first
    if "last" in body:
        fields["last_name"] = clean_text(body.get("last"))
    if "grade" in body:
        fields["grade"] = clean_text(body.get("grade"), 20)
    if "phone" in body:
        phone_raw = body.get("phone") or ""
        phone = normalize_phone(phone_raw) if phone_raw.strip() else ""
        if phone is None:
            return bad("Telefon raqami noto'g'ri")
        fields["phone"] = phone
    if "source" in body:
        fields["source"] = clean_text(body.get("source"), 60)
    if "note" in body:
        fields["note"] = clean_text(body.get("note"), 500)
    if "branch" in body:
        branch_id = int(body["branch"]) if body.get("branch") else None
        if scope is not None and branch_id and branch_id != scope:
            return bad("Faqat o'z filialingizga o'tkazishingiz mumkin", 403)
        if branch_id and not await db.fetchone("SELECT 1 FROM branches WHERE id=?", (branch_id,)):
            return bad("Filial topilmadi")
        fields["branch_id"] = branch_id
    if "trial_at" in body:
        val = D.parse_lead_date(body.get("trial_at"))
        if val is None:
            return bad("Sana formati noto'g'ri (YYYY-MM-DD)")
        fields["trial_at"] = val
    if "group" in body:
        group_id, err = await _resolve_lead_group(db, uid, role, body)
        if err:
            return err
        fields["group_id"] = group_id
    if fields:
        set_sql = ", ".join(f"{k}=?" for k in fields)
        await db.execute(f"UPDATE leads SET {set_sql} WHERE id=?", tuple(fields.values()) + (lid,))
    row = await db.fetchone("SELECT * FROM leads WHERE id=?", (lid,))
    gname = (await db.fetchone("SELECT name FROM groups WHERE id=?", (row["group_id"],)))["name"] if row["group_id"] else None
    return web.json_response({"ok": True, "lead": lead_out(row, gname)})


async def api_lead_convert(request):
    uid, role, full_name = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        lid = int(request.match_info["lid"])
        body = await request.json()
        gid = int(body["group"])
    except Exception:
        return bad("Guruh tanlanmagan")
    r = await db.fetchone("SELECT * FROM leads WHERE id=?", (lid,))
    if not r or r["status"] not in D.LEAD_OPEN_STATUSES:
        return bad("Bu lid allaqachon yopilgan")
    scope = await D.admin_branch_scope(db, uid, role)
    if scope is not None and r["branch_id"] not in (None, scope):
        return bad("Bu lid sizning filialingizga tegishli emas", 403)
    g = await db.fetchone("SELECT id FROM groups WHERE id=? AND archived=0", (gid,))
    if not g:
        return bad("Guruh topilmadi", 404)
    if not await can_access(db, uid, role, gid):
        return bad("Bu sizning guruhingiz emas", 403)
    await db.execute(
        "INSERT INTO students(first_name,last_name,grade,phone,group_id,joined_at,created_by_name,created_by_role) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (r["first_name"], r["last_name"] or "-", r["grade"] or "-", r["phone"], gid,
         D.today_local().isoformat(), full_name, role))
    student = await db.fetchone(
        "SELECT * FROM students WHERE id=(SELECT MAX(id) FROM students WHERE group_id=?)", (gid,))
    await db.execute("UPDATE leads SET status='won', decided_at=CURRENT_TIMESTAMP WHERE id=?", (lid,))
    return web.json_response({"ok": True, "student": student_out(student)})


async def api_lead_decline(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        lid = int(request.match_info["lid"])
        body = await request.json()
    except Exception:
        body = {}
    r = await db.fetchone("SELECT * FROM leads WHERE id=?", (lid,))
    if not r or r["status"] not in D.LEAD_OPEN_STATUSES:
        return bad("Bu lid allaqachon yopilgan")
    scope = await D.admin_branch_scope(db, uid, role)
    if scope is not None and r["branch_id"] not in (None, scope):
        return bad("Bu lid sizning filialingizga tegishli emas", 403)
    reason = clean_text(body.get("reason"), 300)
    await db.execute("UPDATE leads SET status='lost', lost_reason=?, decided_at=CURRENT_TIMESTAMP WHERE id=?",
                     (reason, lid))
    return web.json_response({"ok": True})


async def api_lead_delete(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        lid = int(request.match_info["lid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    lr = await db.fetchone("SELECT branch_id FROM leads WHERE id=?", (lid,))
    if not lr:
        return bad("Topilmadi", 404)
    scope = await D.admin_branch_scope(db, uid, role)
    if scope is not None and lr["branch_id"] not in (None, scope):
        return bad("Bu lid sizning filialingizga tegishli emas", 403)
    await db.execute("DELETE FROM leads WHERE id=?", (lid,))
    return web.json_response({"ok": True})


async def api_debtors_notify(request):
    """Qarzdor o'quvchilarning ota-onalariga to'lov eslatmasi yuboradi (faqat direktor).
    body: {group: <id>} - faqat shu guruh, yoki {branch: <id>} - shu filialdagi hammasi, yoki bo'sh - barchasi."""
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        body = await request.json()
    except Exception:
        body = {}
    mo = D.current_month()
    sql = ("SELECT s.id, s.first_name, s.last_name FROM students s JOIN groups g ON g.id=s.group_id "
          "WHERE s.hidden=0 AND s.is_registry=0 AND s.frozen=0")
    args = []
    if body.get("group"):
        sql += " AND s.group_id=?"
        args.append(int(body["group"]))
    elif body.get("branch"):
        sql += " AND g.branch_id=?"
        args.append(int(body["branch"]))
    sql += " AND NOT EXISTS(SELECT 1 FROM payments p WHERE p.student_id=s.id AND p.month=?)"
    args.append(mo)
    rows = await db.fetchall(sql, tuple(args))
    bot = request.app.get("bot")
    sent, not_linked = 0, []
    for r in rows:
        name = f"{r['last_name']} {r['first_name']}"
        parents = await D.parents_of(db, r["id"])
        if not parents:
            not_linked.append(name)
            continue
        if not bot:
            continue
        text = (f"💰 Hurmatli ota-ona!\n<b>{html.escape(name)}</b> uchun {mo} oyi kurs to'lovini hali amalga "
               f"oshirmagansiz. Iltimos, imkon qadar tezroq to'lovni amalga oshirishingizni so'raymiz.\n\n"
               f"{html.escape(CENTER_NAME)}")
        for p in parents:
            try:
                await bot.send_message(p["parent_tg_id"], text, parse_mode="HTML")
                sent += 1
            except Exception:
                log.warning("Qarzdorlik eslatmasi yuborilmadi: %s", p["parent_tg_id"], exc_info=True)
    return web.json_response({"ok": True, "count": len(rows), "sent": sent, "not_linked": not_linked})


async def api_exam_delete(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        eid = int(request.match_info["eid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    e = await db.fetchone("SELECT * FROM exams WHERE id=?", (eid,))
    if not e or not await can_access(db, uid, role, e["group_id"]):
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    await db.execute("DELETE FROM exam_scores WHERE exam_id=?", (eid,))
    await db.execute("DELETE FROM exams WHERE id=?", (eid,))
    return web.json_response({"ok": True})


async def api_student_attendance_get(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        sid = int(request.match_info["sid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    s = await _student_access(db, uid, role, sid)
    if not s:
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    rows = await db.fetchall("SELECT day, present, status FROM attendance WHERE student_id=? "
                             "ORDER BY day DESC LIMIT 30", (sid,))
    from . import attendance as A
    return web.json_response({"attendance": [
        {"day": r["day"], "status": A.norm_status(r["status"], r["present"])} for r in rows]})


async def api_archived_students_get(request):
    """Faqat direktor: o'chirilgan (arxivlangan) o'quvchilar ro'yxati - ma'lumotlari yo'qolmasin
    deb saqlab qo'yilgan, to'lov/davomat/nazorat tarixini ham ko'rish mumkin."""
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    rows = await D.archived_students(db)
    return web.json_response({"students": [
        {"id": r["id"], "last": r["last_name"], "first": r["first_name"], "grade": r["grade"],
         "phone": r["phone"], "group_name": r["gname"], "branch_name": r["branch_name"],
         "joined_at": r["joined_at"], "archived_at": r["archived_at"],
         "archived_by_name": r["archived_by_name"],
         "archived_by_role": ROLE_LABELS.get(r["archived_by_role"], r["archived_by_role"])}
        for r in rows]})


async def api_student_exams_get(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        sid = int(request.match_info["sid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    s = await _student_access(db, uid, role, sid)
    if not s:
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    rows = await db.fetchall(
        "SELECT e.id, e.title, e.max_score, e.day, es.score, es.grade FROM exam_scores es "
        "JOIN exams e ON e.id=es.exam_id WHERE es.student_id=? ORDER BY e.day DESC, e.id DESC LIMIT 10", (sid,))
    return web.json_response({"exams": [dict(r) for r in rows]})


# ---------------- Sertifikatlar ----------------
def cert_student_out(s, certs):
    return {"id": s["id"], "name": f"{s['last_name']} {s['first_name']}", "grade": s["grade"],
            "has_189": bool(s["has_189"]), "cert_count": len(certs),
            "certificates": [{"subject": c["subject"], "grade": c["grade"]} for c in certs]}


async def api_certificates_get(request):
    """Guruh bo'yicha faol (arxivlanmagan) o'quvchilar + ularning sertifikatlari."""
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        gid = int(request.query["group"])
    except Exception:
        return bad("group kerak")
    if not await can_access(db, uid, role, gid):
        return bad("Bu sizning guruhingiz emas", 403)
    studs = await db.fetchall("SELECT * FROM students WHERE group_id=? AND hidden=0 "
                              "ORDER BY last_name, first_name", (gid,))
    out = []
    for s in studs:
        certs = await db.fetchall("SELECT subject, grade FROM certificates WHERE student_id=? ORDER BY subject",
                                  (s["id"],))
        out.append(cert_student_out(s, certs))
    return web.json_response({"students": out, "subjects": D.CERT_SUBJECTS, "grades": D.CERT_GRADES})


async def api_certificates_graduated(request):
    """Guruhdan chiqarilgan (arxivlangan), lekin sertifikat/189 belgisi tufayli saqlangan o'quvchilar."""
    uid, role, _ = await auth(request)
    db = request.app["db"]
    sql = ("SELECT s.*, g.name AS gname FROM students s LEFT JOIN groups g ON g.id=s.group_id "
          "WHERE s.archived=1")
    args = []
    if role == "teacher":
        sql += " AND s.group_id IN (SELECT id FROM groups WHERE teacher_id=?)"
        args.append(await D.effective_teacher_id(db, uid))
    sql += " ORDER BY s.last_name, s.first_name"
    studs = await db.fetchall(sql, tuple(args))
    out = []
    for s in studs:
        certs = await db.fetchall("SELECT subject, grade FROM certificates WHERE student_id=? ORDER BY subject",
                                  (s["id"],))
        row = cert_student_out(s, certs)
        row["group_name"] = s["gname"] or "(guruh o'chirilgan)"
        out.append(row)
    return web.json_response({"students": out, "subjects": D.CERT_SUBJECTS, "grades": D.CERT_GRADES})


async def api_student_certificates_get(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        sid = int(request.match_info["sid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    s = await _student_access(db, uid, role, sid)
    if not s:
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    certs = await db.fetchall("SELECT subject, grade FROM certificates WHERE student_id=? ORDER BY subject", (sid,))
    return web.json_response({"certificates": [{"subject": c["subject"], "grade": c["grade"]} for c in certs],
                              "has_189": bool(s["has_189"]), "subjects": D.CERT_SUBJECTS, "grades": D.CERT_GRADES})


async def api_student_certificate_post(request):
    """body: {subject, grade} - grade bo'sh/yo'q bo'lsa sertifikat olib tashlanadi."""
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        sid = int(request.match_info["sid"])
        body = await request.json()
        subject = clean_text(body.get("subject"), 40)
        grade = clean_text(body.get("grade"), 4)
    except Exception:
        return bad("So'rov noto'g'ri")
    if subject not in D.CERT_SUBJECTS:
        return bad("Fan noto'g'ri")
    s = await _student_access(db, uid, role, sid)
    if not s:
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    if not grade:
        await db.execute("DELETE FROM certificates WHERE student_id=? AND subject=?", (sid, subject))
    else:
        if grade not in D.CERT_GRADES:
            return bad("Daraja noto'g'ri")
        await db.execute(
            "INSERT INTO certificates(student_id, subject, grade) VALUES(?,?,?) "
            "ON CONFLICT(student_id, subject) DO UPDATE SET grade=excluded.grade", (sid, subject, grade))
    return web.json_response({"ok": True})


async def api_student_cert189_post(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        sid = int(request.match_info["sid"])
        body = await request.json()
        has = bool(body["has_189"])
    except Exception:
        return bad("So'rov noto'g'ri")
    s = await _student_access(db, uid, role, sid)
    if not s:
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    await db.execute("UPDATE students SET has_189=? WHERE id=?", (int(has), sid))
    return web.json_response({"ok": True})


# ---------------- Xodimlar (faqat direktor): o'qituvchilar, adminlar, reyestr sozlamasi ----------------
def teacher_out(t):
    has_ref_photo = bool(t.get("has_ref_photo"))
    return {"id": t["tg_id"], "name": t["full_name"], "pay_type": t["pay_type"], "pay_value": t["pay_value"],
            "registry_rate": t["registry_rate"], "low_pay_percent": t["low_pay_percent"], "groups": t.get("groups", 0),
            "branch_id": t.get("branch_id"), "branch_name": t.get("branch_name"),
            "assistants": t.get("assistants", 0),
            "self_checkin_enabled": has_ref_photo, "has_ref_photo": has_ref_photo,
            "has_ref_photo_left": bool(t.get("has_ref_photo_left")),
            "has_ref_photo_right": bool(t.get("has_ref_photo_right"))}


async def api_teachers(request):
    """O'qituvchilar ro'yxati: to'liq (pay_type/pay_value tahrirlash huquqi bilan) direktorga,
    faqat ko'rish (masalan avans kiritish uchun, 💰 tugmasi orqali) adminga ham."""
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    scope = await D.admin_branch_scope(db, uid, role)
    sql = ("SELECT u.tg_id, u.full_name, u.branch_id, b.name AS branch_name, t.pay_type, t.pay_value, "
          "t.registry_rate, t.low_pay_percent, "
          "(t.ref_photo IS NOT NULL) AS has_ref_photo, "
          "(t.ref_photo_left IS NOT NULL) AS has_ref_photo_left, "
          "(t.ref_photo_right IS NOT NULL) AS has_ref_photo_right, "
          "(SELECT COUNT(*) FROM groups g WHERE g.teacher_id=u.tg_id AND g.archived=0) AS groups, "
          "(SELECT COUNT(*) FROM assistants a WHERE a.teacher_id=u.tg_id) AS assistants "
          "FROM users u JOIN teachers t ON t.tg_id=u.tg_id LEFT JOIN branches b ON b.id=u.branch_id")
    args = ()
    if scope is not None:
        sql += " WHERE u.branch_id=?"
        args = (scope,)
    sql += " ORDER BY u.full_name"
    rows = await db.fetchall(sql, args)
    return web.json_response({"teachers": [teacher_out(r) for r in rows], "editable": role == "director"})


async def api_teacher_post(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        body = await request.json()
        tid = int(body["id"])
        name = clean_text(body.get("name"), 80)
        pay_type = body.get("pay_type")
        pay_value = float(body.get("pay_value"))
        reg_rate = int(body.get("registry_rate") or 0)
        low_pay_percent = int(body.get("low_pay_percent", D.LOW_PAY_PERCENT))
        assert (pay_type in ("percent", "per_student", "fixed") and pay_value >= 0 and reg_rate >= 0
                and 0 <= low_pay_percent <= 100)
    except Exception:
        return bad("Ma'lumotlar noto'g'ri")
    if await db.fetchone("SELECT 1 FROM teachers WHERE tg_id=?", (tid,)):
        return bad("Bu ID uchun allaqachon oylik sozlamasi mavjud")
    existing = await db.fetchone("SELECT role FROM users WHERE tg_id=?", (tid,))
    if existing:
        if existing["role"] not in ("admin", "director"):
            return bad("Bu ID allaqachon ro'yxatda bor")
        # Admin/direktor ham ba'zan o'zi dars beradi - rolini/ismini o'zgartirmasdan,
        # faqat shu guruhlar uchun oylik hisoblanishi uchun teachers'ga yozuv qo'shamiz.
        await db.execute(
            "INSERT INTO teachers(tg_id,pay_type,pay_value,registry_rate,low_pay_percent) VALUES(?,?,?,?,?)",
            (tid, pay_type, pay_value, reg_rate, low_pay_percent))
        return web.json_response({"ok": True})
    if len(name) < 2:
        return bad("Ism familiyani to'liq kiriting")
    branch_id = int(body["branch"]) if body.get("branch") else None
    if branch_id and not await db.fetchone("SELECT 1 FROM branches WHERE id=?", (branch_id,)):
        return bad("Filial topilmadi")
    await db.batch([
        ("INSERT INTO users(tg_id,full_name,role,branch_id) VALUES(?,?,'teacher',?)", (tid, name, branch_id)),
        ("INSERT INTO teachers(tg_id,pay_type,pay_value,registry_rate,low_pay_percent) VALUES(?,?,?,?,?)",
         (tid, pay_type, pay_value, reg_rate, low_pay_percent))])
    return web.json_response({"ok": True})


async def api_teacher_patch(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        tid = int(request.match_info["tid"])
        body = await request.json()
    except Exception:
        return bad("So'rov noto'g'ri")
    t = await db.fetchone("SELECT tg_id, pay_type, pay_value, registry_rate, low_pay_percent "
                         "FROM teachers WHERE tg_id=?", (tid,))
    if not t:
        return bad("Topilmadi", 404)
    if "name" in body:
        name = clean_text(body["name"], 80)
        if len(name) < 2:
            return bad("Ism familiyani to'liq kiriting")
        await db.execute("UPDATE users SET full_name=? WHERE tg_id=?", (name, tid))
    if "pay_type" in body or "pay_value" in body:
        pt = body.get("pay_type", t["pay_type"])
        try:
            pv = float(body.get("pay_value", t["pay_value"]))
            assert pt in ("percent", "per_student", "fixed") and pv >= 0
        except Exception:
            return bad("Oylik qiymati noto'g'ri")
        await db.execute("UPDATE teachers SET pay_type=?, pay_value=? WHERE tg_id=?", (pt, pv, tid))
    if "registry_rate" in body:
        try:
            rr = int(body["registry_rate"])
            assert rr >= 0
        except Exception:
            return bad("Reyestr narxi noto'g'ri")
        await db.execute("UPDATE teachers SET registry_rate=? WHERE tg_id=?", (rr, tid))
    if "low_pay_percent" in body:
        try:
            lp = int(body["low_pay_percent"])
            assert 0 <= lp <= 100
        except Exception:
            return bad("Kam to'lov foizi 0 dan 100 gacha bo'lishi kerak")
        await db.execute("UPDATE teachers SET low_pay_percent=? WHERE tg_id=?", (lp, tid))
    if "branch" in body:
        branch_id = int(body["branch"]) if body.get("branch") else None
        if branch_id and not await db.fetchone("SELECT 1 FROM branches WHERE id=?", (branch_id,)):
            return bad("Filial topilmadi")
        await db.execute("UPDATE users SET branch_id=? WHERE tg_id=?", (branch_id, tid))
    row = await db.fetchone(
        "SELECT u.tg_id, u.full_name, u.branch_id, b.name AS branch_name, t.pay_type, t.pay_value, "
        "t.registry_rate, t.low_pay_percent, "
        "(t.ref_photo IS NOT NULL) AS has_ref_photo, "
        "(t.ref_photo_left IS NOT NULL) AS has_ref_photo_left, "
        "(t.ref_photo_right IS NOT NULL) AS has_ref_photo_right, "
        "(SELECT COUNT(*) FROM groups g WHERE g.teacher_id=u.tg_id AND g.archived=0) AS groups "
        "FROM users u JOIN teachers t ON t.tg_id=u.tg_id LEFT JOIN branches b ON b.id=u.branch_id "
        "WHERE u.tg_id=?", (tid,))
    return web.json_response({"ok": True, "teacher": teacher_out(row)})


REF_PHOTO_COLUMNS = {"front": "ref_photo", "left": "ref_photo_left", "right": "ref_photo_right"}


async def api_teacher_ref_photo_post(request):
    """Direktor o'qituvchining namuna rasmini yuklaydi - 'front' (asosiy, majburiy) bu
    funksiyani yoqadi; 'left'/'right' (ixtiyoriy, telefonda Face ID sozlashdagi kabi turli
    burchaklar) - yuz tekshiruvi aniqligini oshirish uchun qo'shimcha namunalar, xohlasa
    keyinroq ham qo'shsa bo'ladi. Barchasi keyinchalik har kungi selfi bilan solishtiriladi."""
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        tid = int(request.match_info["tid"])
        body = await request.json()
        photo = base64.b64decode(body["photo"])
        angle = body.get("angle", "front")
        assert photo and angle in REF_PHOTO_COLUMNS
    except Exception:
        return bad("Rasm noto'g'ri")
    if len(photo) > 5 * 1024 * 1024:
        return bad("Rasm juda katta (5 MB gacha)")
    if not await db.fetchone("SELECT 1 FROM teachers WHERE tg_id=?", (tid,)):
        return bad("Topilmadi", 404)
    await db.execute(f"UPDATE teachers SET {REF_PHOTO_COLUMNS[angle]}=? WHERE tg_id=?", (photo, tid))
    return web.json_response({"ok": True})


async def api_teacher_delete(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        tid = int(request.match_info["tid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    t = await db.fetchone("SELECT full_name, role FROM users WHERE tg_id=?", (tid,))
    if not t or not await db.fetchone("SELECT 1 FROM teachers WHERE tg_id=?", (tid,)):
        return bad("Topilmadi", 404)
    if t["role"] in ("admin", "director"):
        # Admin/direktor o'zi ham dars bergan - faqat oylik sozlamasini va guruh bog'lanishini
        # o'chiramiz, o'zining hisobi (roli) butunlay saqlanib qoladi.
        await db.batch([("UPDATE groups SET teacher_id=NULL WHERE teacher_id=?", (tid,)),
                        ("DELETE FROM teachers WHERE tg_id=?", (tid,))])
        return web.json_response({"ok": True})
    assistants = await db.fetchall("SELECT tg_id FROM assistants WHERE teacher_id=?", (tid,))
    await db.batch([("UPDATE groups SET teacher_id=NULL WHERE teacher_id=?", (tid,)),
                    ("DELETE FROM teachers WHERE tg_id=?", (tid,)),
                    ("DELETE FROM assistants WHERE teacher_id=?", (tid,)),
                    ("DELETE FROM users WHERE tg_id=?", (tid,))] +
                   [("DELETE FROM users WHERE tg_id=?", (a["tg_id"],)) for a in assistants])
    return web.json_response({"ok": True})


async def _assistant_teacher_access(db, uid, role, tid):
    """Admin/direktor shu o'qituvchining yordamchilarini boshqarishi mumkinmi (filial cheklovi bilan)."""
    t = await db.fetchone("SELECT u.branch_id FROM users u JOIN teachers t ON t.tg_id=u.tg_id WHERE u.tg_id=?", (tid,))
    if not t:
        return False
    scope = await D.admin_branch_scope(db, uid, role)
    return scope is None or t["branch_id"] == scope


async def api_assistants_get(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        tid = int(request.match_info["tid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    if not await _assistant_teacher_access(db, uid, role, tid):
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    rows = await db.fetchall(
        "SELECT a.tg_id, u.full_name FROM assistants a JOIN users u ON u.tg_id=a.tg_id "
        "WHERE a.teacher_id=? ORDER BY u.full_name", (tid,))
    return web.json_response({"assistants": [{"id": r["tg_id"], "name": r["full_name"]} for r in rows]})


async def api_assistant_post(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        tid = int(request.match_info["tid"])
        body = await request.json()
        aid = int(body["id"])
        name = clean_text(body.get("name"), 80)
    except Exception:
        return bad("Ma'lumotlar noto'g'ri")
    if len(name) < 2:
        return bad("Ism familiyani to'liq kiriting")
    if not await _assistant_teacher_access(db, uid, role, tid):
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    if await db.fetchone("SELECT 1 FROM users WHERE tg_id=?", (aid,)):
        return bad("Bu ID allaqachon ro'yxatda bor")
    await db.batch([
        ("INSERT INTO users(tg_id,full_name,role) VALUES(?,?,'teacher')", (aid, name)),
        ("INSERT INTO assistants(tg_id,teacher_id) VALUES(?,?)", (aid, tid))])
    return web.json_response({"ok": True})


async def api_assistant_delete(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        aid = int(request.match_info["aid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    a = await db.fetchone("SELECT teacher_id FROM assistants WHERE tg_id=?", (aid,))
    if not a or not await _assistant_teacher_access(db, uid, role, a["teacher_id"]):
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    await db.batch([("DELETE FROM assistants WHERE tg_id=?", (aid,)),
                    ("DELETE FROM users WHERE tg_id=?", (aid,))])
    return web.json_response({"ok": True})


async def api_teacher_registry_branches_get(request):
    """O'qituvchi guruh olib boradigan filiallar, har biri uchun amaldagi reyestr narxi bilan -
    bitta o'qituvchi bir nechta filialda reyestr o'qitsa, har biriga alohida narx belgilash uchun."""
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        tid = int(request.match_info["tid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    if not await db.fetchone("SELECT 1 FROM teachers WHERE tg_id=?", (tid,)):
        return bad("Topilmadi", 404)
    scope = await D.admin_branch_scope(db, uid, role)
    branches = await D.teacher_registry_branches(db, tid)
    if scope is not None:
        branches = [b for b in branches if b["id"] == scope]
    return web.json_response({"branches": branches})


async def api_teacher_registry_branches_patch(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        tid = int(request.match_info["tid"])
        body = await request.json()
        rates = body["rates"]
        parsed = [(int(r["branch"]), int(r["rate"])) for r in rates]
        assert all(rate >= 0 for _, rate in parsed)
    except Exception:
        return bad("Ma'lumotlar noto'g'ri")
    if not await db.fetchone("SELECT 1 FROM teachers WHERE tg_id=?", (tid,)):
        return bad("Topilmadi", 404)
    await db.batch([
        ("INSERT INTO teacher_branch_registry(teacher_id,branch_id,rate) VALUES(?,?,?) "
         "ON CONFLICT(teacher_id,branch_id) DO UPDATE SET rate=excluded.rate", (tid, bid, rate))
        for bid, rate in parsed])
    return web.json_response({"ok": True})


def admin_out(r):
    return {"id": r["tg_id"], "name": r["full_name"], "branch_id": r["branch_id"], "branch_name": r["branch_name"]}


async def api_admins(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    rows = await db.fetchall(
        "SELECT u.tg_id, u.full_name, u.branch_id, b.name AS branch_name FROM users u "
        "LEFT JOIN branches b ON b.id=u.branch_id WHERE u.role='admin' ORDER BY u.full_name")
    return web.json_response({"admins": [admin_out(r) for r in rows]})


async def api_admin_post(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        body = await request.json()
        aid = int(body["id"])
        name = clean_text(body.get("name"), 80)
    except Exception:
        return bad("Ma'lumotlar noto'g'ri")
    if len(name) < 2:
        return bad("Ism familiyani to'liq kiriting")
    if await db.fetchone("SELECT 1 FROM users WHERE tg_id=?", (aid,)):
        return bad("Bu ID allaqachon ro'yxatda bor")
    branch_id = int(body["branch"]) if body.get("branch") else None
    if branch_id and not await db.fetchone("SELECT 1 FROM branches WHERE id=?", (branch_id,)):
        return bad("Filial topilmadi")
    await db.execute("INSERT INTO users(tg_id,full_name,role,branch_id) VALUES(?,?,'admin',?)",
                     (aid, name, branch_id))
    return web.json_response({"ok": True})


async def api_admin_patch(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        aid = int(request.match_info["aid"])
        body = await request.json()
    except Exception:
        return bad("So'rov noto'g'ri")
    a = await db.fetchone("SELECT 1 FROM users WHERE tg_id=? AND role='admin'", (aid,))
    if not a:
        return bad("Topilmadi", 404)
    if "name" in body:
        name = clean_text(body["name"], 80)
        if len(name) < 2:
            return bad("Ism familiyani to'liq kiriting")
        await db.execute("UPDATE users SET full_name=? WHERE tg_id=?", (name, aid))
    if "branch" in body:
        branch_id = int(body["branch"]) if body.get("branch") else None
        if branch_id and not await db.fetchone("SELECT 1 FROM branches WHERE id=?", (branch_id,)):
            return bad("Filial topilmadi")
        await db.execute("UPDATE users SET branch_id=? WHERE tg_id=?", (branch_id, aid))
    row = await db.fetchone(
        "SELECT u.tg_id, u.full_name, u.branch_id, b.name AS branch_name FROM users u "
        "LEFT JOIN branches b ON b.id=u.branch_id WHERE u.tg_id=?", (aid,))
    return web.json_response({"ok": True, "admin": admin_out(row)})


async def api_admin_delete(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        aid = int(request.match_info["aid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    a = await db.fetchone("SELECT full_name FROM users WHERE tg_id=? AND role='admin'", (aid,))
    if not a:
        return bad("Topilmadi", 404)
    await db.execute("DELETE FROM users WHERE tg_id=? AND role='admin'", (aid,))
    return web.json_response({"ok": True})


async def api_orphan_students_get(request):
    """Guruhi o'chirilgan, lekin o'zi o'chirilmay qolgan ('yetim') o'quvchilar - odatda texnik
    xato yoki eski kod versiyasi tufayli yuzaga keladi (guruh o'chirilganda o'quvchilar tozalanmagan)."""
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    rows = await db.fetchall(
        "SELECT s.id, s.first_name, s.last_name FROM students s "
        "WHERE s.hidden=0 AND NOT EXISTS(SELECT 1 FROM groups g WHERE g.id=s.group_id) "
        "ORDER BY s.last_name, s.first_name")
    return web.json_response({"count": len(rows),
                              "students": [{"id": r["id"], "name": f"{r['last_name']} {r['first_name']}"}
                                          for r in rows]})


async def api_orphan_students_delete(request):
    uid, role, full_name = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    rows = await db.fetchall(
        "SELECT s.id FROM students s "
        "WHERE s.hidden=0 AND NOT EXISTS(SELECT 1 FROM groups g WHERE g.id=s.group_id)")
    for r in rows:
        await D.archive_or_delete_student(db, r["id"], full_name, role)
    return web.json_response({"ok": True, "removed": len(rows)})


async def api_registry_get(request):
    """Reyestr o'quvchilar soni/yashirinligi - filial bo'yicha alohida (har filial o'z yashirin
    rejimiga ega, bittasini yashirish boshqasiga tegmaydi)."""
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    branches = await D.registry_branch_stats(db)
    total = sum(b["total"] for b in branches)
    hidden_count = sum(b["hidden_count"] for b in branches)
    return web.json_response({"total": total, "hidden_count": hidden_count, "branches": branches})


async def api_registry_post(request):
    uid, role, _ = await auth(request)
    if role != "director":
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        body = await request.json()
        hide = bool(body["hide"])
        bid = body.get("branch")
        branch_id = int(bid) if bid not in (None, "", "none") else None
    except Exception:
        return bad("So'rov noto'g'ri")
    await D.set_registry_hidden_branch(db, branch_id, hide)
    return web.json_response({"ok": True})


# ---------------- Guruhni boshqarish (o'qituvchi almashtirish, o'chirish) ----------------
async def api_group_patch(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        gid = int(request.match_info["gid"])
        body = await request.json()
    except Exception:
        return bad("So'rov noto'g'ri")
    g = await db.fetchone("SELECT * FROM groups WHERE id=?", (gid,))
    if not g:
        return bad("Topilmadi", 404)
    scope = await D.admin_branch_scope(db, uid, role)
    if scope is not None and g["branch_id"] != scope:
        return bad("Bu guruh sizning filialingizga tegishli emas", 403)
    if "teacher" in body:
        tid = body["teacher"]
        tid = int(tid) if tid else None
        if tid and not await db.fetchone("SELECT 1 FROM teachers WHERE tg_id=?", (tid,)):
            return bad("O'qituvchi topilmadi")
        await db.execute("UPDATE groups SET teacher_id=? WHERE id=?", (tid, gid))
    if "branch" in body:
        bid = body["branch"]
        bid = int(bid) if bid else None
        if scope is not None and bid != scope:
            return bad("Faqat o'z filialingizga o'tkazishingiz mumkin", 403)
        if bid and not await db.fetchone("SELECT 1 FROM branches WHERE id=?", (bid,)):
            return bad("Filial topilmadi")
        await db.execute("UPDATE groups SET branch_id=? WHERE id=?", (bid, gid))
    if "name" in body:
        name = clean_text(body["name"], 40)
        if not name:
            return bad("Guruh nomini kiriting")
        if await db.fetchone("SELECT 1 FROM groups WHERE name=? AND id<>?", (name, gid)):
            return bad("Bunday nomli guruh bor")
        await db.execute("UPDATE groups SET name=? WHERE id=?", (name, gid))
    if "lesson_days" in body:
        days = body["lesson_days"] or ""
        if not all(d in "1234567" for d in days.replace(",", "")):
            return bad("Dars kunlari noto'g'ri")
        await db.execute("UPDATE groups SET lesson_days=? WHERE id=?", (days, gid))
    if "lesson_time" in body:
        t = (body["lesson_time"] or "").strip()
        if t:
            try:
                if "=" in t:
                    # har kun uchun alohida vaqt: '1=09:00,3=15:00'
                    norm = []
                    for part in t.split(","):
                        d, tm = part.split("=", 1)
                        assert d in "1234567"
                        hh, mm = tm.split(":")
                        assert 0 <= int(hh) < 24 and 0 <= int(mm) < 60
                        norm.append(f"{d}={int(hh):02d}:{int(mm):02d}")
                    t = ",".join(norm)
                else:
                    hh, mm = t.split(":")
                    assert 0 <= int(hh) < 24 and 0 <= int(mm) < 60
                    t = f"{int(hh):02d}:{int(mm):02d}"
            except Exception:
                return bad("Dars vaqti noto'g'ri (masalan 15:00)")
        await db.execute("UPDATE groups SET lesson_time=? WHERE id=?", (t, gid))
    return web.json_response({"ok": True})


async def _schedule_groups(db, uid, role):
    scope = await D.admin_branch_scope(db, uid, role)
    sql = ("SELECT g.id, g.name, g.lesson_days, g.lesson_time, u.full_name AS teacher FROM groups g "
           "LEFT JOIN users u ON u.tg_id=g.teacher_id WHERE g.archived=0")
    return await db.fetchall(sql + (" AND g.branch_id=?" if scope is not None else "") + " ORDER BY g.name",
                             (scope,) if scope is not None else ())


async def api_schedule_suggest(request):
    """Jadvali to'liq bo'lmagan yoki nomidagidan farq qiladigan guruhlar, nomidan topilgan taklif bilan."""
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    missing, differ = J.suggest(await _schedule_groups(request.app["db"], uid, role))
    return web.json_response({"missing": missing, "differ": differ})


async def api_schedule_bulk(request):
    """Bir nechta guruh jadvalini bir yo'la saqlaydi (hammasi yoki hech biri)."""
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        items = [(int(i["id"]), str(i["days"]), str(i["time"])) for i in (await request.json())["items"]]
    except Exception:
        return bad("So'rov noto'g'ri")
    names = {g["id"]: g["name"] for g in await _schedule_groups(db, uid, role)}
    if not items:
        return bad("Guruh tanlanmagan")
    for gid, days, tm in items:
        if gid not in names:
            return bad("Guruh topilmadi yoki ruxsat yo'q", 403)
        if not J.valid(days, tm):
            return bad(f"{names[gid]}: dars kuni yoki vaqti noto'g'ri")
    await db.batch([("UPDATE groups SET lesson_days=?, lesson_time=? WHERE id=?",
                     (",".join(sorted(days.split(","))), tm, gid)) for gid, days, tm in items])
    return web.json_response({"ok": True, "saved": len(items)})


async def api_group_delete(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        gid = int(request.match_info["gid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    g = await db.fetchone("SELECT name, branch_id FROM groups WHERE id=?", (gid,))
    if not g:
        return bad("Topilmadi", 404)
    scope = await D.admin_branch_scope(db, uid, role)
    if scope is not None and g["branch_id"] != scope:
        return bad("Bu guruh sizning filialingizga tegishli emas", 403)
    await D.archive_or_delete_group_students(db, gid)
    await D.archive_or_delete_group(db, gid)
    return web.json_response({"ok": True})


# ---------------- Excel eksport ----------------
async def api_export(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    scope = await D.admin_branch_scope(db, uid, role)
    from .extras import _sheet, _students_rows, STUD_HEAD
    from openpyxl import Workbook
    kind = request.query.get("type")
    mo = request.query.get("month") or D.current_month()
    wb = Workbook()
    if kind in ("debtors", "students"):
        debt = kind == "debtors"
        _sheet(wb, "Qarzdorlar" if debt else "O'quvchilar", STUD_HEAD, await _students_rows(db, mo, debt, scope), True)
        fname = f"{'qarzdorlar' if debt else 'oquvchilar'}_{mo}.xlsx"
    elif kind == "report":
        gsql = "SELECT * FROM groups"
        gargs = ()
        if scope is not None:
            gsql += " WHERE branch_id=?"
            gargs = (scope,)
        gsql += " ORDER BY name"
        grows = []
        for g in await db.fetchall(gsql, gargs):
            studs = await D.group_students(db, g["id"], mo)
            reg = sum(1 for s in studs if s["is_registry"])
            frozen = sum(1 for s in studs if s["frozen"] and not s["is_registry"])
            debtors = sum(1 for s in studs if not s["is_registry"] and not s["paid"])
            pay_rows = await D.group_payment_rows(db, g["id"], mo)
            paid = len({s["id"] for s in studs if not s["is_registry"] and not s["frozen"] and s["paid"]} |
                       {r["student_id"] for r in pay_rows})
            grows.append([g["name"], await D.group_income(db, g["id"], mo), paid, reg, frozen, debtors])
        _sheet(wb, "Guruhlar", ["Guruh", "Tushum", "To'laganlar", "Reyestr", "Muzlatilgan", "Qarzdorlar"], grows, True)
        tsql = "SELECT DISTINCT u.tg_id, u.full_name FROM users u JOIN teachers t ON t.tg_id=u.tg_id"
        targs = ()
        if scope is not None:
            tsql += " JOIN groups g ON g.teacher_id=u.tg_id WHERE g.branch_id=?"
            targs = (scope,)
        tsql += " ORDER BY u.full_name"
        trows = []
        for t in await db.fetchall(tsql, targs):
            pt, pv, _, total = await D.teacher_salary(db, t["tg_id"], mo, scope)
            trows.append([t["full_name"], "Foiz" if pt == "percent" else "O'quvchi boshiga", pv, round(total)])
        _sheet(wb, "Oyliklar", ["O'qituvchi", "Turi", "Qiymat", "Oylik"], trows)
        _sheet(wb, "O'quvchilar", STUD_HEAD, await _students_rows(db, mo, False, scope))
        fname = f"hisobot_{mo}.xlsx"
    else:
        return bad("Noto'g'ri turi")
    buf = io.BytesIO()
    wb.save(buf)
    return web.Response(body=buf.getvalue(),
                        headers={"Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 "Content-Disposition": f'attachment; filename="{fname}"'})


def content_disposition(name, ext):
    safe = "".join(c if c.isalnum() or c in " _-" else "_" for c in name).strip() or "guruh"
    return f"attachment; filename=\"{safe}.{ext}\"; filename*=UTF-8''{quote(name)}.{ext}"


async def api_export_group_roster(request):
    uid, role, _ = await auth(request)
    if role not in ("admin", "director"):
        return bad("Ruxsat yo'q", 403)
    db = request.app["db"]
    try:
        gid = int(request.query["group"])
    except Exception:
        return bad("group kerak")
    g = await db.fetchone("SELECT g.*, u.full_name AS tname FROM groups g "
                          "LEFT JOIN users u ON u.tg_id=g.teacher_id WHERE g.id=?", (gid,))
    if not g:
        return bad("Topilmadi", 404)
    studs = await D.group_students(db, gid)
    from .docgen import group_roster_docx
    data = group_roster_docx(g["name"], g["tname"], g["lesson_days"], g["lesson_time"], studs)
    return web.Response(body=data, headers={
        "Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "Content-Disposition": content_disposition(g["name"], "docx")})


# ---------------- Bildirishnomalar ----------------
WD_MAP = {"1": "Du", "2": "Se", "3": "Ch", "4": "Pa", "5": "Ju", "6": "Sh", "7": "Ya"}


async def api_notifications(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    staff = role in ("admin", "director")
    today = D.today_local()
    today_iso = today.isoformat()
    wd = str(today.isoweekday())
    items = []

    scope = await D.admin_branch_scope(db, uid, role)
    if staff:
        gsql = "SELECT g.*, u.full_name AS tname FROM groups g LEFT JOIN users u ON u.tg_id=g.teacher_id WHERE g.archived=0"
        gargs = ()
        if scope is not None:
            gsql += " AND g.branch_id=?"
            gargs = (scope,)
        gsql += " ORDER BY g.name"
        groups = await db.fetchall(gsql, gargs)
    else:
        groups = await db.fetchall("SELECT * FROM groups WHERE teacher_id=? AND archived=0 ORDER BY name",
                                   (await D.effective_teacher_id(db, uid),))

    taken_today = {r["group_id"] for r in await db.fetchall(
        "SELECT DISTINCT group_id FROM attendance WHERE day=?", (today_iso,))}
    paid_ids = {r["student_id"] for r in await db.fetchall(
        "SELECT DISTINCT student_id FROM payments WHERE month=?", (D.current_month(),))}
    debt_counts = await debtor_counts_by_group(db, paid_ids)

    for g in groups:
        if g["lesson_days"] and wd in g["lesson_days"].split(",") and g["id"] not in taken_today:
            day_t = D.lesson_time_for_day(g["lesson_days"], g["lesson_time"], wd)
            items.append({"kind": "no_attendance", "icon": "⏰", "group": g["id"], "group_name": g["name"],
                         "text": f"{g['name']}: bugungi dars ({day_t or '-'}) davomati hali olinmagan"})
        n = debt_counts.get(g["id"], 0)
        if n:
            items.append({"kind": "debtors", "icon": "❌", "group": g["id"], "group_name": g["name"],
                         "text": f"{g['name']}: {n} ta qarzdor"})

    if staff:
        cntsql = ("SELECT COUNT(*) FROM students s JOIN groups g ON g.id=s.group_id "
                 "WHERE g.teacher_id=t.tg_id AND g.archived=0 AND s.is_registry=1 AND s.hidden=0")
        if scope is not None:
            cntsql += " AND g.branch_id=?"
        tsql = (f"SELECT u.full_name, t.tg_id, t.registry_rate, ({cntsql}) AS n "
               "FROM teachers t JOIN users u ON u.tg_id=t.tg_id")
        targs = (scope,) if scope is not None else ()
        for t in await db.fetchall(tsql, targs):
            if t["n"] and not t["registry_rate"]:
                items.append({"kind": "no_price", "icon": "⚠️", "group": None, "teacher": t["tg_id"],
                             "text": f"{t['full_name']}: reyestr o'quvchilari bor, lekin dars narxi kiritilmagan"})

    order = {"no_price": 0, "no_attendance": 1, "debtors": 2}
    items.sort(key=lambda x: order.get(x["kind"], 9))
    return web.json_response({"items": items, "count": len(items)})


# ---------------- Ota-ona (faqat ko'rish) ----------------
async def api_parent_link_post(request):
    uid, role, _ = await auth(request)
    db = request.app["db"]
    try:
        sid = int(request.match_info["sid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    s = await db.fetchone("SELECT last_name, first_name, phone, group_id FROM students WHERE id=?", (sid,))
    if not s or not await can_access(db, uid, role, s["group_id"]):
        return bad("Topilmadi yoki ruxsat yo'q", 404)
    from . import config as CFG
    from .ptoken import make
    if not CFG.BOT_USERNAME:
        return bad("Bot nomi hali aniqlanmadi, birozdan keyin urinib ko'ring")
    return web.json_response({"url": f"https://t.me/{CFG.BOT_USERNAME}?start={make(sid)}", "phone": s["phone"],
                              "name": f"{s['last_name']} {s['first_name']}"})


async def api_parent_me(request):
    uid = await auth_any(request)
    db = request.app["db"]
    rows = await db.fetchall(
        # Bitta guruhiga ulangan ota-ona bolaning boshqa faol guruhlarini ham ko'radi.
        "SELECT s.*, g.name AS gname, g.id AS gid, u.full_name AS tname FROM students s "
        "LEFT JOIN groups g ON g.id=s.group_id LEFT JOIN users u ON u.tg_id=g.teacher_id WHERE "
        "s.id IN (SELECT student_id FROM parent_links WHERE parent_tg_id=?) OR (s.hidden=0 "
        "AND s.person_id IN (SELECT x.person_id FROM parent_links pl JOIN students x ON x.id=pl.student_id "
        "WHERE pl.parent_tg_id=?) AND s.id NOT IN (SELECT student_id FROM parent_blocks WHERE parent_tg_id=?)) "
        "ORDER BY s.last_name, s.first_name, g.name", (uid, uid, uid))
    if not rows:
        return web.json_response({"linked": False})
    mo = D.current_month()
    children = []
    for s in rows:
        paid = await db.fetchone("SELECT COUNT(*) n FROM payments "
                                 "WHERE student_id=? AND month=?", (s["id"], mo))
        days, hist = await A.history(db, s["gid"], n=8)
        mine = hist.get(s["id"], {})
        exams = await db.fetchall(
            "SELECT e.title, e.max_score, e.day, es.score, es.grade FROM exam_scores es "
            "JOIN exams e ON e.id=es.exam_id WHERE es.student_id=? ORDER BY e.day DESC, e.id DESC LIMIT 5",
            (s["id"],))
        children.append({
            "id": s["id"], "name": f"{s['last_name']} {s['first_name']}", "grade": s["grade"],
            "group": s["gname"] or "(guruh o'chirilgan)", "teacher": s["tname"], "is_registry": bool(s["is_registry"]),
            "paid": bool(s["is_registry"]) or paid["n"] > 0, "month": mo,
            "history": [{"day": d, "status": mine.get(d, "")} for d in days],
            "exams": [dict(x) for x in exams]})
    return web.json_response({"linked": True, "children": children})


async def api_parent_unlink(request):
    """Ota-ona o'zini shu o'quvchining ota-onasi ro'yxatidan chiqarib tashlaydi (bazadan o'chiriladi).
    Havola doimiy (parametrsiz, muddatsiz) bo'lgani uchun, shu parent+student juftligi
    parent_blocks'ga ham yoziladi - aks holda eski /start havolasini qayta bosib, avtomatik
    qayta ulanib qolishi mumkin edi."""
    uid = await auth_any(request)
    db = request.app["db"]
    try:
        sid = int(request.match_info["sid"])
    except Exception:
        return bad("So'rov noto'g'ri")
    # Bolaning hamma guruhidan uziladi, aks holda boshqa guruhi orqali yana ko'rinib qolardi.
    ids = [m["id"] for m in await O.members(db, sid, active=False)] or [sid]
    mine = await db.fetchone("SELECT 1 FROM parent_links WHERE parent_tg_id=? AND student_id IN "
                             f"({','.join('?' * len(ids))})", (uid, *ids))
    if mine:
        await db.batch([x for i in ids for x in (
            ("DELETE FROM parent_links WHERE parent_tg_id=? AND student_id=?", (uid, i)),
            ("INSERT OR IGNORE INTO parent_blocks(parent_tg_id, student_id) VALUES(?,?)", (uid, i)))])
    return web.json_response({"ok": True})


def create_app(db, bot=None) -> web.Application:
    app = web.Application(middlewares=[errors_mw])
    app["db"] = db
    app["bot"] = bot
    app.router.add_get("/", health)
    app.router.add_get("/app", index)
    app.router.add_get("/api/me", api_me)
    app.router.add_get("/api/dl-token", api_dl_token)
    app.router.add_get("/api/attendance", api_attendance_get)
    app.router.add_post("/api/attendance", api_attendance_post)
    app.router.add_get("/api/dashboard", api_dashboard)
    app.router.add_get("/api/groups", api_groups)
    app.router.add_get("/api/branches", api_branches_get)
    app.router.add_post("/api/branches", api_branch_post)
    app.router.add_post("/api/map-link", api_map_link)
    app.router.add_patch("/api/branches/{bid}", api_branch_patch)
    app.router.add_post("/api/branches/{bid}/assign-unassigned", api_branch_assign_unassigned)
    app.router.add_delete("/api/branches/{bid}", api_branch_delete)
    app.router.add_post("/api/groups", api_groups_post)
    app.router.add_get("/api/schedule-suggest", api_schedule_suggest)
    app.router.add_post("/api/schedule-bulk", api_schedule_bulk)
    app.router.add_get("/api/students", api_students_get)
    app.router.add_post("/api/students", api_students_post)
    app.router.add_patch("/api/students/{sid}", api_student_patch)
    app.router.add_get("/api/students/{sid}/groups", api_student_groups)
    app.router.add_post("/api/students/{sid}/enroll", api_student_enroll)
    app.router.add_post("/api/students/{sid}/unlink", api_student_unlink)
    app.router.add_get("/api/persons", api_persons_get)
    app.router.add_post("/api/persons/link", api_persons_link)
    app.router.add_delete("/api/students/{sid}", api_student_delete)
    app.router.add_get("/api/students-archived", api_archived_students_get)
    app.router.add_get("/api/students/{sid}/attendance", api_student_attendance_get)
    app.router.add_post("/api/payments", api_payment_post)
    app.router.add_get("/api/payments", api_payments_get)
    app.router.add_delete("/api/payments/{pid}", api_payment_delete)
    app.router.add_post("/api/payments/{pid}/receipt", api_payment_receipt)
    app.router.add_get("/api/salary", api_salary)
    app.router.add_get("/api/advances", api_advances_get)
    app.router.add_post("/api/advances", api_advance_post)
    app.router.add_delete("/api/advances/{aid}", api_advance_delete)
    app.router.add_get("/api/teacher-ranking", api_teacher_ranking)
    app.router.add_get("/api/teachers", api_teachers)
    app.router.add_post("/api/teachers", api_teacher_post)
    app.router.add_patch("/api/teachers/{tid}", api_teacher_patch)
    app.router.add_post("/api/teachers/{tid}/ref-photo", api_teacher_ref_photo_post)
    app.router.add_post("/api/groups/{gid}/checkin", api_group_checkin_post)
    app.router.add_post("/api/self-checkin", api_self_checkin_post)
    app.router.add_get("/api/staff-attendance", api_staff_attendance_get)
    app.router.add_get("/api/staff-attendance/{tid}", api_staff_attendance_detail_get)
    app.router.add_delete("/api/teachers/{tid}", api_teacher_delete)
    app.router.add_get("/api/teachers/{tid}/assistants", api_assistants_get)
    app.router.add_post("/api/teachers/{tid}/assistants", api_assistant_post)
    app.router.add_get("/api/teachers/{tid}/registry-branches", api_teacher_registry_branches_get)
    app.router.add_patch("/api/teachers/{tid}/registry-branches", api_teacher_registry_branches_patch)
    app.router.add_delete("/api/assistants/{aid}", api_assistant_delete)
    app.router.add_get("/api/admins", api_admins)
    app.router.add_post("/api/admins", api_admin_post)
    app.router.add_patch("/api/admins/{aid}", api_admin_patch)
    app.router.add_delete("/api/admins/{aid}", api_admin_delete)
    app.router.add_get("/api/registry", api_registry_get)
    app.router.add_get("/api/students-orphaned", api_orphan_students_get)
    app.router.add_delete("/api/students-orphaned", api_orphan_students_delete)
    app.router.add_post("/api/registry", api_registry_post)
    app.router.add_get("/api/groups/{gid}/payments", api_group_payments)
    app.router.add_patch("/api/groups/{gid}", api_group_patch)
    app.router.add_delete("/api/groups/{gid}", api_group_delete)
    app.router.add_get("/api/export", api_export)
    app.router.add_get("/api/export-group-roster", api_export_group_roster)
    app.router.add_get("/api/leads", api_leads_get)
    app.router.add_get("/api/leads/stats", api_leads_stats)
    app.router.add_post("/api/leads", api_leads_post)
    app.router.add_patch("/api/leads/{lid}", api_lead_patch)
    app.router.add_post("/api/leads/{lid}/convert", api_lead_convert)
    app.router.add_post("/api/leads/{lid}/decline", api_lead_decline)
    app.router.add_delete("/api/leads/{lid}", api_lead_delete)
    app.router.add_get("/api/notifications", api_notifications)
    app.router.add_get("/api/exams", api_exams_get)
    app.router.add_post("/api/exams", api_exam_post)
    app.router.add_get("/api/exams/{eid}", api_exam_get)
    app.router.add_post("/api/exams/{eid}/scores", api_exam_scores_post)
    app.router.add_post("/api/exams/{eid}/notify-parents", api_exam_notify_parents)
    app.router.add_post("/api/debtors/notify", api_debtors_notify)
    app.router.add_delete("/api/exams/{eid}", api_exam_delete)
    app.router.add_get("/api/students/{sid}/exams", api_student_exams_get)
    app.router.add_get("/api/certificates", api_certificates_get)
    app.router.add_get("/api/certificates/graduated", api_certificates_graduated)
    app.router.add_get("/api/students/{sid}/certificates", api_student_certificates_get)
    app.router.add_post("/api/students/{sid}/certificates", api_student_certificate_post)
    app.router.add_post("/api/students/{sid}/cert189", api_student_cert189_post)
    app.router.add_post("/api/students/{sid}/parent-link", api_parent_link_post)
    app.router.add_get("/parent", parent_index)
    app.router.add_get("/api/parent/me", api_parent_me)
    app.router.add_delete("/api/parent/me/{sid}", api_parent_unlink)
    return app


async def start_server(db, bot, port: int):
    runner = web.AppRunner(create_app(db, bot))
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    log.info("Veb-server %s portda ishga tushdi", port)
    return runner
