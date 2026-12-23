import asyncio
import calendar
import io
import logging
from datetime import datetime, timedelta, timezone

from aiogram import Router, F, Bot
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery, BufferedInputFile, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

from openpyxl import Workbook
from openpyxl.styles import Font

from . import db as D
from . import odam as O
from .config import TZ_OFFSET, REMINDER_HOUR, WEBAPP_URL
from .importer import parse_file
from .pdfgen import staff_checkin_pdf
from .xabar import remind_unread
from .handlers import (webapp_markup, Role, STAFF, ANYONE, DIRECTOR, prev_months, with_phone, student_pager, group_picker, confirm_kb, money, months_markup, debtors_text,
                       can_access_group, normalize_phone, _teacher_scope)

router = Router()
log = logging.getLogger(__name__)


# ---------------- O'quvchini boshqa guruhga ko'chirish ----------------
@router.message(F.text == "🔀 O'quvchini ko'chirish", STAFF)
async def mv_start(m: Message, db):
    mk = await group_picker(db, "mg")
    await m.answer("Qaysi guruhdan?", reply_markup=mk) if mk else await m.answer("Guruhlar yo'q.")


@router.callback_query(F.data.startswith("mg:"), STAFF)
async def mv_group(c: CallbackQuery, db):
    mk, n = await student_pager(db, int(c.data[3:]), 0, "ms2")
    await c.message.answer("Qaysi o'quvchi?" if n else "Guruhda o'quvchi yo'q.", reply_markup=mk)
    await c.answer()


@router.callback_query(F.data.startswith("ms2:"), STAFF)
async def mv_student(c: CallbackQuery, db):
    sid = int(c.data[4:])
    s = await db.fetchone("SELECT * FROM students WHERE id=?", (sid,))
    if not s:
        return await c.answer("Topilmadi", show_alert=True)
    groups = await db.fetchall("SELECT * FROM groups WHERE id<>? ORDER BY name", (s["group_id"],))
    if not groups:
        return await c.answer("Boshqa guruh yo'q", show_alert=True)
    b = InlineKeyboardBuilder()
    for g in groups:
        b.button(text=g["name"], callback_data=f"mt:{sid}:{g['id']}")
    b.adjust(2)
    await c.message.answer(f"{s['last_name']} {s['first_name']} qaysi guruhga ko'chirilsin?",
                           reply_markup=b.as_markup())
    await c.answer()


@router.callback_query(F.data.startswith("mt:"), STAFF)
async def mv_do(c: CallbackQuery, db):
    _, sid, gid = c.data.split(":")
    s = await db.fetchone("SELECT * FROM students WHERE id=?", (int(sid),))
    g = await db.fetchone("SELECT * FROM groups WHERE id=?", (int(gid),))
    if not s or not g:
        return await c.answer("Topilmadi", show_alert=True)
    if await O.in_group(db, s["id"], g["id"]):
        return await c.answer("O'quvchi bu guruhda allaqachon bor", show_alert=True)
    # Joriy oy to'lovlari ham o'quvchi bilan ko'chadi: tushum va oylik yangi guruhga o'tadi,
    # ikkala o'qituvchida bir xil o'quvchi ikki marta hisoblanmaydi. Eski oylar o'zgarmaydi.
    await db.batch([("UPDATE students SET group_id=? WHERE id=?", (g["id"], s["id"])),
                    ("UPDATE payments SET group_id=? WHERE student_id=? AND month=?",
                     (g["id"], s["id"], D.current_month()))])
    await c.message.edit_text(f"✅ {s['last_name']} {s['first_name']} {g['name']} guruhiga ko'chirildi.")
    await c.answer()


# ---------------- Telefon raqamini kiritish / o'zgartirish ----------------
class EditPhone(StatesGroup):
    value = State()


@router.message(F.text == "📞 Telefonni o'zgartirish", ANYONE)
async def ph_start(m: Message, db):
    uid = m.from_user.id
    mk = await group_picker(db, "pg2", await _teacher_scope(db, uid))
    await m.answer("Qaysi guruh?", reply_markup=mk) if mk else await m.answer("Guruhlar yo'q.")


@router.callback_query(F.data.startswith("pg2:"))
async def ph_group(c: CallbackQuery, db):
    gid = int(c.data[4:])
    if not await can_access_group(db, c.from_user.id, gid):
        return await c.answer("Bu sizning guruhingiz emas", show_alert=True)
    mk, n = await student_pager(db, gid, 0, "ph")
    await c.message.answer("Qaysi o'quvchi?" if n else "Guruhda o'quvchi yo'q.", reply_markup=mk)
    await c.answer()


@router.callback_query(F.data.startswith("ph:"))
async def ph_student(c: CallbackQuery, db, state: FSMContext):
    sid = int(c.data[3:])
    s = await db.fetchone("SELECT * FROM students WHERE id=?", (sid,))
    if not s or not await can_access_group(db, c.from_user.id, s["group_id"]):
        return await c.answer("Ruxsat yo'q yoki topilmadi", show_alert=True)
    await state.set_state(EditPhone.value)
    await state.update_data(student_id=sid)
    await c.message.answer(f"{s['last_name']} {s['first_name']} uchun yangi telefon raqam (masalan 90 123 45 67):")
    await c.answer()


@router.message(EditPhone.value)
async def ph_save(m: Message, db, state: FSMContext):
    phone = normalize_phone(m.text or "")
    if phone is None:
        return await m.answer("Raqam noto'g'ri. Masalan: 90 123 45 67")
    sid = (await state.get_data())["student_id"]
    await db.execute("UPDATE students SET phone=? WHERE archived=0 AND COALESCE(person_id,id)="
                     "(SELECT COALESCE(person_id,id) FROM students WHERE id=?)", (phone, sid))
    await state.clear()
    await m.answer(f"✅ Saqlandi: {phone or 'raqamsiz'}")


# ---------------- Filial joylashuvi (Telegram joylashuvi orqali) ----------------
@router.message(F.location, DIRECTOR)
async def bl_ask(m: Message, db):
    """Direktor joylashuvni yuborsa (o'ziniki yoki filialdagi odamdan forward), qaysi filialga
    tegishli ekani so'raladi. Koordinata tugmaning o'zida turadi, holat saqlanmaydi."""
    branches = await db.fetchall("SELECT id, name, lat FROM branches ORDER BY name")
    if not branches:
        return await m.answer("Avval ilovada Xodimlar bo'limidan filial qo'shing.")
    b = InlineKeyboardBuilder()
    for r in branches:
        b.button(text=f"🏢 {r['name']}" + (" (almashtirish)" if r["lat"] is not None else ""),
                 callback_data=f"brl:{r['id']}:{m.location.latitude:.6f}:{m.location.longitude:.6f}")
    b.button(text="❌ Bekor qilish", callback_data="brl:0")
    b.adjust(1)
    await m.answer("📍 Bu qaysi filialning joylashuvi?", reply_markup=b.as_markup())


@router.callback_query(F.data.startswith("brl:"), DIRECTOR)
async def bl_save(c: CallbackQuery, db):
    parts = c.data.split(":")
    if len(parts) != 4:
        await c.message.edit_text("Bekor qilindi.")
        return await c.answer()
    br = await db.fetchone("SELECT name FROM branches WHERE id=?", (int(parts[1]),))
    if not br:
        return await c.answer("Filial topilmadi", show_alert=True)
    await db.execute("UPDATE branches SET lat=?, lng=? WHERE id=?",
                     (float(parts[2]), float(parts[3]), int(parts[1])))
    await c.message.edit_text(f"✅ {br['name']} filialining joylashuvi saqlandi.")
    await c.answer()


# ---------------- To'lovni bekor qilish ----------------
@router.message(F.text == "↩️ To'lovni bekor qilish", STAFF)
async def cp_start(m: Message, db):
    mk = await group_picker(db, "cg")
    await m.answer("Qaysi guruh?", reply_markup=mk) if mk else await m.answer("Guruhlar yo'q.")


@router.callback_query(F.data.startswith("cg:"), STAFF)
async def cp_group(c: CallbackQuery, db):
    mk, n = await student_pager(db, int(c.data[3:]), 0, "cs")
    await c.message.answer("Qaysi o'quvchi?" if n else "Guruhda o'quvchi yo'q.", reply_markup=mk)
    await c.answer()


