"""📢 AI yordamchi orqali xodimlarga xabar (faqat direktor).
AI faqat matn va kimga ekanini tayyorlaydi. Direktor ko'rib tasdiqlamaguncha hech kimga ketmaydi.
Xabar ko'zga tashlanadigan ko'rinishda boradi, chat tepasiga qadaladi va "✅ O'qidim" tugmasi bosilishini kutadi;
bosmaganlarga 1 soatdan keyin bir marta eslatiladi."""
import asyncio
import html
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from . import db as D, hisobot as H
from .handlers import DIRECTOR

log = logging.getLogger(__name__)
router = Router()

MAX_TEXT = 2500
REMIND_AFTER_MIN = 60
EFFECT = "5104841245755180586"  # 🔥 - xabar kelganda ekranda chiqadigan animatsiya
AUDIENCE = {"teachers": "o'qituvchilar", "admins": "adminlar", "staff": "o'qituvchi va adminlar",
            "no_attendance": "bugun davomat olmagan o'qituvchilar", "no_face": "Face ID rasmi yo'q o'qituvchilar"}
_sending = set()  # tugma ikki marta bosilsa ham bir marta yuboriladi


class XabarEdit(StatesGroup):
    text = State()


def render(text, sender, remind=False):
    head = "⏰ <b>ESLATMA: BU XABARNI HALI O'QIMADINGIZ</b>\n\n" if remind else ""
    return (f"🔴🔴🔴🔴🔴🔴🔴🔴🔴🔴\n{head}📢 <b><u>DIREKTORDAN MUHIM XABAR</u></b>\n\n"
            f"<blockquote><b>{html.escape(text)}</b></blockquote>\n\n"
            f"👤 {html.escape(sender)} · 🕒 {D.now_local():%d.%m.%Y %H:%M}\n🔴🔴🔴🔴🔴🔴🔴🔴🔴🔴\n"
            "👇 O'qib bo'lgach, tugmani bosing")


def _kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d)] for t, d in rows])


async def _by_name(db, name, to):
    """Ismi aytilgan bitta xodim. Bir nechtasi mos kelsa, aytilgan lavozimdagisi olinadi."""
    users = await db.fetchall("SELECT u.tg_id, u.full_name, u.role, t.tg_id IS NOT NULL AS teacher FROM users u "
                              "LEFT JOIN teachers t ON t.tg_id=u.tg_id ORDER BY u.full_name")
    admins, teachers = [u for u in users if u["role"] == "admin"], [u for u in users if u["teacher"]]
    first = admins if to == "admins" else admins + teachers if to == "staff" else teachers
    found = H.match(first, "full_name", name) if to == "admins" else []
    if not found:  # aniq mos ism (lavozimi boshqa bo'lsa ham) taxminiy o'xshashdan ustun
        found = H.match(users, "full_name", name)
        ids = {u["tg_id"] for u in first}
        found = [u for u in found if u["tg_id"] in ids] or found
    if len(found) == 1:
        return found[0]["tg_id"], found[0]["full_name"]
    if found:
        raise H.ReportError(f"\"{name}\" bir nechta xodimga mos keldi: " + ", ".join(u["full_name"] for u in found[:6]) +
                            ". To'liqroq yozing")
    who = "adminlar" if to == "admins" else "xodimlar"
    raise H.ReportError(f"\"{name}\" degan xodim topilmadi. Bazadagi {who}: " +
                        ", ".join(u["full_name"] for u in (admins if to == "admins" else users)[:40]))


