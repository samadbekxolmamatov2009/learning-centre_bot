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

from . import ai
from .config import ANTHROPIC_API_KEY

log = logging.getLogger(__name__)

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
    "farq bo'lsa - bu BOSHQA ODAM. Faqat shu aniq belgilar mos kelgandagina, yoki yuz umuman "
    "ko'rinmasa/aniqlab bo'lmaydigan darajada xira bo'lsa ham boshqa odam deb hisobla.\n\n"
    "Avval 'reason' ga qaysi belgilar mos kelgani yoki farq qilganini 1-2 jumlada yoz, "
    "so'ng shunga qarab 'same_person' ni belgila."
)

# "reason" ataylab birinchi: model avval belgilarni solishtirib yozadi, keyin hukm chiqaradi.
_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string", "description": "Qaysi yuz belgilari mos keldi yoki farq qildi (1-2 jumla)"},
        "same_person": {"type": "boolean", "description": "Oxirgi rasmdagi odam namunadagi bilan aynan bir xil odammi"},
    },
    "required": ["reason", "same_person"],
    "additionalProperties": False,
}


def image_block(data: bytes, media_type: str = "image/jpeg") -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                        "data": base64.b64encode(data).decode()}}


async def verify_same_person(ref_photos: bytes | list[bytes], candidate_photo: bytes) -> tuple[bool, str]:
    """ref_photos - direktor yuklagan namuna rasm(lar) (bitta bytes yoki ro'yxat - masalan
    old/chap/o'ng burchak). -> (mos keldimi, sabab/izoh). Xato yoki kalit sozlanmagan
    bo'lsa (False, izoh)."""
    if not ANTHROPIC_API_KEY:
        return False, "Yuz tekshirish sozlanmagan (ANTHROPIC_API_KEY yo'q)"
    photos = [ref_photos] if isinstance(ref_photos, (bytes, bytearray)) else list(ref_photos)
    if not photos:
        return False, "Direktor hali namuna rasmingizni yuklamagan"
    intro = PROMPT_ONE_REF if len(photos) == 1 else PROMPT_MANY_REF.format(n=len(photos))
    content = [image_block(p) for p in photos + [candidate_photo]]
    content.append({"type": "text", "text": intro + PROMPT_TAIL})
    try:
        res = await ai.ask_json(content, "face_verdict", _SCHEMA,
                                valid=lambda r: isinstance(r.get("same_person"), bool))
    except ai.AIError as e:
        return False, str(e)
    log.info("Yuz tekshiruvi: same_person=%s", res["same_person"])
    return (True, "") if res["same_person"] else (False, "Yuzingiz namuna rasmga mos kelmadi")