@router.callback_query(F.data.startswith("cs:"), STAFF)
async def cp_student(c: CallbackQuery, db):
    sid = int(c.data[3:])
    pays = await db.fetchall("SELECT * FROM payments WHERE student_id=? ORDER BY id DESC LIMIT 10", (sid,))
    if not pays:
        return await c.answer("Bu o'quvchida to'lov yo'q", show_alert=True)
    b = InlineKeyboardBuilder()
    for p in pays:
        method = D.PAY_METHODS.get(p["method"])
        b.button(text=f"{p['month']} | {money(p['amount'])} | {D.show_time(p['created_at'])}" +
                      (f" | {method}" if method else ""),
                 callback_data=f"cp:{p['id']}")
    b.adjust(1)
    await c.message.answer("Qaysi to'lov bekor qilinsin? (oxirgi 10 ta)", reply_markup=b.as_markup())
    await c.answer()


@router.callback_query(F.data.startswith("cp:"), STAFF)
async def cp_ask(c: CallbackQuery, db):
    p = await db.fetchone("SELECT * FROM payments WHERE id=?", (int(c.data[3:]),))
    if not p:
        return await c.answer("Topilmadi", show_alert=True)
    await c.message.answer(f"⚠️ {p['month']} oyi uchun {money(p['amount'])} to'lov bekor qilinsinmi?",
                           reply_markup=confirm_kb(f"cpy:{p['id']}"))
    await c.answer()


@router.callback_query(F.data.startswith("cpy:"), STAFF)
async def cp_do(c: CallbackQuery, db):
    pid = int(c.data[4:])
    p = await db.fetchone("SELECT * FROM payments WHERE id=?", (pid,))
    if not p:
        return await c.answer("Topilmadi", show_alert=True)
    await db.execute("DELETE FROM payments WHERE id=?", (pid,))
    await c.message.edit_text(f"↩️ {money(p['amount'])} to'lov ({p['month']}) bekor qilindi.")
    await c.answer()


# ---------------- Oylik hisobot (o'tgan oylar) ----------------
@router.message(F.text == "📅 Hisobot", STAFF)
async def rp_start(m: Message):
    await m.answer("Qaysi oy uchun hisobot?", reply_markup=months_markup("rp"))


async def report_text(db, month):
    out = [f"📅 Hisobot: {month}", "", "Guruhlar:"]
    total = 0
    for g in await db.fetchall("SELECT * FROM groups ORDER BY name"):
        studs = await D.group_students(db, g["id"], month)
        reg = sum(1 for s in studs if s["is_registry"])
        frozen = sum(1 for s in studs if s["frozen"] and not s["is_registry"])
        paid = sum(1 for s in studs if s["paid"]) - reg - frozen
        income = await D.group_income(db, g["id"], month)
        total += income
        out.append(f"• {g['name']}: {money(income)} | to'lagan {paid}, "
                   + (f"reyestr {reg}, " if reg else "") + (f"muzlatilgan {frozen}, " if frozen else "")
                   + f"qarzdor {len(studs) - paid - reg - frozen}")
    reg_total = await D.registry_total(db, month)
    out.append(f"Jami tushum: {money(total)}")
    if reg_total:
        out.append(f"🏛 Reyestr (davlat to'lovi, o'qituvchilarga to'liq): {money(reg_total)}")
    out += ["", "O'qituvchilar oyligi:"]
    paid_out = 0
    for t in await db.fetchall("SELECT u.tg_id, u.full_name FROM users u JOIN teachers t ON t.tg_id=u.tg_id "
                               "ORDER BY u.full_name"):
        sal = (await D.teacher_salary(db, t["tg_id"], month))[3]
        paid_out += sal
        out.append(f"• {t['full_name']}: {money(sal)}")
    out.append(f"Jami oyliklar: {money(paid_out)}")
    return "\n".join(out)


@router.callback_query(F.data.startswith("rp:"), STAFF)
async def rp_month(c: CallbackQuery, db):
    await c.message.edit_text(await report_text(db, c.data[3:]) + "\n\nBoshqa oy:",
                              reply_markup=months_markup("rp"))
    await c.answer()


# ---------------- Oy oxirida qarzdorlar haqida avtomatik xabar ----------------
def local_now():
    return datetime.now(timezone(timedelta(hours=TZ_OFFSET)))


async def send_month_end_notice(bot: Bot, db):
    now = local_now()
    last_day = calendar.monthrange(now.year, now.month)[1]
    key = f"debt-{now:%Y-%m}"
    if now.day != last_day or now.hour < REMINDER_HOUR:
        return
    if await db.fetchone("SELECT 1 FROM notices WHERE key=?", (key,)):
        return
    parts = [f"⏰ Oy tugayapti ({now:%Y-%m}). Qarzdor o'quvchilar:"]
    for g in await db.fetchall("SELECT id FROM groups ORDER BY name"):
        parts.append(await debtors_text(db, g["id"]))
    text = "\n\n".join(parts)
    chunks, cur = [], ""
    for block in text.split("\n\n"):
        if len(cur) + len(block) + 2 > 3800:
            chunks.append(cur)
            cur = ""
        cur += block + "\n\n"
    chunks.append(cur)
    staff = await db.fetchall("SELECT tg_id FROM users WHERE role IN ('admin','director')")
    for u in staff:
        for ch in chunks:
            try:
                await bot.send_message(u["tg_id"], ch.strip())
            except Exception:
                log.warning("Xabar yuborilmadi: %s", u["tg_id"])
    await db.execute("INSERT OR IGNORE INTO notices(key) VALUES(?)", (key,))


ATT_FIRST_REMINDER_MIN = 10   # dars boshlangandan necha daqiqa o'tib birinchi eslatma
ATT_REPEAT_EVERY_MIN = 3      # keyin har necha daqiqada qayta eslatiladi
ATT_FINAL_WINDOW_MIN = 180    # shu daqiqadan keyin ham olinmasa - direktorga sezilarli xabar


async def check_attendance_reminders(bot: Bot, db):
    """Dars boshlangandan ATT_FIRST_REMINDER_MIN daqiqa o'tib davomat olinmagan bo'lsa o'qituvchiga
    eslatma, keyin ham olinmasa har ATT_REPEAT_EVERY_MIN daqiqada qayta eslatiladi. ATT_FINAL_WINDOW_MIN
    (dars vaqtidan 3 soat) o'tgandan keyin ham baribir olinmagan bo'lsa, admin/direktorga sezilarli
    ogohlantirish yuboriladi - qaysi o'qituvchi davomat olmaganini aniq ko'rsatib."""
    now = D.now_local()
    today = now.date().isoformat()
    for g in await db.fetchall("SELECT g.id, g.name, g.teacher_id, g.lesson_days, g.lesson_time, u.full_name tname "
                               "FROM groups g LEFT JOIN users u ON u.tg_id=g.teacher_id "
                               "WHERE g.archived=0 AND g.lesson_days<>'' AND g.lesson_time<>'' AND g.teacher_id IS NOT NULL"):
        t = D.lesson_time_for_day(g["lesson_days"], g["lesson_time"], str(now.isoweekday()))
        if not t:
            continue
        try:
            hh, mm = map(int, t.split(":"))
        except ValueError:
            continue
        late = (now - now.replace(hour=hh, minute=mm, second=0, microsecond=0)).total_seconds() / 60
        if late < ATT_FIRST_REMINDER_MIN:
            continue
        if await db.fetchone("SELECT 1 FROM attendance WHERE group_id=? AND day=? LIMIT 1", (g["id"], today)):
            continue
        if late <= ATT_FINAL_WINDOW_MIN:
            bucket = int((late - ATT_FIRST_REMINDER_MIN) // ATT_REPEAT_EVERY_MIN)
            k1 = f"attrem-{g['id']}-{today}-{bucket}"
            if not await db.fetchone("SELECT 1 FROM notices WHERE key=?", (k1,)):
                await db.execute("INSERT OR IGNORE INTO notices(key) VALUES(?)", (k1,))
                kb_ = (webapp_markup("📝 Davomatni ochish") if WEBAPP_URL else
                       InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                           text="📝 Davomat olish", callback_data=f"ag:{g['id']}")]]))
                try:
                    await bot.send_message(g["teacher_id"], f"⏰ {g['name']} guruhi ({t}) davomati hali "
                                           "olinmadi. Iltimos, belgilab yuboring.", reply_markup=kb_)
                except Exception:
                    log.warning("Eslatma yuborilmadi: %s", g["teacher_id"])
        else:
            k2 = f"attfinal-{g['id']}-{today}"
            if not await db.fetchone("SELECT 1 FROM notices WHERE key=?", (k2,)):
                await db.execute("INSERT OR IGNORE INTO notices(key) VALUES(?)", (k2,))
                tname = g["tname"] or "Noma'lum o'qituvchi"
                text = (f"🚨🚨🚨 DIQQAT: {tname} — {g['name']} guruhi davomatini OLMADI!\n"
                       f"Dars vaqti: {t}, shu kun ({today}) uchun 3 soatdan ko'p o'tdi, "
                       f"davomat hali ham kiritilmagan.")
                for u in await db.fetchall("SELECT tg_id FROM users WHERE role IN ('admin','director')"):
                    try:
                        await bot.send_message(u["tg_id"], text)
                    except Exception:
                        pass


