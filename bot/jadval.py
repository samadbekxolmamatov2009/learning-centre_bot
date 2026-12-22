"""Guruh nomidan dars kunlari va boshlanish vaqtini topish: "A1 Toq kunlar 10:00 12:00" -> ("1,3,5", "10:00").
Bu faqat taklif: ishonchsiz bo'lsa bo'sh qoldiriladi, saqlashdan oldin xodim tekshiradi."""
import re

from .kassir import norm

ODD, EVEN = "1,3,5", "2,4,6"  # toq kunlar: Du Ch Ju; juft kunlar: Se Pa Sh
_FULL = [("yaksh", "7"), ("dushan", "1"), ("seshan", "2"), ("chorsh", "3"), ("paysh", "4"), ("shanb", "6")]
_SHORT = {"du": "1", "dush": "1", "se": "2", "sesh": "2", "ch": "3", "chor": "3", "pa": "4", "pay": "4",
          "ju": "5", "juma": "5", "sh": "6", "shan": "6", "ya": "7", "yak": "7"}


def parse_days(name) -> str:
    words = [w for w in norm(re.sub(r"\d", " ", str(name or ""))).split()]
    odd = any(w in ("toq", "tok") or w.startswith(("toqkun", "tokkun")) for w in words)
    even = any(w.startswith("juft") for w in words)
    if odd != even:
        return ODD if odd else EVEN
    if odd:
        return ""  # ikkalasi ham yozilgan - noaniq
    text = " ".join(words)
    if "har kun" in text:
        return "1,2,3,4,5,6"
    full = {n for w in words for p, n in _FULL if w.startswith(p)} | ({"5"} if "juma" in words else set())
    short = {_SHORT[w] for w in words if w in _SHORT}
    # Yolg'iz "Sh" yoki "Ya" ismning bosh harfi bo'lishi mumkin, shuning uchun kamida ikkitasi kerak.
    found = full | short if len(full | short) >= 2 else full
    return ",".join(sorted(found))


def parse_time(name) -> str:
    """Birinchi yozilgan vaqt - boshlanishi (ikkinchisi tugashi)."""
    text = str(name or "")
    # Chiziqcha faqat 14-00 / 14-30 ko'rinishida vaqt, "10-12" esa soatlar oralig'i bo'lishi mumkin.
    m = re.search(r"(?<!\d)([01]?\d|2[0-3])\s?(?:[:.]\s?([0-5][05])|-(00|30))(?!\d)", text) or \
        re.search(r"\bsoat\s*([01]?\d|2[0-3])()()(?!\d)", text, re.I)
    if not m:
        return ""
    h = int(m.group(1))
    return f"{h:02d}:{m.group(2) or m.group(3) or '00'}" if 6 <= h <= 21 else ""


def valid(days, time) -> bool:
    return bool(re.fullmatch(r"[1-7](,[1-7])*", days or "")) and len(set(days.split(","))) == len(days.split(",")) \
        and bool(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time or ""))


def suggest(groups):
    """-> (jadvali to'liq emaslar, nomi bilan jadvali boshqachalar). days/time - ekranda oldindan
    to'ldiriladigan qiymatlar."""
    missing, differ = [], []
    for g in groups:
        nd, nt = parse_days(g["name"]), parse_time(g["name"])
        days, time = g["lesson_days"] or "", g["lesson_time"] or ""
        item = {"id": g["id"], "name": g["name"], "teacher": g["teacher"] or "", "now_days": days, "now_time": time}
        if not days or not time:
            missing.append({**item, "days": days or nd, "time": nt if not time or "=" in time else time})
        elif "=" not in time:  # har kuni har xil vaqt bo'lsa, u qo'lda ataylab kiritilgan
            if nd and set(nd.split(",")) != set(days.split(",")) or nt and nt != time.zfill(5):
                differ.append({**item, "days": nd or days, "time": nt or time.zfill(5)})
    return missing, differ
