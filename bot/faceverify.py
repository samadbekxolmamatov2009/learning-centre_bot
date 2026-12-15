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
MODEL = "claude-haiku-5-5"

PROMPT = (
    "Bu ikkita rasmda bir xil odam bormi? Birinchi rasm - namuna (ma'lum odam), "
    "ikkinchi rasm - hozir olingan selfi. Faqat bitta so'z bilan javob ber: "
    "agar ikkalasida ham aynan bir xil odam bo'lsa 'HA', boshqa odam yoki aniq "
    "bo'lmasa yoki yuz ko'rinmasa 'YOQ' deb yoz. Boshqa hech narsa yozma."
)


async def verify_same_person(ref_photo: bytes, candidate_photo: bytes) -> tuple[bool, str]:
    """-> (mos keldimi, sabab/izoh). Xato yoki kalit sozlanmagan bo'lsa (False, izoh)."""
    if not ANTHROPIC_API_KEY:
        return False, "Yuz tekshirish sozlanmagan (ANTHROPIC_API_KEY yo'q)"
    body = {
        "model": MODEL,
        "max_tokens": 10,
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
                                    timeout=aiohttp.ClientTimeout(total=20)) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    log.warning("Yuz tekshirish API xatosi: %s %s", resp.status, text)
                    return False, "Tekshiruv xizmati javob bermadi, qayta urinib ko'ring"
                data = await resp.json()
    except Exception:
        log.exception("Yuz tekshirish so'rovi muvaffaqiyatsiz")
        return False, "Tekshiruv xizmatiga ulanib bo'lmadi, qayta urinib ko'ring"
    answer = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip().upper()
    if answer.startswith("HA"):
        return True, ""
    return False, "Yuzingiz namuna rasmga mos kelmadi"