CHECKIN_REMIND_BEFORE_MIN = 10  # dars boshlanishidan necha daqiqa oldin "Men keldim" eslatmasi
CHECKIN_LATE_AFTER_MIN = 10     # dars boshlangandan necha daqiqa o'tib ham checkin bo'lmasa direktorga xabar
CHECKIN_ABSENT_AFTER_MIN = 60   # shuncha daqiqa o'tib ham checkin bo'lmasa - davomat hisobotida "kelmagan" deb yoziladi


async def check_teacher_checkin_reminders(bot: Bot, db):
    """'O'zi davomat olish' yoqilgan o'qituvchilarga: (1) dars boshlanishidan
    CHECKIN_REMIND_BEFORE_MIN daqiqa oldin "📍 Men keldim" qilishni eslatadi, (2) dars
    boshlangandan CHECKIN_LATE_AFTER_MIN daqiqa o'tib ham checkin qilinmagan bo'lsa,
    admin/direktorga o'sha o'qituvchi darsga necha daqiqa kechikkani haqida xabar yuboradi,
    (3) CHECKIN_ABSENT_AFTER_MIN daqiqa o'tib ham checkin bo'lmasa, xodimlar davomati
    hisobotida shu kun uchun "kelmagan" deb belgilanadi."""
    now = D.now_local()
    today = now.date().isoformat()
    weekday = str(now.isoweekday())
    rows = await db.fetchall(
        "SELECT g.id, g.name, g.teacher_id, g.lesson_days, g.lesson_time, u.full_name tname "
        "FROM groups g JOIN teachers t ON t.tg_id=g.teacher_id "
        "LEFT JOIN users u ON u.tg_id=g.teacher_id "
        "WHERE t.ref_photo IS NOT NULL AND g.archived=0 AND g.lesson_days<>'' AND g.lesson_time<>'' "
        "AND g.teacher_id IS NOT NULL")
    for g in rows:
        t = D.lesson_time_for_day(g["lesson_days"], g["lesson_time"], weekday)
        if not t:
            continue
        try:
            hh, mm = map(int, t.split(":"))
        except ValueError:
            continue
        start = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        until_start = (start - now).total_seconds() / 60
        late = -until_start
        done = await db.fetchone(
            "SELECT 1 FROM teacher_checkins WHERE teacher_id=? AND day=? AND status<>'absent'",
            (g["teacher_id"], today))
        if done:
            continue
        if 0 <= until_start <= CHECKIN_REMIND_BEFORE_MIN:
            key = f"ckinrem-{g['id']}-{today}"
            if not await db.fetchone("SELECT 1 FROM notices WHERE key=?", (key,)):
                await db.execute("INSERT OR IGNORE INTO notices(key) VALUES(?)", (key,))
                try:
                    await bot.send_message(g["teacher_id"], f"⏰ {g['name']} darsi {int(until_start)} "
                                           f"daqiqadan keyin ({t}) boshlanadi. Hozirdan boshlab "
                                           "Face ID ochiq - iltimos, avval \"📍 Men keldim\" tugmasini "
                                           "bosib, joylashuvingizni va yuzingizni (selfi) yuboring. "
                                           f"{t} dan {CHECKIN_LATE_AFTER_MIN} daqiqadan ko'p kech qolsangiz, "
                                           "kechikkan deb hisoblanadi.")
                except Exception:
                    log.warning("Checkin eslatmasi yuborilmadi: %s", g["teacher_id"])
        elif late >= CHECKIN_ABSENT_AFTER_MIN:
            await db.execute(
                "INSERT OR IGNORE INTO teacher_checkins(teacher_id, group_id, day, status) VALUES(?,?,?,'absent')",
                (g["teacher_id"], g["id"], today))
        elif late >= CHECKIN_LATE_AFTER_MIN:
            key = f"ckinlate-{g['id']}-{today}"
            if not await db.fetchone("SELECT 1 FROM notices WHERE key=?", (key,)):
                await db.execute("INSERT OR IGNORE INTO notices(key) VALUES(?)", (key,))
                tname = g["tname"] or "Noma'lum o'qituvchi"
                text = (f"🚨 {tname} — {g['name']} darsiga {int(late)} daqiqa kechikdi "
                       f"(dars vaqti: {t}, hali \"Men keldim\" qilmagan).")
                for u in await db.fetchall("SELECT tg_id FROM users WHERE role IN ('admin','director')"):
                    try:
                        await bot.send_message(u["tg_id"], text)
                    except Exception:
                        pass


DAILY_CHECKIN_PDF_HOUR = 20  # kun oxirida Face ID davomat hisoboti shu soatda (bir marta) yuboriladi


def _checkin_color(lesson_time, arrived, now):
    """Dars vaqti va filialga kelgan vaqtga qarab (rang, yozuv)."""
    start = None
    try:
        hh, mm = map(int, (lesson_time or "").split(":"))
        start = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except ValueError:
        pass
    if arrived is None:
        if start and now < start + timedelta(minutes=CHECKIN_LATE_AFTER_MIN):
            return "gray", "Dars vaqti kelmagan"
        return "red", "Kelmadi"
    if start is None:
        return "green", "Keldi (dars vaqti yo'q)"
    delay = (arrived - start).total_seconds() / 60
    if delay <= 0:
        return "green", "O'z vaqtida"
    if delay <= CHECKIN_LATE_AFTER_MIN:
        return "yellow", "10 daqiqagacha"
    return "red", "Kech qoldi"


async def send_daily_checkin_pdf(bot: Bot, db):
    """Har kuni soat DAILY_CHECKIN_PDF_HOUR'da (bir marta), har bir filial uchun alohida PDF:
    namuna rasmi yuklangan (Face ID yoqilgan) xodimlarning bugungi Face ID orqali davomati -
    har bir qatorda qachon o'tgani (aniq vaqti) va shunga yarasha fon rangi bilan: yashil
    (dars boshlanishiga qadar), sariq (dars boshlanganidan keyin 10 daqiqagacha), qizil
    (10 daqiqadan ko'p kech qolgan yoki umuman kelmagan)."""
    now = D.now_local()
    if now.hour < DAILY_CHECKIN_PDF_HOUR:
        return
    today = now.date()
    today_iso = today.isoformat()
    weekday = str(today.isoweekday())
    # Kuniga bitta Face ID shu filialdagi hamma darslar uchun yetarli, shuning uchun har bir
    # o'qituvchining filialga birinchi kelgan vaqti olinadi (qaysi guruhdan o'tganidan qat'i nazar).
    arrivals, anywhere = {}, set()
    for c in await db.fetchall(
            "SELECT tc.teacher_id tid, g.branch_id bid, MIN(tc.created_at) first_at FROM teacher_checkins tc "
            "JOIN groups g ON g.id=tc.group_id WHERE tc.day=? AND tc.status<>'absent' "
            "GROUP BY tc.teacher_id, g.branch_id", (today_iso,)):
        arrivals[(c["tid"], c["bid"])] = D.utc_str_to_local(c["first_at"])
        anywhere.add(c["tid"])
    for br in await db.fetchall("SELECT id, name FROM branches"):
        key = f"dailycheckin-{br['id']}-{today_iso}"
        if await db.fetchone("SELECT 1 FROM notices WHERE key=?", (key,)):
            continue
        rows = await db.fetchall(
            "SELECT g.name gname, g.lesson_days, g.lesson_time, g.teacher_id tid, u.full_name tname "
            "FROM groups g JOIN teachers t ON t.tg_id=g.teacher_id "
            "JOIN users u ON u.tg_id=t.tg_id "
            "WHERE t.ref_photo IS NOT NULL AND g.archived=0 AND g.branch_id=?", (br["id"],))
        out = []
        for r in rows:
            if not D.lesson_day_ok(r["lesson_days"], today):
                continue
            lt = D.lesson_time_for_day(r["lesson_days"], r["lesson_time"], weekday)
            arrived = arrivals.get((r["tid"], br["id"]))
            # Dars kunlari kiritilmagan guruhda bugun dars bormi, noma'lum - "Kelmadi" deb bo'lmaydi.
            color, label = _checkin_color(lt, arrived, now) if r["lesson_days"] else ("gray", "Jadval kiritilmagan")
            if label == "Kelmadi" and r["tid"] in anywhere:
                label = "Boshqa filialda o'tgan"
            out.append({"teacher": r["tname"] or "Noma'lum", "group": r["gname"], "lesson_time": lt,
                       "time": arrived.strftime("%H:%M") if arrived else None, "color": color, "label": label})
        out.sort(key=lambda x: (x["teacher"], (x["lesson_time"] or "99:99").zfill(5)))
        await db.execute("INSERT OR IGNORE INTO notices(key) VALUES(?)", (key,))
        if not out:
            continue
        pdf = staff_checkin_pdf(br["name"], f"{today:%d.%m.%Y}", out)
        caption = f"📋 Face ID davomati · {br['name']} · {today:%d.%m.%Y}"
        for tg_id in await D.branch_staff_tg_ids(db, br["id"]):
            try:
                await bot.send_document(tg_id, BufferedInputFile(pdf, f"faceid_{br['id']}_{today_iso}.pdf"),
                                        caption=caption)
            except Exception:
                log.warning("Face ID hisobot PDF yuborilmadi: %s", tg_id)


