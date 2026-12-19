"""O'qituvchining o'zi davomat olishdan oldin yuzini tekshirish: Claude (vision)'dan
direktor yuklagan namuna rasm(lar)ni va o'qituvchi hozir olgan selfini solishtirishni
so'raydi. Bu professional biometrik tizim emas - umumiy AI yordamida oddiy tekshiruv,
lekin boshqa odam almashtirilgan holatni ushlab qolish uchun yetarli.

Direktor bitta (old tomondan) namuna rasmdan tashqari, ixtiyoriy ravishda chap va o'ng
burchakdan ham rasm yuklashi mumkin (xuddi telefonda Face ID sozlashda bo'lgani kabi) -
bu bir xil odamning turli burchak/yorug'likdagi ko'rinishini modelga ko'rsatib, haqiqiy
odamni bekorga rad etish holatlarini kamaytiradi."""
import base64
import logging
import re

import aiohttp

from .config import ANTHROPIC_API_KEY

log = logging.getLogger(__name__)

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-haiku-5-5"

PROMPT_ONE_REF = (
    "Sen davomat tizimi uchun yuzni tekshiryapsan. Birinchi rasm - direktor yuklagan namuna "
    "(ma'lum odam), oxirgi rasm - o'qituvchi hozir telefon old kamerasidan olgan selfi."
)
PROMPT_MANY_REF = (
    "Sen davomat tizimi uchun yuzni tekshiryapsan. Birinchi {n} ta rasm - direktor yuklagan "
    "namuna rasmlar: bularning barchasi BITTA MA'LUM ODAMNING turli burchaklardan (masalan "
    "old, chap, o'ng tomondan - xuddi telefonda Face ID sozlashda bo'lgani kabi) olingan "
    "rasmlari. Oxirgi rasm - o'qituvchi hozir telefon old kamerasidan olgan selfi."
)
PROMPT_TAIL = (
    "\n\nOxirgi rasmdagi odam, namuna rasm(lar)dagi bilan AYNAN BIR XIL ODAMMI? Namuna "
    "rasmlarning hech bo'lmasa biriga mos kelsa, bu bir xil odam hisoblanadi.\n\n"
    "YENGIL holatlar (bular ODDIY, rad etishga sabab EMAS): turli vaqt, turli yorug'lik, turli "
    "kamera sifati (ba'zan telefon old kamerasi past sifatli), turli burchak, turli soch "
    "turmagi, ko'zoynak yoki niqob kiygan/kiymagan.\n\n"
    "DIQQAT - ENG KO'P UCHRAYDIGAN XATO: umumiy qiyofasi o'xshash, lekin BOSHQA odamni "
    "(masalan aka-uka, opa-singil, ikkizlar yoki shunchaki yuzi o'xshash boshqa odam) xato "
    "ravishda 'bir xil odam' deb tasdiqlab yuborish - bunga YO'L QO'YMA. Umumiy taassurotga "
    "emas, aniq va barqaror yuz belgilariga qarab solishtir: ko'zlarning shakli va bir-biridan "
    "masofasi, burun shakli va kengligi, lablarning shakli va qalinligi, qoshlarning shakli, "
    "iyak va yonoq suyaklari joylashuvi, hamda ko'rinsa xol/chandiq kabi o'ziga xos belgilar. "
    "Agar umumiy ko'rinish o'xshash bo'lsa-da, shu aniq belgilarning birortasida ham sezilarli "
    "farq bo'lsa - bu BOSHQA ODAM, 'XULOSA: YO'Q' deb javob ber. Faqat shu aniq belgilar "
    "mos kelgandagina, yoki yuz umuman ko'rinmasa/aniqlab bo'lmaydigan darajada xira bo'lsa "
    "ham 'XULOSA: YO'Q' deb javob ber.\n\n"
    "Javobni shu tartibda ber: BIRINCHI qatorda yuqoridagi aniq belgilarni solishtirib, 1-2 "
    "qisqa jumlada tahlil yoz (uzun bo'lishi shart emas). SHUNDAN KEYIN, alohida qatorda, "
    "aynan shu formatda, boshqa hech qanday so'zsiz yakuniy xulosa: 'XULOSA: HA' (bir xil "
    "odam) yoki 'XULOSA: YO'Q' (boshqa odam yoki yuz aniq emas)."
)