async def _recipients(db, raw, me):
    """-> [(tg_id, ism)]. Kimga ekani aniq bo'lmasa ReportError, hech qachon "hammaga" deb taxmin qilinmaydi."""
    to = raw.get("to") if raw.get("to") in AUDIENCE else "teachers"
    names = [x.strip() for x in str(raw.get("teacher") or "").split(",") if x.strip()]
    if names:  # ismi aytilgan bo'lsa, faqat o'shalar
        found = dict([await _by_name(db, name, to) for name in names])
        if me in found and len(found) == 1:
            raise H.ReportError("Bu o'zingiz, xabarni boshqa xodimga yozing")
        found.pop(me, None)
        return list(found.items())
    q = await H.Query({"report": "message", "branch": raw.get("branch"), "group": raw.get("group")}).load(db)
    found = {}
    if to != "admins":
        teachers = await db.fetchall("SELECT u.tg_id, u.full_name, t.ref_photo IS NULL AS no_face FROM teachers t "
                                     "JOIN users u ON u.tg_id=t.tg_id ORDER BY u.full_name")
        ids = None
        if to == "no_attendance":
            ids = {g["teacher_id"] for _, _, g in await H.missed_lessons(db, q)}
        elif q.gids is not None:
            ids = {g["teacher_id"] for g in q.groups if not g["archived"] and q.has(g["id"])}
        found = {t["tg_id"]: t["full_name"] for t in teachers
                 if (ids is None or t["tg_id"] in ids) and (to != "no_face" or t["no_face"])}
    if to in ("admins", "staff"):
        adm = await db.fetchall("SELECT tg_id, full_name, branch_id FROM users WHERE role='admin' ORDER BY full_name")
        found.update({a["tg_id"]: a["full_name"] for a in adm
                      if not q.branch or a["branch_id"] in (None, q.branch["id"])})
    found.pop(me, None)
    return list(found.items())


async def _preview(m: Message, db, mid):
    row = await db.fetchone("SELECT * FROM staff_msgs WHERE id=?", (mid,))
    to = await db.fetchall("SELECT name FROM staff_msg_to WHERE msg_id=? ORDER BY name", (mid,))
    names = [r["name"] for r in to]
    await m.answer(render(row["text"], row["sender"]), parse_mode="HTML")
    await m.answer(f"👆 Xabar shu ko'rinishda boradi. HALI YUBORILMADI.\n\n👥 Kimga ({len(names)} ta): " +
                   ", ".join(names)[:3000], reply_markup=_kb((f"✅ Yuborish ({len(names)} ta)", f"xb:go:{mid}"),
                                                             ("✏️ Matnni o'zgartirish", f"xb:ed:{mid}"),
                                                             ("❌ Bekor qilish", f"xb:no:{mid}")))


async def draft(m: Message, db, raw, sender):
    """AI tayyorlagan xabarni bazaga qoralama qilib yozadi va direktorga ko'rsatadi."""
    text = str(raw.get("text") or "").strip()
    to = await _recipients(db, raw, m.from_user.id)
    if not to:
        raise H.ReportError("Bu shartga mos xodim topilmadi, xabar yuborilmadi")
    if not text:
        return await m.answer(f"📢 Ha, yubora olaman ({len(to)} ta: {', '.join(n for _, n in to)[:1500]}).\n\n"
                              "Nima deb yozay? Masalan: \"Ertaga soat 10:00 da yig'ilish bor, hamma kelsin\"")
    if len(text) > MAX_TEXT:
        raise H.ReportError(f"Xabar juda uzun ({MAX_TEXT} belgigacha)")
    # id oldindan olinadi: xabar va qabul qiluvchilar bitta tranzaksiyada yoziladi
    mid = (await db.fetchone("SELECT COALESCE(MAX(id),0)+1 AS n FROM staff_msgs"))["n"]
    await db.batch([("INSERT INTO staff_msgs(id,by_id,sender,text) VALUES(?,?,?,?)", (mid, m.from_user.id, sender, text))] +
                   [("INSERT INTO staff_msg_to(msg_id,tg_id,name) VALUES(?,?,?)", (mid, t, n)) for t, n in to])
    await _preview(m, db, mid)


async def drop_drafts(db, uid):
    """Yangi so'rov kelganda eski, yuborilmagan qoralamalar bekor bo'ladi (adashib ikkalasi ketmasin)."""
    await db.execute("UPDATE staff_msgs SET status='cancelled' WHERE by_id=? AND status='draft'", (uid,))