async def check_stale_leads(bot: Bot, db):
    """D.LEAD_STALE_DAYS kundan beri hali qaror qilinmagan lidlar haqida har kuni (bir marta)
    admin va direktorga eslatma - qaror qilinmaguncha har kuni qayta yuboriladi."""
    now = local_now()
    if now.hour < REMINDER_HOUR:
        return
    today = now.date().isoformat()
    key = f"leadrem-{today}"
    if await db.fetchone("SELECT 1 FROM notices WHERE key=?", (key,)):
        return
    rows = await D.stale_leads(db)
    if not rows:
        return
    await db.execute("INSERT OR IGNORE INTO notices(key) VALUES(?)", (key,))
    lines = [f"🧲 {len(rows)} ta lid {D.LEAD_STALE_DAYS}+ kundan beri qaror kutmoqda:"]
    for r in rows:
        name = f"{r['last_name']} {r['first_name']}".strip()
        lines.append(f"- {name}{with_phone(r)} - {D.LEAD_STATUS_LABELS[r['status']]}")
    text = "\n".join(lines)
    for u in await db.fetchall("SELECT tg_id FROM users WHERE role IN ('admin','director')"):
        try:
            await bot.send_message(u["tg_id"], text)
        except Exception:
            log.warning("Lid eslatmasi yuborilmadi: %s", u["tg_id"])


async def check_trial_today(bot: Bot, db):
    """Bugun sinov darsi rejalashtirilgan lidlar haqida ertalab bir marta admin/direktorga eslatma."""
    now = local_now()
    if now.hour < REMINDER_HOUR:
        return
    today = now.date().isoformat()
    key = f"trialrem-{today}"
    if await db.fetchone("SELECT 1 FROM notices WHERE key=?", (key,)):
        return
    rows = await D.leads_trial_today(db)
    if not rows:
        return
    await db.execute("INSERT OR IGNORE INTO notices(key) VALUES(?)", (key,))
    lines = [f"🎓 Bugun {len(rows)} ta lidning sinov darsi bor:"]
    for r in rows:
        name = f"{r['last_name']} {r['first_name']}".strip()
        lines.append(f"- {name}{with_phone(r)}")
    text = "\n".join(lines)
    for u in await db.fetchall("SELECT tg_id FROM users WHERE role IN ('admin','director')"):
        try:
            await bot.send_message(u["tg_id"], text)
        except Exception:
            log.warning("Sinov darsi eslatmasi yuborilmadi: %s", u["tg_id"])


async def scheduler(bot: Bot, db):
    while True:
        for job in (send_month_end_notice, check_attendance_reminders, check_teacher_checkin_reminders,
                   send_daily_checkin_pdf, check_stale_leads, check_trial_today, remind_unread):
            try:
                await job(bot, db)
            except Exception:
                log.exception("Rejali ishda xato: %s", job.__name__)
        await asyncio.sleep(60)  # davomat eslatmasi 3 daqiqada qaytarilishi uchun ingichka tekshiruv kerak


# ---------------- Qidirish (ism / familiya / telefon) ----------------
class Search(StatesGroup):
    query = State()


@router.message(F.text == "🔎 Qidirish", ANYONE)
async def sr_start(m: Message, state: FSMContext):
    await state.set_state(Search.query)
    await m.answer("Ism, familiya yoki telefon raqamning bir qismini yozing:")


@router.message(Search.query)
async def sr_do(m: Message, db, state: FSMContext):
    q = (m.text or "").strip().casefold()
    if len(q) < 2:
        return await m.answer("Kamida 2 ta belgi yozing.")
    uid = m.from_user.id
    sql = ("SELECT s.*, g.name AS gname FROM students s JOIN groups g ON g.id=s.group_id "
           "WHERE s.hidden=0")
    args = ()
    if await D.get_role(db, uid) == "teacher":
        sql += " AND g.teacher_id=?"
        args = (await D.effective_teacher_id(db, uid),)
    paid_ids = {r["student_id"] for r in await db.fetchall(
        "SELECT DISTINCT student_id FROM payments WHERE month=?", (D.current_month(),))}
    paid_ids |= {s["id"] for s in await db.fetchall("SELECT id FROM students WHERE is_registry=1 AND hidden=0")}
    q_digits = "".join(ch for ch in q if ch.isdigit())
    found = []
    for s in await db.fetchall(sql, args):
        names = f"{s['first_name']} {s['last_name']} {s['last_name']} {s['first_name']}".casefold()
        if q in names or (len(q_digits) >= 3 and q_digits in "".join(ch for ch in s["phone"] if ch.isdigit())):
            found.append(s)
    await state.clear()
    if not found:
        return await m.answer("Hech narsa topilmadi.")
    lines = [f"🔎 Topildi: {len(found)} ta" + (" (dastlabki 20 tasi)" if len(found) > 20 else "")]
    for s in found[:20]:
        mark = ("🏛 reyestr" if s["is_registry"] else "❄️ muzlatilgan" if s["frozen"] else
                ("✅" if s["id"] in paid_ids else "❌ qarzdor"))
        lines.append(f"• {s['last_name']} {s['first_name']} | {s['grade']}-sinf | {s['gname']} | "
                     f"{mark}{with_phone(s)}")
    await m.answer("\n".join(lines))


# ---------------- Excel eksport ----------------
@router.message(F.text == "📥 Excel", STAFF)
async def xl_start(m: Message):
    kb_ = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Qarzdorlar (joriy oy)", callback_data="xl:debt")],
        [InlineKeyboardButton(text="👥 Barcha o'quvchilar", callback_data="xl:stud")],
        [InlineKeyboardButton(text="📅 Oylik hisobot", callback_data="xl:rep")]])
    await m.answer("Qaysi ma'lumotni yuklab olasiz?", reply_markup=kb_)


def _sheet(wb, title, header, rows, first=False):
    ws = wb.active if first else wb.create_sheet()
    ws.title = title
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append(r)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = min(
            40, max(len(str(c.value or "")) for c in col) + 2)
    return ws