_VERDICT_RE = re.compile(r"XULOSA\s*[:\-]?\s*(HA|YO.?Q)", re.IGNORECASE)
_FALLBACK_RE = re.compile(r"\b(HA|YO.?Q)\b", re.IGNORECASE)


def _parse_verdict(text: str) -> bool | None:
    """Javobdan 'XULOSA: HA/YOQ' shaklidagi yakuniy xulosani topadi (odatda qisqa tahlildan
    keyin, oxirgi qatorda keladi - .search() matndagi birinchi uchrashgan XULOSA qatoriga
    tushadi, bu odatda yagona uchrashuv). Topa olmasa, matndagi oxirgi alohida HA/YOQ
    so'ziga tushib qoladi. Markdown belgilari (**, __, # va h.k.) e'tiborga olinmaydi,
    chunki model javobni shunday formatlashi mumkin."""
    cleaned = re.sub(r"[*_#>`]", "", text)
    m = _VERDICT_RE.search(cleaned)
    if m:
        return m.group(1).upper() == "HA"
    matches = _FALLBACK_RE.findall(cleaned)
    if not matches:
        return None
    return matches[-1].upper() == "HA"


def _build_body(ref_photos: list[bytes], candidate_photo: bytes) -> dict:
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": base64.b64encode(p).decode()}}
               for p in ref_photos]
    content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                 "data": base64.b64encode(candidate_photo).decode()}})
    intro = PROMPT_ONE_REF if len(ref_photos) == 1 else PROMPT_MANY_REF.format(n=len(ref_photos))
    content.append({"type": "text", "text": intro + PROMPT_TAIL})
    return {"model": MODEL, "max_tokens": 600, "messages": [{"role": "user", "content": content}]}


async def _ask_claude(ref_photos: list[bytes], candidate_photo: bytes) -> tuple[bool | None, str]:
    """-> (xulosa yoki None agar tushunarsiz/xato, javob matni yoki xato izohi)."""
    headers = {"x-api-key": ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01",
              "content-type": "application/json"}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(ANTHROPIC_URL, json=_build_body(ref_photos, candidate_photo),
                                    headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    log.warning("Yuz tekshirish API xatosi: %s %s", resp.status, text)
                    return None, "Tekshiruv xizmati javob bermadi, qayta urinib ko'ring"
                data = await resp.json()
    except Exception:
        log.exception("Yuz tekshirish so'rovi muvaffaqiyatsiz")
        return None, "Tekshiruv xizmatiga ulanib bo'lmadi, qayta urinib ko'ring"
    answer = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    if data.get("stop_reason") == "max_tokens":
        log.warning("Yuz tekshirish javobi max_tokens'da kesilib qoldi: %r", answer)
    return _parse_verdict(answer), answer


async def verify_same_person(ref_photos: bytes | list[bytes], candidate_photo: bytes) -> tuple[bool, str]:
    """ref_photos - direktor yuklagan namuna rasm(lar) (bitta bytes yoki ro'yxat - masalan
    old/chap/o'ng burchak). -> (mos keldimi, sabab/izoh). Xato yoki kalit sozlanmagan
    bo'lsa (False, izoh). Javob tushunarsiz bo'lsa, bir marta qayta so'raladi."""
    if not ANTHROPIC_API_KEY:
        return False, "Yuz tekshirish sozlanmagan (ANTHROPIC_API_KEY yo'q)"
    photos = [ref_photos] if isinstance(ref_photos, (bytes, bytearray)) else list(ref_photos)
    if not photos:
        return False, "Direktor hali namuna rasmingizni yuklamagan"
    for attempt in range(2):
        verdict, info = await _ask_claude(photos, candidate_photo)
        if verdict is not None:
            return (True, "") if verdict else (False, "Yuzingiz namuna rasmga mos kelmadi")
        if "xizmat" in info:  # tarmoq/API xatosi - qayta urinishning foydasi yo'q
            return False, info
        log.warning("Yuz tekshirish javobi tushunarsiz (urinish %d): %r", attempt + 1, info)
    return False, "Tekshiruv natijasi tushunarsiz bo'ldi, qayta urinib ko'ring"
