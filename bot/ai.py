"""Claude API'dan qat'iy shakldagi (JSON) javob olish uchun umumiy yordamchi: yuz tekshiruvi
(faceverify.py) va AI kassir (kassir.py) shundan foydalanadi.

Birinchi urinishda model javobdan oldin "o'ylaydi" (thinking) va natijani JSON sxema bo'yicha
qaytaradi. "O'ylash" ham max_tokens hisobiga kiradi, shuning uchun limit katta qo'yilgan - kichik
limitda javob yozilmay kesilib qoladi. Birinchi javob yaroqsiz bo'lsa, ikkinchi urinishda majburiy
funksiya chaqiruvi ishlatiladi: bunda model o'ylamaydi, lekin javob darhol shu shaklda keladi."""
import json
import logging

import aiohttp

from .config import ANTHROPIC_API_KEY

log = logging.getLogger(__name__)

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-haiku-5-5"
MAX_TOKENS = 8000
TIMEOUT_S = 45


class AIError(Exception):
    """Matni foydalanuvchiga ko'rsatsa bo'ladigan xato."""


def _body(content, name, schema, effort, forced):
    body = {"model": MODEL, "max_tokens": MAX_TOKENS, "messages": [{"role": "user", "content": content}]}
    if forced:
        body["tools"] = [{"name": name, "description": "Natijani shu shaklda qaytarish.",
                          "input_schema": schema}]
        body["tool_choice"] = {"type": "tool", "name": name}
    else:
        body["output_config"] = {"effort": effort, "format": {"type": "json_schema", "schema": schema}}
    return body


async def _post(body):
    """-> (HTTP holat, javob matni)."""
    headers = {"x-api-key": ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01",
               "content-type": "application/json"}
    async with aiohttp.ClientSession() as session:
        async with session.post(ANTHROPIC_URL, json=body, headers=headers,
                                timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as resp:
            return resp.status, await resp.text()


def _parse(data, name, forced):
    """Javobdan natija lug'atini oladi; kesilgan, rad etilgan yoki noto'g'ri bo'lsa None."""
    if data.get("stop_reason") not in ("end_turn", "tool_use"):
        return None
    if forced:
        res = next((b.get("input") for b in data.get("content", [])
                    if b.get("type") == "tool_use" and b.get("name") == name), None)
    else:
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        try:
            res = json.loads(text)
        except ValueError:
            return None
    return res if isinstance(res, dict) else None


async def ask_json(content: list, name: str, schema: dict, effort: str = "medium", valid=None) -> dict:
    """content - xabar bloklari (matn/rasm). valid(natija) -> bool qo'shimcha tekshiruv.
    Muvaffaqiyatsiz bo'lsa AIError."""
    for forced in (False, True):
        try:
            status, text = await _post(_body(content, name, schema, effort, forced))
        except Exception:
            log.exception("Claude API so'rovi muvaffaqiyatsiz (%s)", name)
            raise AIError("Tekshiruv xizmatiga ulanib bo'lmadi, qayta urinib ko'ring")
        if status != 200:
            log.warning("Claude API xatosi (%s, forced=%s): %s %s", name, forced, status, text[:500])
            if status == 400 and not forced:
                continue
            raise AIError("Tekshiruv xizmati javob bermadi, qayta urinib ko'ring")
        try:
            data = json.loads(text)
        except ValueError:
            data = {}
        res = _parse(data, name, forced)
        if res is not None and (valid is None or valid(res)):
            return res
        log.warning("Claude javobi yaroqsiz (%s, forced=%s): stop_reason=%s", name, forced,
                    data.get("stop_reason"))
    raise AIError("Tekshiruv natijasi tushunarsiz bo'ldi, qayta urinib ko'ring")
