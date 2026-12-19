"""O'qituvchining o'zi davomat olishdan oldin yuzini tekshirish: Claude (vision)'dan
ikkita rasmni (direktor yuklagan namuna va o'qituvchi hozir olgan selfi) solishtirishni
so'raydi. Bu professional biometrik tizim emas - umumiy AI yordamida oddiy tekshiruv,
lekin boshqa odam almashtirilgan holatni ushlab qolish uchun yetarli."""
import base64
import logging

import aiohttp

from .config import ANTHROPIC_API_KEY

log = logging.getLogger(__name__)

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-sonnet-5-5"

PROMPT = (
    "Sen davomat tizimi uchun yuzni tekshiryapsan. Birinchi rasm - direktor yuklagan namuna "
    "(ma'lum odam), ikkinchi rasm - o'qituvchi hozir telefon old kamerasidan olgan selfi. "
    "Ikkala rasmda ham AYNAN BIR XIL ODAM bormi?\n\n"
    "Muhim: bu ikki rasm turli vaqtda, turli yorug'lik, turli kamera (ba'zan telefon old "
    "kamerasi past sifatli), turli burchak, turli soch turmagi yoki ko'zoynak/niqob bilan "
    "olingan bo'lishi mumkin - bularning barchasi ODDIY HOL, rad etishga sabab emas. Yuzning "
    "umumiy tuzilishi, ko'z-qosh-burun-lab nisbatlari va boshqa barqaror belgilariga qarab "
    "baho ber, faqat rasm sifati yoki yorug'lik farqi asosida rad etma. Faqat ANIQ boshqa "
    "odam ekani ko'rinib turgan holatlardagina yoki ikkala rasmda ham yuz umuman ko'rinmasa "
    "yoki aniqlab bo'lmaydigan darajada xira/qorong'i bo'lsa rad et.\n\n"
    "Avval qisqa (1-2 jumla) tahlil yoz, keyin ALOHIDA oxirgi qatorda FAQAT bitta so'z bilan "
    "yakuniy xulosa ber: 'HA' (bir xil odam) yoki 'YOQ' (boshqa odam yoki yuz aniq emas)."
)


def _parse_verdict(text: str) -> bool | None:
    """Javobning oxirgi mazmunli qatoridan HA/YOQ xulosasini topadi. Topa olmasa None."""
    for line in reversed(text.strip().splitlines()):
        line = line.strip().strip(".:*").upper()
        if not line:
            continue
        if line.startswith("HA"):
            return True
        if line.startswith("YO'Q") or line.startswith("YOQ") or line.startswith("YO‘Q"):
            return False
        return None
    return None


async def verify_same_person(ref_photo: bytes, candidate_photo: bytes) -> tuple[bool, str]:
    """-> (mos keldimi, sabab/izoh). Xato yoki kalit sozlanmagan bo'lsa (False, izoh)."""
    if not ANTHROPIC_API_KEY:
        return False, "Yuz tekshirish sozlanmagan (ANTHROPIC_API_KEY yo'q)"
    body = {
        "model": MODEL,
        "max_tokens": 300,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.b64encode(ref_photo).decode()}},
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.b64encode(candidate_photo).decode()}},
                {"type": "text", "text": PROMPT},
            ],
        }],
    }
    headers = {"x-api-key": ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01",
              "content-type": "application/json"}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(ANTHROPIC_URL, json=body, headers=headers,
                                    timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    log.warning("Yuz tekshirish API xatosi: %s %s", resp.status, text)
                    return False, "Tekshiruv xizmati javob bermadi, qayta urinib ko'ring"
                data = await resp.json()
    except Exception:
        log.exception("Yuz tekshirish so'rovi muvaffaqiyatsiz")
        return False, "Tekshiruv xizmatiga ulanib bo'lmadi, qayta urinib ko'ring"
    answer = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    verdict = _parse_verdict(answer)
    if verdict is True:
        return True, ""
    if verdict is False:
        return False, "Yuzingiz namuna rasmga mos kelmadi"
    log.warning("Yuz tekshirish javobi tushunarsiz: %r", answer)
    return False, "Tekshiruv natijasi tushunarsiz bo'ldi, qayta urinib ko'ring"
