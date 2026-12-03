"""Davomat: statuslar, tarix va saqlash (bot va Mini App uchun umumiy)."""
import html
import logging
from datetime import date

from aiogram import Bot
from aiogram.types import BufferedInputFile

log = logging.getLogger(__name__)

from . import db as D
from .pdfgen import attendance_pdf

# status: (belgi, nomi, kelgan hisoblanadimi)
STATUSES = {
    "present": ("✅", "Keldi", 1),
    "absent": ("❌", "Kelmadi", 0),
    "late": ("🕒", "Kechikdi", 1),
    "excused": ("📝", "Sababli", 0),
}
CYCLE = ["present", "absent", "late", "excused"]


def norm_status(status: str, present) -> str:
    if status in STATUSES:
        return status
    return "present" if present else "absent"


def fmt_day(day: str) -> str:
    """2026-10-14 -> 14.10"""
    return f"{day[8:10]}.{day[5:7]}"


async def lesson_days(db, gid: int, n: int = 3, before: str | None = None) -> list[str]:
    """Guruhda davomat olingan oxirgi n ta kun (yangisi birinchi). before - shu kundan oldingilar."""
    sql = "SELECT DISTINCT day FROM attendance WHERE group_id=?"
    args = [gid]
    if before:
        sql += " AND day<?"
        args.append(before)
    sql += " ORDER BY day DESC LIMIT ?"
    args.append(n)
    return [r["day"] for r in await db.fetchall(sql, tuple(args))]


async def history(db, gid: int, before: str | None = None, n: int = 3):
    """-> (kunlar eskidan yangiga, {student_id: {day: status}})"""
    days = await lesson_days(db, gid, n, before)
    if not days:
        return [], {}
    ph = ",".join("?" * len(days))
    rows = await db.fetchall(
        f"SELECT student_id, day, present, status FROM attendance WHERE group_id=? AND day IN ({ph})",
        (gid, *days))
    hist: dict[int, dict[str, str]] = {}
    for r in rows:
        hist.setdefault(r["student_id"], {})[r["day"]] = norm_status(r["status"], r["present"])
    return sorted(days), hist


def marks(days: list[str], per_student: dict[str, str] | None) -> str:
    """['2026-10-12','2026-10-14'] -> '✅❌' ; yozuv yo'q kun - ▫️"""
    per_student = per_student or {}
    return "".join(STATUSES[per_student[d]][0] if d in per_student else "▫️" for d in days)


def missed_dates(days: list[str], per_student: dict[str, str] | None) -> list[str]:
    per_student = per_student or {}
    return [fmt_day(d) for d in days if per_student.get(d) in ("absent", "excused")]


async def day_statuses(db, gid: int, day: str) -> dict[int, str]:
    rows = await db.fetchall("SELECT student_id, present, status FROM attendance WHERE group_id=? AND day=?",
                             (gid, day))
    return {r["student_id"]: norm_status(r["status"], r["present"]) for r in rows}