async def _students_rows(db, month, only_debtors, branch_id=None):
    """Qarzdorlar ro'yxati (only_debtors) - hozirgi ro'yxatdagi o'quvchilar bo'yicha (joriy holat).
    To'liq ro'yxat/hisobot (only_debtors=False) - shu oyda to'lov qilgan, lekin keyinroq
    guruhdan/ro'yxatdan chiqarilgan o'quvchilar ham to'lovlar jadvalidan qo'shib chiqiladi,
    shunda o'tgan oy hisobotida ularning to'lovi yo'qolib qolmaydi. branch_id berilsa, faqat
    shu filialdagi guruhlar (masalan filialga biriktirilgan admin uchun)."""
    rows = []
    sql = "SELECT * FROM groups"
    args = ()
    if branch_id:
        sql += " WHERE branch_id=?"
        args = (branch_id,)
    sql += " ORDER BY name"
    for g in await db.fetchall(sql, args):
        studs = await D.group_students(db, g["id"], month)
        seen = {s["id"] for s in studs}
        for s in studs:
            if only_debtors and s["paid"]:
                continue
            status = ("Reyestr" if s["is_registry"] else "Muzlatilgan" if s["frozen"] else
                      ("To'lagan" if s["paid"] else "Qarzdor"))
            rows.append([g["name"], s["last_name"], s["first_name"], s["grade"], s["phone"],
                         status, s["paid_sum"]])
        if only_debtors:
            continue
        for pr in await D.group_payment_rows(db, g["id"], month):
            if pr["student_id"] in seen:
                continue
            sr = await db.fetchone("SELECT first_name, last_name, grade, phone FROM students WHERE id=?",
                                   (pr["student_id"],))
            rows.append([g["name"], sr["last_name"] if sr else "(o'chirilgan)", sr["first_name"] if sr else "",
                         sr["grade"] if sr else "", sr["phone"] if sr else "", "To'lagan", pr["paid_sum"]])
    return rows


async def _send_xlsx(c: CallbackQuery, wb, name):
    buf = io.BytesIO()
    wb.save(buf)
    await c.message.answer_document(BufferedInputFile(buf.getvalue(), name))
    await c.answer()


STUD_HEAD = ["Guruh", "Familiya", "Ism", "Sinf", "Telefon", "Holat", "To'langan summa"]


@router.callback_query(F.data.in_({"xl:debt", "xl:stud"}), STAFF)
async def xl_students(c: CallbackQuery, db):
    mo = D.current_month()
    debt = c.data == "xl:debt"
    scope = await D.admin_branch_scope(db, c.from_user.id, await D.get_role(db, c.from_user.id))
    wb = Workbook()
    _sheet(wb, "Qarzdorlar" if debt else "O'quvchilar", STUD_HEAD, await _students_rows(db, mo, debt, scope), True)
    await _send_xlsx(c, wb, f"{'qarzdorlar' if debt else 'oquvchilar'}_{mo}.xlsx")


@router.callback_query(F.data == "xl:rep", STAFF)
async def xl_rep_months(c: CallbackQuery):
    await c.message.answer("Qaysi oy?", reply_markup=months_markup("xr"))
    await c.answer()


@router.callback_query(F.data.startswith("xr:"), STAFF)
async def xl_report(c: CallbackQuery, db):
    mo = c.data[3:]
    scope = await D.admin_branch_scope(db, c.from_user.id, await D.get_role(db, c.from_user.id))
    wb = Workbook()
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
    await _send_xlsx(c, wb, f"hisobot_{mo}.xlsx")


# ---------------- Direktor statistikasi ----------------
def _pct(a, b):
    return f"{a * 100 / b:.0f}%" if b else "-"


@router.message(F.text == "📈 Statistika", DIRECTOR)
async def stats(m: Message, db):
    cur, prev = prev_months(2)
    income = {mo: (await db.fetchone("SELECT COALESCE(SUM(amount),0) t FROM payments WHERE month=?", (mo,)))["t"]
              for mo in (cur, prev)}
    # Ikki guruhda o'qiydigan o'quvchi bitta sanaladi; kamida bitta guruhi to'lanmagan bo'lsa - qarzdor.
    row = await db.fetchone(
        "SELECT COUNT(DISTINCT COALESCE(s.person_id,s.id)) n, "
        "COUNT(DISTINCT CASE WHEN s.is_registry=1 THEN COALESCE(s.person_id,s.id) END) reg, "
        "COUNT(DISTINCT CASE WHEN s.is_registry=0 AND s.frozen=0 AND NOT EXISTS(SELECT 1 FROM payments p "
        "WHERE p.student_id=s.id AND p.month=?) THEN COALESCE(s.person_id,s.id) END) debt "
        "FROM students s WHERE s.hidden=0", (cur,))
    n_students, n_reg, n_paid = row["n"], row["reg"], row["n"] - row["debt"]
    reg_total = await D.registry_total(db, cur)
    salaries = 0
    for t in await db.fetchall("SELECT tg_id FROM teachers"):
        salaries += (await D.teacher_salary(db, t["tg_id"], cur))[3]
    diff = income[cur] - income[prev]
    out = [f"📈 Statistika ({cur})", "",
           f"💵 Tushum: {money(income[cur])}",
           f"   O'tgan oy ({prev}): {money(income[prev])} ({'+' if diff >= 0 else '-'}{money(abs(diff))})",
           f"👨‍🏫 O'qituvchilar oyligi: {money(salaries)}",
           *([f"🏛 Reyestr (davlat to'lovi): {money(reg_total)}"] if reg_total else []),
           f"🏦 Qolgan (tushum + reyestr - oylik): {money(income[cur] + reg_total - salaries)}", "",
           f"👥 O'quvchilar: {n_students} ta" + (f" (shundan reyestr: {n_reg})" if n_reg else ""),
           f"✅ To'laganlar: {n_paid} ({_pct(n_paid, n_students)})",
           f"❌ Qarzdorlar: {n_students - n_paid} ({_pct(n_students - n_paid, n_students)})", ""]
    att = await db.fetchone("SELECT COALESCE(SUM(present),0) p, COUNT(*) n FROM attendance WHERE day LIKE ?",
                            (cur + "-%",))
    out.append(f"📋 Davomat (shu oy): kelish {_pct(att['p'], att['n'])}" if att["n"]
               else "📋 Davomat: shu oy hali olinmagan")
    out += ["", "Guruhlar:"]
    for g in await db.fetchall("SELECT * FROM groups ORDER BY name"):
        studs = await D.group_students(db, g["id"], cur)
        debt = sum(1 for s in studs if not s["paid"])
        ga = await db.fetchone("SELECT COALESCE(SUM(present),0) p, COUNT(*) n FROM attendance "
                               "WHERE group_id=? AND day LIKE ?", (g["id"], cur + "-%"))
        out.append(f"• {g['name']}: {money(await D.group_income(db, g['id'], cur))} | "
                   f"o'quvchi {len(studs)}, qarzdor {debt} | davomat {_pct(ga['p'], ga['n'])}")
    await m.answer("\n".join(out))


# ---------------- Adminni o'chirish (faqat direktor) ----------------
@router.message(F.text == "🗑 Adminni o'chirish", DIRECTOR)
async def xa_start(m: Message, db):
    admins = await db.fetchall("SELECT tg_id, full_name FROM users WHERE role='admin' ORDER BY full_name")
    if not admins:
        return await m.answer("Adminlar yo'q.")
    b = InlineKeyboardBuilder()
    for a in admins:
        b.button(text=f"{a['full_name']} ({a['tg_id']})", callback_data=f"xa:{a['tg_id']}")
    b.adjust(1)
    await m.answer("Qaysi admin o'chirilsin?", reply_markup=b.as_markup())


@router.callback_query(F.data.startswith("xa:"), DIRECTOR)
async def xa_ask(c: CallbackQuery, db):
    a = await db.fetchone("SELECT * FROM users WHERE tg_id=? AND role='admin'", (int(c.data[3:]),))
    if not a:
        return await c.answer("Topilmadi", show_alert=True)
    await c.message.answer(f"⚠️ Admin {a['full_name']} o'chirilsinmi? Botdan foydalanish huquqi olinadi.",
                           reply_markup=confirm_kb(f"xay:{a['tg_id']}"))
    await c.answer()


@router.callback_query(F.data.startswith("xay:"), DIRECTOR)
async def xa_do(c: CallbackQuery, db):
    a = await db.fetchone("SELECT * FROM users WHERE tg_id=? AND role='admin'", (int(c.data[4:]),))
    if not a:
        return await c.answer("Topilmadi", show_alert=True)
    await db.execute("DELETE FROM users WHERE tg_id=? AND role='admin'", (a["tg_id"],))
    await c.message.edit_text(f"🗑 Admin {a['full_name']} o'chirildi.")
    await c.answer()


# ---------------- Reyestr belgilash (admin, direktor) ----------------
@router.message(F.text == "🏛 Reyestr belgilash", STAFF)
async def rx_start(m: Message, db):
    mk = await group_picker(db, "rxg")
    await m.answer("Qaysi guruh?", reply_markup=mk) if mk else await m.answer("Guruhlar yo'q.")