async def _deliver(bot: Bot, db, row, tg_id, old_mid=None):
    """Bitta odamga yuboradi va qadaydi. -> yetib bordimi."""
    kw = dict(text=render(row["text"], row["sender"], remind=bool(old_mid)), parse_mode="HTML",
              reply_markup=_kb(("✅ O'qidim", f"xo:{row['id']}")))
    sent = None
    for effect in (EFFECT, EFFECT, None):  # animatsiya qabul qilinmasa, xabarning o'zi baribir ketsin
        try:
            sent = await bot.send_message(tg_id, message_effect_id=effect, **kw)
            break
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
        except Exception as e:
            if effect is None or "effect" not in str(e).lower():
                log.warning("Xodimga xabar yetmadi: %s (%s)", tg_id, e)
                return False
    if not sent:
        return False
    await db.execute("UPDATE staff_msg_to SET mid=? WHERE msg_id=? AND tg_id=?", (sent.message_id, row["id"], tg_id))
    try:
        await bot.pin_chat_message(tg_id, sent.message_id, disable_notification=False)
        if old_mid:
            await bot.delete_message(tg_id, old_mid)
    except Exception:
        log.info("Xabarni qadab/almashtirib bo'lmadi: %s", tg_id, exc_info=True)
    return True


async def _status(db, mid):
    row = await db.fetchone("SELECT * FROM staff_msgs WHERE id=?", (mid,))
    to = await db.fetchall("SELECT * FROM staff_msg_to WHERE msg_id=? ORDER BY name", (mid,))
    read = [r for r in to if r["read_at"]]
    wait = [r["name"] for r in to if r["mid"] and not r["read_at"]]
    fail = [r["name"] for r in to if not r["mid"]]
    short = row["text"][:150] + ("…" if len(row["text"]) > 150 else "")
    out = [f"📢 Xabar: \"{short}\"", "", f"✅ O'qidi: {len(read)}/{len(to)}"]
    out += [f"   • {r['name']} {D.show_time(r['read_at'])[11:]}" for r in read]
    if wait:
        out += ["", f"⏳ Hali o'qimadi: {len(wait)} ta"] + [f"   • {n}" for n in wait]
    if fail:
        out += ["", f"⚠️ Yetib bormadi (botni ochmagan yoki bloklagan): {len(fail)} ta"] + [f"   • {n}" for n in fail]
    if len(read) == len(to):
        out += ["", "Hamma o'qidi 👍"]
    return "\n".join(out)[:4000], _kb(("🔁 O'qimaganlarga qayta yuborish", f"xb:re:{mid}")) if wait else None


async def _refresh(bot, db, mid):
    row = await db.fetchone("SELECT by_id, status_mid FROM staff_msgs WHERE id=?", (mid,))
    text, mk = await _status(db, mid)
    try:
        await bot.edit_message_text(text, chat_id=row["by_id"], message_id=row["status_mid"], reply_markup=mk)
    except Exception:  # o'zgarmagan yoki direktor xabarni o'chirgan
        log.debug("Holat xabari yangilanmadi", exc_info=True)


async def _resend(bot, db, row):
    n = 0
    for r in await db.fetchall("SELECT * FROM staff_msg_to WHERE msg_id=? AND read_at='' AND mid IS NOT NULL", (row["id"],)):
        n += await _deliver(bot, db, row, r["tg_id"], old_mid=r["mid"])
        await asyncio.sleep(0.05)
    return n


