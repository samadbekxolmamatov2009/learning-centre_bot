"""Xarita havolasi (Google, Yandex, 2GIS, OpenStreetMap) yoki "41.31, 69.24" ko'rinishidagi matndan
joylashuvni aniqlaydi. Qisqa havolalar (maps.app.goo.gl kabi) ochib ko'riladi, lekin server faqat
quyidagi xarita saytlariga murojaat qiladi."""
import re
from urllib.parse import unquote, urljoin, urlsplit

import aiohttp

_HOSTS = re.compile(r"(?:[\w-]+\.)*(?:google\.(?:com|ru|co\.uz)|goo\.gl|yandex\.(?:com|ru|uz|kz)|"
                    r"2gis\.(?:com|ru|uz|kz)|openstreetmap\.org)")
_N = r"(-?\d{1,3}\.\d+)"
_SEP = r"\s*[,\s]\s*\+?"
# (naqsh, lng birinchimi). Avval aniq belgilangan nuqta, keyin xarita markazi.
_GOOGLE = [(rf"!3d{_N}!4d{_N}", False), (rf"[?&](?:q|query|destination|daddr|ll)=(?:loc:)?{_N}{_SEP}{_N}", False),
           (rf"/(?:search|place|dir)/{_N}{_SEP}{_N}", False), (rf"@{_N},{_N}", False)]
_YANDEX = [(rf"(?:whatshere|poi)\[point\]={_N},{_N}", True), (rf"[?&]pt={_N},{_N}", True),
           (rf"[?&]ll={_N},{_N}", True)]
_2GIS = [(rf"/geo/(?:\d+/)?{_N},{_N}", True), (rf"/firm/\d+/{_N},{_N}", True), (rf"[?&]m={_N},{_N}", True)]
_OSM = [(rf"mlat={_N}&mlon={_N}", False), (rf"#map=\d+/{_N}/{_N}", False)]


def _ok(lat, lng):
    return (lat, lng) if -90 <= lat <= 90 and -180 <= lng <= 180 else None


def parse_url(url: str):
    """To'liq havoladan (lat, lng) yoki None."""
    host, text = (urlsplit(url).hostname or ""), unquote(unquote(url))
    pats = _YANDEX if "yandex." in host else _2GIS if "2gis." in host else \
        _OSM if "openstreetmap." in host else _GOOGLE
    for pat, lng_first in pats:
        found = re.findall(pat, text)
        if found:
            a, b = map(float, found[-1])
            return _ok(b, a) if lng_first else _ok(a, b)
    return None


def _allowed(url: str) -> bool:
    try:
        p = urlsplit(url)
        return p.scheme == "https" and p.port in (None, 443) and not p.username and \
            bool(_HOSTS.fullmatch(p.hostname or ""))
    except ValueError:
        return False


async def _next_url(session, url):
    async with session.get(url, allow_redirects=False) as r:
        loc = r.headers.get("Location")
        return urljoin(url, loc) if r.status in (301, 302, 303, 307, 308) and loc else None


async def resolve(text: str):
    """-> (lat, lng). Aniqlab bo'lmasa ValueError (matni foydalanuvchiga ko'rsatiladi)."""
    text = (text or "").strip()
    m = re.search(r"https?://\S+", text)
    if not m:
        c = re.fullmatch(rf"\(?{_N}{_SEP}{_N}\)?", text)
        res = _ok(*map(float, c.groups())) if c else None
        if res and 55 < res[0] < 74 and 37 < res[1] < 46:  # O'zbekiston uchun teskari yozilgan
            res = res[::-1]
        if res:
            return res
        raise ValueError("Koordinata noto'g'ri. Masalan: 41.31108, 69.27973")
    url = re.sub(r"^http://", "https://", m.group(0))
    if not _allowed(url):
        raise ValueError("Faqat Google Maps, Yandex Maps, 2GIS yoki OpenStreetMap havolasi mumkin")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            for _ in range(6):
                res = parse_url(url)
                if res:
                    return res
                url = await _next_url(session, url)
                if not url or not _allowed(url):
                    break
    except (aiohttp.ClientError, TimeoutError):
        pass
    raise ValueError("Bu havoladan joyni aniqlab bo'lmadi. Havolani brauzerda ochib, to'liq manzilini "
                     "nusxalang yoki joylashuvni Telegram'da botga yuboring")