@router.callback_query(F.data.startswith("rxg:"), STAFF)
async def rx_group(c: CallbackQuery, db):
    mk, n = await student_pager(db, int(c.data[4:]), 0, "rxs")
    await c.message.answer("O'quvchini bosing - reyestr / oddiy holati almashadi (🏛 - reyestr):"
                           if n else "Guruhda o'quvchi yo'q.", reply_markup=mk)
    await c.answer()


@router.callback_query(F.data.startswith("rxs:"), STAFF)
async def rx_toggle(c: CallbackQuery, db):
    s = await db.fetchone("SELECT s.*, g.branch_id FROM students s JOIN groups g ON g.id=s.group_id WHERE s.id=?",
                          (int(c.data[4:]),))
    if not s:
        return await c.answer("Topilmadi", show_alert=True)
    if s["is_registry"]:
        await db.execute("UPDATE students SET is_registry=0, hidden=0 WHERE id=?", (s["id"],))
        txt = "oddiy o'quvchi qilindi"
    else:
        hidden = 1 if await D.registry_hidden_for_branch(db, s["branch_id"]) else 0
        await db.execute("UPDATE students SET is_registry=1, hidden=? WHERE id=?", (hidden, s["id"]))
        txt = "reyestr qilindi" + (" (hozir yashirin)" if hidden else "")
    await c.message.answer(f"✅ {s['last_name']} {s['first_name']} {txt}.")
    await c.answer()


# ---------------- Reyestr o'quvchilarni yashirish / ochish (faqat direktor, filial bo'yicha alohida) ----------------
async def _reg_panel(db):
    branches = await D.registry_branch_stats(db)
    text = "🏛 Reyestr o'quvchilar (har bir filial o'z yashirin rejimiga ega):\n\n"
    kb_rows = []
    for b in branches:
        mode_txt = "YOQILGAN" if b["hidden_mode"] else "o'chirilgan"
        text += (f"{'🏳' if b['branch_id'] is None else '🏢'} {b['branch_name']}: {b['total']} ta "
                f"(ochiq {b['total'] - b['hidden_count']}, yashirin {b['hidden_count']}) - yashirin rejim: {mode_txt}\n")
        bid_s = str(b["branch_id"]) if b["branch_id"] is not None else "none"
        kb_rows.append([InlineKeyboardButton(text=f"🙈 {b['branch_name']}: yashirish", callback_data=f"rh:hide:{bid_s}"),
                        InlineKeyboardButton(text=f"👁 {b['branch_name']}: ochish", callback_data=f"rh:show:{bid_s}")])
    text += ("\nYashirin o'quvchilar ro'yxatlarda, davomatda, qarzdorlarda va hisobda ko'rinmaydi va hisoblanmaydi. "
            "Ochilgan kundan boshlab davomatga kiradi va hisoblanadi.")
    kb_rows.append([InlineKeyboardButton(text="📋 Yashirinlar ro'yxati", callback_data="rh:list")])
    return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)


@router.message(F.text == "👁 Reyestr yashirish/ochish", DIRECTOR)
async def rh_start(m: Message, db):
    text, kb_ = await _reg_panel(db)
    await m.answer(text, reply_markup=kb_)


@router.callback_query(F.data.startswith("rh:hide:") | F.data.startswith("rh:show:"), DIRECTOR)
async def rh_toggle(c: CallbackQuery, db):
    _, mode, bid_s = c.data.split(":")
    hide = mode == "hide"
    branch_id = None if bid_s == "none" else int(bid_s)
    await D.set_registry_hidden_branch(db, branch_id, hide)
    text, kb_ = await _reg_panel(db)
    await c.message.edit_text(("🙈 Yashirildi.\n\n" if hide else "👁 Ochildi.\n\n") + text, reply_markup=kb_)
    await c.answer()


@router.callback_query(F.data == "rh:list", DIRECTOR)
async def rh_list(c: CallbackQuery, db):
    rows = await db.fetchall("SELECT s.*, g.name AS gname FROM students s JOIN groups g ON g.id=s.group_id "
                             "WHERE s.is_registry=1 AND s.hidden=1 ORDER BY g.name, s.last_name")
    text = "Yashirin reyestr o'quvchilar yo'q." if not rows else "🙈 Yashirin reyestr o'quvchilar:\n" + "\n".join(
        f"{i}. {r['last_name']} {r['first_name']} ({r['grade']}-sinf) | {r['gname']}{with_phone(r)}"
        for i, r in enumerate(rows, 1))
    for i in range(0, len(text), 4000):
        await c.message.answer(text[i:i + 4000])
    await c.answer()


# ---------------- O'qituvchi ma'lumotlarini tahrirlash (faqat direktor) ----------------
class EditTeacher(StatesGroup):
    name = State(); value = State(); reg = State(); lowpay = State(); regbranch = State()


async def _teacher_card(db, tid):
    t = await db.fetchone("SELECT u.full_name, t.* FROM users u JOIN teachers t ON t.tg_id=u.tg_id "
                          "WHERE u.tg_id=?", (tid,))
    if not t:
        return None, None
    how = (f"{t['pay_value']:g}% (to'lovdan)" if t["pay_type"] == "percent" else
           f"{money(t['pay_value'])} / oy (aniq oylik)" if t["pay_type"] == "fixed" else
           f"{money(t['pay_value'])} / o'quvchi ({money(t['pay_value'] * D.LOW_PAY_MULT)} gacha to'lasa to'lovning "
           f"{t['low_pay_percent']}%)")
    branches = await D.teacher_registry_branches(db, tid)
    text = (f"👨‍🏫 {t['full_name']} (ID {tid})\n💼 Oylik: {how}\n"
            f"🏛 Reyestr, bitta dars (umumiy/standart): {money(t['registry_rate']) if t['registry_rate'] else 'kiritilmagan'}")
    if branches:
        text += "\n\nFilial bo'yicha alohida narxlar (agar belgilangan bo'lsa, umumiy narx o'rniga shu qo'llanadi):\n"
        text += "\n".join(f"🏢 {b['name']}: {money(b['rate']) if b['rate'] else '0 (pul olmaydi)'}" for b in branches)
    kb_rows = [
        [InlineKeyboardButton(text="👤 Ismni o'zgartirish", callback_data=f"etn:{tid}")],
        [InlineKeyboardButton(text="💼 Oylik turi / qiymati", callback_data=f"etp:{tid}")],
        [InlineKeyboardButton(text="🏛 Reyestr dars narxi (umumiy)", callback_data=f"etr:{tid}")]]
    for b in branches:
        kb_rows.append([InlineKeyboardButton(text=f"🏢 {b['name']} uchun reyestr narxi",
                                             callback_data=f"etrb:{tid}:{b['id']}")])
    if t["pay_type"] == "per_student":
        kb_rows.append([InlineKeyboardButton(text="📉 Kam to'laganda olinadigan foiz", callback_data=f"etlp:{tid}")])
    kb_ = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    return text, kb_


@router.message(F.text == "✏️ O'qituvchini tahrirlash", DIRECTOR)
async def et_start(m: Message, db):
    ts = await db.fetchall("SELECT u.tg_id, u.full_name FROM users u JOIN teachers t ON t.tg_id=u.tg_id "
                           "ORDER BY u.full_name")
    if not ts:
        return await m.answer("O'qituvchilar yo'q.")
    b = InlineKeyboardBuilder()
    for t in ts:
        b.button(text=t["full_name"], callback_data=f"et:{t['tg_id']}")
    b.adjust(1)
    await m.answer("Qaysi o'qituvchi?", reply_markup=b.as_markup())


@router.callback_query(F.data.startswith("et:"), DIRECTOR)
async def et_pick(c: CallbackQuery, db):
    text, kb_ = await _teacher_card(db, int(c.data[3:]))
    if not text:
        return await c.answer("Topilmadi", show_alert=True)
    await c.message.answer(text, reply_markup=kb_)
    await c.answer()


@router.callback_query(F.data.startswith("etn:"), DIRECTOR)
async def et_name(c: CallbackQuery, state: FSMContext):
    await state.set_state(EditTeacher.name)
    await state.update_data(tid=int(c.data[4:]))
    await c.message.answer("Yangi ism familiya:")
    await c.answer()