async def save_attendance(db, bot: Bot | None, uid: int, gid: int, day: date, statuses: dict,
                          lead_statuses: dict | None = None) -> dict:
    """Davomatni saqlaydi, adminlarga PDF yuboradi. statuses: {student_id: status}.
    lead_statuses: {lead_id: status} - shu guruhga sinov uchun biriktirilgan lidlar davomati
    (alohida lead_attendance jadvaliga yoziladi, to'lov/qarzdorlikka ta'sir qilmaydi, lekin
    o'qituvchiga va admin PDF hisobotiga '(lid)' deb belgilanib chiqadi).
    Ko'rsatilmagan o'quvchi 'keldi' deb olinadi."""
    g = await db.fetchone("SELECT * FROM groups WHERE id=?", (gid,))
    teacher_name = (await db.fetchone("SELECT full_name FROM users WHERE tg_id=?", (uid,)) or {}).get("full_name", "-")
    branch_name = None
    if g["branch_id"]:
        brow = await db.fetchone("SELECT name FROM branches WHERE id=?", (g["branch_id"],))
        branch_name = brow["name"] if brow else None
    reg_price = await D.teacher_registry_rate(db, g["teacher_id"], g["branch_id"]) if g["teacher_id"] else 0
    reg_price_deliberate_zero = (not reg_price and g["teacher_id"] and
                                 await D.teacher_registry_has_override(db, g["teacher_id"], g["branch_id"]))
    iso = day.isoformat()
    stmts, rows, absent_lines, counts, no_price = [], [], [], {k: 0 for k in STATUSES}, False
    notify_students = []  # (student_id, name, status) - ota-onaga xabar boradigan holatlar
    for s in await D.group_students(db, gid):
        if s["frozen"]:
            continue
        st = statuses.get(s["id"]) or statuses.get(str(s["id"])) or "present"
        if st not in STATUSES:
            st = "present"
        present = STATUSES[st][2]
        counts[st] += 1
        rate = reg_price if (present and s["is_registry"]) else 0  # dars paytidagi stavka saqlanadi
        if present and s["is_registry"] and not reg_price and not reg_price_deliberate_zero:
            no_price = True
        stmts.append(("INSERT INTO attendance(group_id,day,student_id,present,rate,status) VALUES(?,?,?,?,?,?) "
                      "ON CONFLICT(group_id,day,student_id) DO UPDATE SET "
                      "present=excluded.present, status=excluded.status, "
                      "rate=CASE WHEN attendance.present=excluded.present AND attendance.present=1 "
                      "AND attendance.rate>0 THEN attendance.rate ELSE excluded.rate END",
                      (gid, iso, s["id"], present, rate, st)))
        name = f"{s['last_name']} {s['first_name']}"
        rows.append((name, s["grade"], s.get("phone") or "", st))
        if st in ("absent", "excused"):
            phone = f" 📞 {s['phone']}" if s.get("phone") else ""
            absent_lines.append(f"• {s['last_name']} {s['first_name']}{phone}" + (" (sababli)" if st == "excused" else ""))
        if st in ("absent", "late"):
            notify_students.append((s["id"], name, st))

    lead_statuses = lead_statuses or {}
    lead_counts = {k: 0 for k in STATUSES}
    for lead in await D.group_trial_leads(db, gid):
        st = lead_statuses.get(lead["id"]) or lead_statuses.get(str(lead["id"])) or "present"
        if st not in STATUSES:
            st = "present"
        present = STATUSES[st][2]
        counts[st] += 1
        lead_counts[st] += 1
        stmts.append(("INSERT INTO lead_attendance(group_id,day,lead_id,present,status) VALUES(?,?,?,?,?) "
                      "ON CONFLICT(group_id,day,lead_id) DO UPDATE SET "
                      "present=excluded.present, status=excluded.status",
                      (gid, iso, lead["id"], present, st)))
        name = f"{lead['last_name']} {lead['first_name']} (lid)"
        rows.append((name, lead["grade"] or "-", lead.get("phone") or "", st))
        if st in ("absent", "excused"):
            phone = f" 📞 {lead['phone']}" if lead.get("phone") else ""
            absent_lines.append(f"• {lead['last_name']} {lead['first_name']} (lid){phone}" +
                                (" (sababli)" if st == "excused" else ""))
    for i in range(0, len(stmts), 300):
        await db.batch(stmts[i:i + 300])

    if bot is not None and notify_students:
        for sid, name, st in notify_students:
            parents = await db.fetchall("SELECT parent_tg_id FROM parent_links WHERE student_id=?", (sid,))
            if not parents:
                continue
            icon, label = STATUSES[st][0], STATUSES[st][1]
            text = (f"{icon} <b>{html.escape(name)}</b> bugun ({day:%d.%m.%Y}) <b>{html.escape(g['name'])}</b> "
                   f"darsiga {html.escape(label.lower())}.")
            for p in parents:
                try:
                    await bot.send_message(p["parent_tg_id"], text, parse_mode="HTML")
                except Exception:
                    log.warning("Ota-onaga davomat xabari yuborilmadi: %s", p["parent_tg_id"], exc_info=True)

    sent = 0
    if bot is not None:
        pdf = attendance_pdf(g["name"], teacher_name, f"{day:%d.%m.%Y}", rows, branch_name)
        caption = (f"📋 {g['name']} davomati ({teacher_name})" + (f" · 🏢 {branch_name}" if branch_name else "") +
                   f" {day:%d.%m.%Y}\n"
                   f"Kelmagan: {counts['absent'] + counts['excused']}, kechikkan: {counts['late']}")
        total_leads = sum(lead_counts.values())
        if total_leads:
            caption += f"\n🧲 Shundan {total_leads} ta lid (sinov o'quvchisi)"
        if absent_lines:
            caption = (caption + "\n" + "\n".join(absent_lines))[:900]
        if no_price:
            caption += "\n⚠️ Reyestr o'quvchilar bor, lekin o'qituvchiga reyestr narxi kiritilmagan (0)."
        for a in await db.fetchall("SELECT tg_id, role, branch_id FROM users WHERE role IN ('admin','director')"):
            # Filialga biriktirilgan admin faqat o'z filialidagi guruhlar davomatini oladi.
            # Direktor va filialga biriktirilmagan (cheklovsiz) admin - hammasini oladi.
            if a["role"] == "admin" and a["branch_id"] and a["branch_id"] != g["branch_id"]:
                continue
            try:
                await bot.send_document(a["tg_id"], BufferedInputFile(pdf, f"davomat_{g['name']}_{iso}.pdf"),
                                        caption=caption)
                sent += 1
            except Exception:
                pass
    return {"counts": counts, "no_price": no_price, "sent": sent, "total": len(rows)}
