"""Bitta o'quvchi bir nechta guruhda.

Har guruh uchun alohida students qatori qoladi (to'lov, davomat, qarz va o'qituvchi oyligi shunga bog'langan),
bitta odamning qatorlari esa students.person_id bilan bog'lanadi. person_id bo'sh bo'lsa, odam - qatorning o'zi."""
from . import db as D
from .kassir import norm


class OdamError(Exception):
    """Matni xodimga ko'rsatiladi."""


def key(s) -> int:
    return s["person_id"] or s["id"]


def heads(rows) -> int:
    """Nechta odam (ikki guruhda o'qiydigan bitta hisoblanadi)."""
    return len({key(s) for s in rows})


async def members(db, sid, active=True):
    """Shu odamning barcha guruhlardagi qatorlari (o'zi ham)."""
    return await db.fetchall(
        "SELECT s.*, g.name AS gname, g.branch_id AS gbranch, g.teacher_id AS gteacher, u.full_name AS tname "
        "FROM students s JOIN groups g ON g.id=s.group_id LEFT JOIN users u ON u.tg_id=g.teacher_id "
        "WHERE COALESCE(s.person_id,s.id)=(SELECT COALESCE(person_id,id) FROM students WHERE id=?)" +
        (" AND s.hidden=0 AND g.archived=0" if active else "") + " ORDER BY g.name", (sid,))


async def in_group(db, sid, gid) -> bool:
    return any(m["group_id"] == gid and m["id"] != sid for m in await members(db, sid))


async def enroll(db, sid, gid, by_name="", by_role=""):
    """O'quvchini yana bitta guruhga qo'shadi. -> yangi qator id si."""
    s = await db.fetchone("SELECT * FROM students WHERE id=? AND hidden=0", (sid,))
    if not s:
        raise OdamError("O'quvchi topilmadi")
    if not await db.fetchone("SELECT 1 FROM groups WHERE id=? AND archived=0", (gid,)):
        raise OdamError("Guruh topilmadi")
    p, live = key(s), "SELECT 1 FROM students WHERE COALESCE(person_id,id)=? AND group_id=? AND hidden=0"
    if await db.fetchone(live, (p, gid)):
        raise OdamError("O'quvchi bu guruhda allaqachon bor")
    await db.batch([
        ("UPDATE students SET person_id=? WHERE id=?", (p, sid)),
        # NOT EXISTS: tugma ikki marta bosilsa ham bitta qator qo'shiladi
        ("INSERT INTO students(first_name,last_name,grade,phone,joined_at,created_by_name,created_by_role,group_id,"
         f"person_id) SELECT ?,?,?,?,?,?,?,?,? WHERE NOT EXISTS({live})",
         (s["first_name"], s["last_name"], s["grade"], s["phone"], D.today_local().isoformat(), by_name, by_role,
          gid, p, p, gid))])
    return (await db.fetchone(live.replace("1", "id", 1), (p, gid)))["id"]


async def link(db, clusters):
    """clusters: [[sid, ...], ...] - har biri bitta odam. Hammasi yoki hech biri."""
    stmts = []
    for ids in clusters:
        rows = {}
        for sid in ids:
            rows.update({m["id"]: m for m in await members(db, sid)})
        if len(rows) < 2 or not set(ids) <= set(rows):
            raise OdamError("O'quvchi topilmadi, ro'yxatni yangilang")
        gids = [m["group_id"] for m in rows.values()]
        if len(set(gids)) < len(gids):
            m = next(iter(rows.values()))
            raise OdamError(f"{m['last_name']} {m['first_name']}: bitta guruhda ikki marta yozilgan, "
                            "avval ortiqchasini o'chiring")
        keys = sorted({key(m) for m in rows.values()})
        stmts.append((f"UPDATE students SET person_id=? WHERE COALESCE(person_id,id) IN ({','.join('?' * len(keys))})",
                      (keys[0], *keys)))
    await db.batch(stmts)


async def unlink(db, sid):
    """sid qatorini odamdan ajratadi, qolganlari birga qoladi."""
    rest = [m["id"] for m in await members(db, sid, active=False) if m["id"] != sid]
    stmts = [("UPDATE students SET person_id=NULL WHERE id=?", (sid,))]
    if rest:  # sid guruhning "ildizi" bo'lgan bo'lishi mumkin - qolganlarga yangi ildiz beriladi
        stmts.append((f"UPDATE students SET person_id=? WHERE id IN ({','.join('?' * len(rest))})", (min(rest), *rest)))
    await db.batch(stmts)


def _digits(s):
    return "".join(ch for ch in s["phone"] or "" if ch.isdigit())[-9:]


def suggest(rows):
    """Turli guruhlarda yozilgan, hali bog'lanmagan bitta odam bo'lishi mumkin bo'lganlar.
    -> [{"rows": [...], "on": {id}, "clash": bool}]; telefoni ham bir xillari oldindan belgilanadi."""
    from .hisobot import same_person
    words = {s["id"]: norm(f"{s['last_name']} {s['first_name']}").split() for s in rows}
    root = {s["id"]: s["id"] for s in rows}

    def find(i):
        while root[i] != i:
            i = root[i]
        return i
    first, phones = {}, {}
    for s in rows:
        for k in (("odam", key(s)), ("ism", " ".join(sorted(words[s["id"]])))):
            root[find(s["id"])] = find(first.setdefault(k, s["id"]))
        if len(_digits(s)) == 9:
            phones.setdefault(_digits(s), []).append(s)
    for same in phones.values():  # imlosi biroz boshqacha, lekin telefoni bir xil
        for i, a in enumerate(same):
            for b in same[i + 1:]:
                if same_person(words[a["id"]], words[b["id"]]):
                    root[find(b["id"])] = find(a["id"])
    clusters = {}
    for s in rows:
        clusters.setdefault(find(s["id"]), []).append(s)
    out = []
    for c in clusters.values():
        if heads(c) < 2 or len({s["group_id"] for s in c}) < 2:
            continue
        clash = len({s["group_id"] for s in c}) < len(c)
        ph = [_digits(s) for s in c]
        on = set() if clash else {s["id"] for s, d in zip(c, ph) if len(d) == 9 and ph.count(d) > 1}
        # Bir nechta har xil telefon juftligi bo'lsa, qaysilari birga ekanini xodim hal qiladi.
        if len({_digits(s) for s in c if s["id"] in on}) > 1:
            on = set()
        if len({key(s) for s in c if s["id"] in on}) < 2:
            on = set()
        out.append({"rows": c, "on": on, "clash": clash})
    return sorted(out, key=lambda x: (not x["on"], x["clash"], x["rows"][0]["last_name"], x["rows"][0]["first_name"]))