@router.message(EditTeacher.name)
async def et_name_save(m: Message, db, state: FSMContext):
    name = (m.text or "").strip()
    if len(name) < 2:
        return await m.answer("Ism familiyani yozing.")
    tid = (await state.get_data())["tid"]
    await db.execute("UPDATE users SET full_name=? WHERE tg_id=?", (name, tid))
    await state.clear()
    text, kb_ = await _teacher_card(db, tid)
    await m.answer("✅ Saqlandi.\n" + text, reply_markup=kb_)


@router.callback_query(F.data.startswith("etp:"), DIRECTOR)
async def et_pay(c: CallbackQuery):
    tid = c.data[4:]
    await c.message.answer("Oylik turi:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Foiz (%)", callback_data=f"etpt:{tid}:percent"),
        InlineKeyboardButton(text="O'quvchi boshiga", callback_data=f"etpt:{tid}:per_student")],
        [InlineKeyboardButton(text="Aniq oylik", callback_data=f"etpt:{tid}:fixed")]]))
    await c.answer()


@router.callback_query(F.data.startswith("etpt:"), DIRECTOR)
async def et_pay_type(c: CallbackQuery, state: FSMContext):
    _, tid, pt = c.data.split(":")
    await state.set_state(EditTeacher.value)
    await state.update_data(tid=int(tid), pay_type=pt)
    if pt == "percent":
        prompt = "Foiz (masalan 40):"
    elif pt == "fixed":
        prompt = "Har oylik aniq summa (so'm), masalan 1500000:"
    else:
        prompt = "Bir o'quvchi uchun summa (so'm), masalan 200000:"
    await c.message.answer(prompt)
    await c.answer()


@router.message(EditTeacher.value)
async def et_pay_save(m: Message, db, state: FSMContext):
    try:
        v = float((m.text or "").replace(" ", "").replace(",", "."))
        assert v > 0
    except Exception:
        return await m.answer("Musbat son kiriting.")
    d = await state.get_data()
    await db.execute("UPDATE teachers SET pay_type=?, pay_value=? WHERE tg_id=?", (d["pay_type"], v, d["tid"]))
    await state.clear()
    text, kb_ = await _teacher_card(db, d["tid"])
    await m.answer("✅ Saqlandi. Oylik hisobi (o'tgan oylar ham) yangi shartga ko'ra qayta hisoblanadi.\n" + text,
                   reply_markup=kb_)


@router.callback_query(F.data.startswith("etr:"), DIRECTOR)
async def et_reg(c: CallbackQuery, state: FSMContext):
    await state.set_state(EditTeacher.reg)
    await state.update_data(tid=int(c.data[4:]))
    await c.message.answer("Reyestr o'quvchi bitta darsga kelganda o'qituvchi oladigan summa (so'm). "
                           "Yo'q bo'lsa 0:")
    await c.answer()


@router.message(EditTeacher.reg)
async def et_reg_save(m: Message, db, state: FSMContext):
    try:
        v = int((m.text or "").replace(" ", ""))
        assert v >= 0
    except Exception:
        return await m.answer("0 yoki musbat butun son kiriting.")
    tid = (await state.get_data())["tid"]
    await db.execute("UPDATE teachers SET registry_rate=? WHERE tg_id=?", (v, tid))
    await state.clear()
    text, kb_ = await _teacher_card(db, tid)
    await m.answer("✅ Saqlandi. Yangi narx faqat keyingi darslarga ta'sir qiladi.\n" + text, reply_markup=kb_)


@router.callback_query(F.data.startswith("etrb:"), DIRECTOR)
async def et_regbranch(c: CallbackQuery, db, state: FSMContext):
    _, tid, bid = c.data.split(":")
    b = await db.fetchone("SELECT name FROM branches WHERE id=?", (bid,))
    if not b:
        return await c.answer("Topilmadi", show_alert=True)
    await state.set_state(EditTeacher.regbranch)
    await state.update_data(tid=int(tid), branch_id=int(bid))
    await c.message.answer(f"🏢 {b['name']} filialida reyestr o'quvchi bitta darsga kelganda o'qituvchi "
                           f"oladigan summa (so'm). Bu filialdan pul olmasin desangiz, 0 kiriting:")
    await c.answer()


@router.message(EditTeacher.regbranch)
async def et_regbranch_save(m: Message, db, state: FSMContext):
    try:
        v = int((m.text or "").replace(" ", ""))
        assert v >= 0
    except Exception:
        return await m.answer("0 yoki musbat butun son kiriting.")
    d = await state.get_data()
    await db.execute("INSERT INTO teacher_branch_registry(teacher_id,branch_id,rate) VALUES(?,?,?) "
                     "ON CONFLICT(teacher_id,branch_id) DO UPDATE SET rate=excluded.rate",
                     (d["tid"], d["branch_id"], v))
    await state.clear()
    text, kb_ = await _teacher_card(db, d["tid"])
    await m.answer("✅ Saqlandi. Yangi narx faqat keyingi darslarga ta'sir qiladi.\n" + text, reply_markup=kb_)


@router.callback_query(F.data.startswith("etlp:"), DIRECTOR)
async def et_lowpay(c: CallbackQuery, state: FSMContext):
    await state.set_state(EditTeacher.lowpay)
    await state.update_data(tid=int(c.data[5:]))
    await c.message.answer(f"O'quvchi stavkaning {D.LOW_PAY_MULT} baravaridan kam to'lasa, o'qituvchi "
                           f"to'lovning necha foizini oladi (odatda {D.LOW_PAY_PERCENT}):")
    await c.answer()


@router.message(EditTeacher.lowpay)
async def et_lowpay_save(m: Message, db, state: FSMContext):
    try:
        v = int((m.text or "").replace(" ", ""))
        assert 0 <= v <= 100
    except Exception:
        return await m.answer("0 dan 100 gacha butun son kiriting.")
    tid = (await state.get_data())["tid"]
    await db.execute("UPDATE teachers SET low_pay_percent=? WHERE tg_id=?", (v, tid))
    await state.clear()
    text, kb_ = await _teacher_card(db, tid)
    await m.answer("✅ Saqlandi. Oylik hisobi (o'tgan oylar ham) yangi shartga ko'ra qayta hisoblanadi.\n" + text,
                   reply_markup=kb_)


# ---------------- Excel / Word fayldan o'quvchilarni yuklash (bitta guruhga) ----------------
class Upload(StatesGroup):
    file = State()


UPLOAD_HELP = (
    "📤 Guruh: {name}\n\n"
    "Shu guruh o'quvchilari ro'yxatini Excel (.xlsx) yoki Word (.docx) fayl qilib yuboring.\n\n"
    "Jadval ustunlari (sarlavhasi bilan):\n"
    "Familiya | Ism | Sinf | Telefon\n"
    "yoki bitta ustunda \"Familiya Ism\" ham bo'ladi. Sinf va telefon bo'lmasa ham mayli.\n"
    "Sarlavha yo'q bo'lsa, tartib shunday: Familiya, Ism, Sinf, Telefon.\n"
    "Word'da jadval yoki har qatorga bittadan: Valiyev Ali, 7, 901234567\n\n"
    "Hamma o'quvchilar oddiy (reyestrsiz) bo'lib qo'shiladi. Bekor qilish: /cancel")


@router.message(F.text == "📤 Fayldan yuklash", ANYONE)
async def up_start(m: Message, db):
    uid = m.from_user.id
    mk = await group_picker(db, "ugp", await _teacher_scope(db, uid))
    await m.answer("Qaysi guruhga yuklaymiz?", reply_markup=mk) if mk else await m.answer("Guruhlar yo'q.")


@router.callback_query(F.data.startswith("ugp:"))
async def up_group(c: CallbackQuery, db, state: FSMContext):
    gid = int(c.data[4:])
    if not await can_access_group(db, c.from_user.id, gid):
        return await c.answer("Bu sizning guruhingiz emas", show_alert=True)
    g = await db.fetchone("SELECT name FROM groups WHERE id=?", (gid,))
    await state.set_state(Upload.file)
    await state.update_data(group_id=gid)
    await c.message.answer(UPLOAD_HELP.format(name=g["name"]))
    await c.answer()


@router.message(Upload.file, ~F.document)
async def up_not_file(m: Message):
    await m.answer("Fayl yuboring (.xlsx yoki .docx) yoki /cancel.")


