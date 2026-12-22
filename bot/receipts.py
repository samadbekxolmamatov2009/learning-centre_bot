"""To'lov kiritilganda chek (PDF) yaratish va yuborish: faqat kim kiritgan bo'lsa o'shaga
(ota-onalarga yuborilmaydi - to'lov haqida xabar berish shart emas)."""
import logging

from aiogram.types import BufferedInputFile

from . import db as D
from .config import CENTER_NAME
from .pdfgen import receipt_pdf

log = logging.getLogger(__name__)


async def send_receipt(bot, db, payment_id: int, entered_by_uid=None):
    """payment_id - payments jadvalidagi yangi yozuv id'si."""
    if not bot:
        return
    row = await db.fetchone(
        "SELECT p.id, p.amount, p.month, p.method, p.created_at, s.first_name, s.last_name, s.grade, s.id AS sid, "
        "g.name AS gname FROM payments p JOIN students s ON s.id=p.student_id "
        "JOIN groups g ON g.id=p.group_id WHERE p.id=?", (payment_id,))
    if not row:
        return
    entered_name = "-"
    if entered_by_uid:
        u = await db.fetchone("SELECT full_name FROM users WHERE tg_id=?", (entered_by_uid,))
        entered_name = u["full_name"] if u else "-"
    pdf = receipt_pdf(CENTER_NAME, f"{row['last_name']} {row['first_name']}", row["grade"], row["gname"],
                      row["amount"], row["month"], D.show_time(row["created_at"]), entered_name, row["id"],
                      D.PAY_METHODS.get(row["method"], ""))
    fname = f"chek_{row['last_name']}_{row['month']}.pdf"
    caption = (f"🧾 To'lov cheki: {row['last_name']} {row['first_name']} — "
              f"{int(row['amount']):,}".replace(",", " ") + f" so'm ({row['month']})")
    if not entered_by_uid:
        return
    try:
        await bot.send_document(entered_by_uid, BufferedInputFile(pdf, fname), caption=caption)
    except Exception:
        log.warning("Chek yuborilmadi: %s", entered_by_uid)