@router.callback_query(F.data.startswith("xb:"), DIRECTOR)
async def xb_action(c: CallbackQuery, db, state: FSMContext, bot: Bot):
    _, act, mid = c.data.split(":")
    mid = int(mid)
    if mid in _sending:
        return await c.answer("Yuborilyapti, kuting")
    _sending.add(mid)
    try:
        row = await db.fetchone("SELECT * FROM staff_msgs WHERE id=? AND by_id=?", (mid, c.from_user.id))
        if act == "re":
            if not row or row["status"] != "sent":
                return await c.answer("Topilmadi", show_alert=True)
            await c.answer("Yuborilyapti...")
            n = await _resend(bot, db, row)
            await c.message.answer(f"🔁 {n} ta xodimga qayta yuborildi.")
            return await _refresh(bot, db, mid)
        if not row or row["status"] != "draft":
            return await c.answer("Bu qoralama eskirgan yoki allaqachon yuborilgan", show_alert=True)
        if act == "no":
            await db.execute("UPDATE staff_msgs SET status='cancelled' WHERE id=?", (mid,))
            await c.message.edit_text("❌ Bekor qilindi, hech kimga yuborilmadi.")
        elif act == "ed":
            await state.set_state(XabarEdit.text)
            await state.update_data(xb_id=mid)
            await c.message.answer("Yangi matnni to'liq yozib yuboring, xuddi shunday ketadi. Bekor qilish: /cancel")
        elif act == "go":
            await db.execute("UPDATE staff_msgs SET status='sent', sent_at=CURRENT_TIMESTAMP, status_mid=? WHERE id=?",
                             (c.message.message_id, mid))
            await c.message.edit_text("📤 Yuborilyapti...")
            for r in await db.fetchall("SELECT tg_id FROM staff_msg_to WHERE msg_id=?", (mid,)):
                await _deliver(bot, db, row, r["tg_id"])
                await asyncio.sleep(0.05)
            await _refresh(bot, db, mid)
        await c.answer()
    finally:
        _sending.discard(mid)


@router.message(XabarEdit.text, DIRECTOR, F.text, ~F.text.startswith("/"))
async def xb_edit(m: Message, db, state: FSMContext):
    if len(m.text) > MAX_TEXT:
        return await m.answer(f"Juda uzun, {MAX_TEXT} belgigacha yozing.")
    mid = (await state.get_data()).get("xb_id")
    await state.set_state("Yordamchi:active")
    if not await db.fetchone("SELECT 1 FROM staff_msgs WHERE id=? AND status='draft'", (mid,)):
        return await m.answer("Bu qoralama eskirgan. Xabarni qaytadan so'rang.")
    await db.execute("UPDATE staff_msgs SET text=? WHERE id=? AND status='draft'", (m.text.strip(), mid))
    await _preview(m, db, mid)


@router.callback_query(F.data.startswith("xo:"))
async def xb_read(c: CallbackQuery, db, bot: Bot):
    mid = int(c.data[3:])
    r = await db.fetchone("SELECT * FROM staff_msg_to WHERE msg_id=? AND tg_id=?", (mid, c.from_user.id))
    if not r:
        return await c.answer("Bu xabar sizga tegishli emas", show_alert=True)
    if not r["read_at"]:
        await db.execute("UPDATE staff_msg_to SET read_at=CURRENT_TIMESTAMP WHERE msg_id=? AND tg_id=?",
                         (mid, c.from_user.id))
    await c.answer("✅ Rahmat! Direktorga o'qiganingiz bildirildi.")
    try:
        await c.message.edit_reply_markup(reply_markup=_kb((f"✅ O'qildi {D.now_local():%H:%M}", f"xo:{mid}")))
        await bot.unpin_chat_message(c.from_user.id, message_id=c.message.message_id)
    except Exception:
        log.debug("O'qilgan xabar belgisi yangilanmadi", exc_info=True)
    if not r["read_at"]:
        await _refresh(bot, db, mid)


async def remind_unread(bot: Bot, db):
    """Rejali ish: 1 soatda o'qilmagan xabarni bir marta qayta yuboradi (08:00-21:00)."""
    if not 8 <= D.now_local().hour < 21:
        return
    for row in await db.fetchall("SELECT * FROM staff_msgs WHERE status='sent' AND reminded=0 "
                                 "AND sent_at<=datetime('now',?) AND sent_at>datetime('now','-1 day')",
                                 (f"-{REMIND_AFTER_MIN} minutes",)):
        await db.execute("UPDATE staff_msgs SET reminded=1 WHERE id=?", (row["id"],))
        if await _resend(bot, db, row):
            await _refresh(bot, db, row["id"])