@router.message(Upload.file, F.document)
async def up_file(m: Message, db, state: FSMContext, bot: Bot):
    doc = m.document
    if (doc.file_size or 0) > 5 * 1024 * 1024:
        return await m.answer("Fayl juda katta (5 MB gacha).")
    gid = (await state.get_data())["group_id"]
    if not await can_access_group(db, m.from_user.id, gid):
        await state.clear()
        return await m.answer("Bu sizning guruhingiz emas.")
    buf = io.BytesIO()
    await bot.download(doc, destination=buf)
    try:
        students, errors = parse_file(doc.file_name or "", buf.getvalue())
    except ValueError as e:
        return await m.answer(f"❌ {e}")
    except Exception:
        log.exception("Fayl o'qilmadi")
        return await m.answer("❌ Faylni o'qib bo'lmadi. Boshqa nomli .xlsx yoki .docx qilib saqlab qayta yuboring.")
    if not students:
        return await m.answer("❌ Faylda o'quvchi topilmadi. Ustun sarlavhalarini tekshiring (Familiya, Ism, Sinf, Telefon).")

    existing = {(r["last_name"].casefold(), r["first_name"].casefold())
                for r in await db.fetchall("SELECT last_name, first_name FROM students WHERE group_id=?", (gid,))}
    u = await db.fetchone("SELECT full_name, role FROM users WHERE tg_id=?", (m.from_user.id,))
    uploader_name, uploader_role = (u["full_name"], u["role"]) if u else ("", "")
    joined_today = D.today_local().isoformat()
    stmts, dups, bad_phone, seen = [], [], [], set()
    for st in students:
        key = (st["last"].casefold(), st["first"].casefold())
        if key in existing or key in seen:
            dups.append(f"{st['last']} {st['first']}")
            continue
        seen.add(key)
        phone = normalize_phone(st["phone"]) if st["phone"] else ""
        if phone is None:
            bad_phone.append(f"{st['last']} {st['first']} ({st['phone']})")
            phone = ""
        stmts.append((
            "INSERT INTO students(first_name,last_name,grade,phone,group_id,joined_at,created_by_name,created_by_role) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (st["first"], st["last"], st["grade"] or "-", phone, gid, joined_today, uploader_name, uploader_role)))
    for i in range(0, len(stmts), 300):
        await db.batch(stmts[i:i + 300])
    await state.clear()

    g = await db.fetchone("SELECT name FROM groups WHERE id=?", (gid,))
    out = [f"✅ {g['name']} guruhiga {len(stmts)} ta o'quvchi qo'shildi."]
    if dups:
        out.append(f"⏭ {len(dups)} ta takror (guruhda bor) o'tkazib yuborildi.")
    if errors:
        out.append(f"⚠️ {len(errors)} ta qator o'qilmadi:")
        out += [f"  • {line}-qator: {why}" for line, why in errors[:15]]
    if bad_phone:
        out.append(f"📞 {len(bad_phone)} ta telefon noto'g'ri (raqamsiz qo'shildi):")
        out += [f"  • {x}" for x in bad_phone[:15]]
    text = "\n".join(out)
    await m.answer(text[:4000])


# ---------------- Dars jadvali (admin, direktor) ----------------
class Schedule(StatesGroup):
    time = State()


WD_NAMES = [("1", "Du"), ("2", "Se"), ("3", "Ch"), ("4", "Pa"), ("5", "Ju"), ("6", "Sh"), ("7", "Ya")]
WD_LABELS = dict(WD_NAMES)


async def _schedule_card(db, gid):
    g = await db.fetchone("SELECT * FROM groups WHERE id=?", (gid,))
    days = set((g["lesson_days"] or "").split(","))
    per_day = D.parse_lesson_time_map(g["lesson_time"])
    b = InlineKeyboardBuilder()
    for n, name in WD_NAMES:
        b.button(text=("✅ " if n in days else "") + name, callback_data=f"sd:{gid}:{n}")
    b.adjust(4)
    for n, name in WD_NAMES:
        if n in days:
            t = per_day.get(n) or (g["lesson_time"] if not per_day else None) or "kiritilmagan"
            b.row(InlineKeyboardButton(text=f"⏰ {name}: {t}", callback_data=f"sdt:{gid}:{n}"))
    text = (f"🗓 <b>{g['name']}</b> dars jadvali\nKunlarni bosib belgilang, so'ng har bir kun uchun "
            "alohida vaqt kiriting (kunlar vaqti har xil bo'lsa ham bo'ladi).\n"
            "Shunda dars vaqtidan keyin davomat olinmasa, o'qituvchiga eslatma boradi.")
    return text, b.as_markup()


@router.message(F.text == "🗓 Dars jadvali", STAFF)
async def sch_start(m: Message, db):
    mk = await group_picker(db, "sch")
    await m.answer("Qaysi guruh?", reply_markup=mk) if mk else await m.answer("Guruhlar yo'q.")


@router.callback_query(F.data.startswith("sch:"), STAFF)
async def sch_group(c: CallbackQuery, db):
    text, mk = await _schedule_card(db, int(c.data[4:]))
    await c.message.answer(text, reply_markup=mk, parse_mode="HTML")
    await c.answer()


@router.callback_query(F.data.startswith("sd:"), STAFF)
async def sch_toggle(c: CallbackQuery, db):
    _, gid, n = c.data.split(":")
    g = await db.fetchone("SELECT lesson_days, lesson_time FROM groups WHERE id=?", (int(gid),))
    days = {d for d in (g["lesson_days"] or "").split(",") if d}
    per_day = D.parse_lesson_time_map(g["lesson_time"])
    if n in days:
        days.discard(n)
        per_day.pop(n, None)
    else:
        days.add(n)
    new_time = ",".join(f"{d}={t}" for d, t in sorted(per_day.items(), key=lambda x: int(x[0]))) if per_day else g["lesson_time"]
    await db.execute("UPDATE groups SET lesson_days=?, lesson_time=? WHERE id=?",
                     (",".join(sorted(days, key=int)), new_time or "", int(gid)))
    text, mk = await _schedule_card(db, int(gid))
    await c.message.edit_text(text, reply_markup=mk, parse_mode="HTML")
    await c.answer()


@router.callback_query(F.data.startswith("sdt:"), STAFF)
async def sch_time(c: CallbackQuery, state: FSMContext):
    _, gid, n = c.data.split(":")
    await state.set_state(Schedule.time)
    await state.update_data(gid=int(gid), day=n)
    await c.message.answer(f"{WD_LABELS.get(n, n)} kuni dars boshlanish vaqti (masalan 15:00). "
                           "Olib tashlash uchun - yuboring:")
    await c.answer()


@router.message(Schedule.time)
async def sch_time_save(m: Message, db, state: FSMContext):
    t = (m.text or "").strip().replace(".", ":")
    if t == "-":
        t = ""
    else:
        try:
            hh, mm = map(int, t.split(":"))
            assert 0 <= hh < 24 and 0 <= mm < 60
            t = f"{hh:02d}:{mm:02d}"
        except Exception:
            return await m.answer("Vaqt noto'g'ri. Masalan: 15:00")
    d = await state.get_data()
    gid, day = d["gid"], d["day"]
    g = await db.fetchone("SELECT lesson_days, lesson_time FROM groups WHERE id=?", (gid,))
    days = {x for x in (g["lesson_days"] or "").split(",") if x}
    per_day = D.parse_lesson_time_map(g["lesson_time"])
    # Agar eski (bitta umumiy vaqt) format bo'lsa, boshqa kunlarga ham o'sha vaqtni saqlab qolamiz,
    # faqat shu kunni alohida o'zgartiramiz - shunda avvaldan bir xil bo'lgan kunlar buzilmaydi.
    if not per_day and g["lesson_time"]:
        for x in days:
            per_day[x] = g["lesson_time"]
    if t:
        per_day[day] = t
    else:
        per_day.pop(day, None)
    new_time = ",".join(f"{x}={v}" for x, v in sorted(per_day.items(), key=lambda p: int(p[0])))
    await db.execute("UPDATE groups SET lesson_time=? WHERE id=?", (new_time, gid))
    await state.clear()
    text, mk = await _schedule_card(db, gid)
    await m.answer("✅ Saqlandi.\n" + text, reply_markup=mk, parse_mode="HTML")


# ---------------- Panel (Mini App) ----------------
@router.message(F.text == "🖥 Panel", STAFF)
async def open_panel(m: Message):
    if not WEBAPP_URL:
        return await m.answer("Mini App hali ulanmagan (Render'da Web Service va WEBAPP_URL kerak).")
    await m.answer("📊 Panelni ochish uchun tugmani bosing 👇", reply_markup=webapp_markup("🖥 Panelni ochish"))
