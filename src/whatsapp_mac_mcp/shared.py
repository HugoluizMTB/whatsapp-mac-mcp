"""What was shared in chats, by kind: links, files, places and contact cards."""
from . import db
from .db import COLS, FROM, NotFound

KINDS = {"photos": db.PHOTO, "videos": db.VIDEO, "audio": db.AUDIO, "contacts": db.CONTACT,
         "locations": db.LOCATION, "documents": db.DOCUMENT}
LINK = ("d.ZCONTENT1, d.ZTITLE", "join ZWAMESSAGEDATAITEM d on d.ZMESSAGE=m.Z_PK ")
FILE = ("i.ZTITLE, i.ZFILESIZE, i.ZVCARDNAME, i.ZVCARDSTRING, i.ZLATITUDE, i.ZLONGITUDE", "")


def place(lat, lon, name=None):
    return f"{lat:.6f},{lon:.6f}" + (f" ({name})" if name else "") + f" https://maps.google.com/?q={lat:.6f},{lon:.6f}"


def detail(kind, r):
    title, size, name, card, lat, lon = r[12:18]
    if kind == db.DOCUMENT:
        parts = [title if title and title not in (r[4] or "") else "", db.size(size) if size else ""]
        return ", ".join(p for p in parts if p)
    if kind == db.LOCATION and lat is not None and lon is not None:
        return place(lat, lon, name)
    if kind == db.CONTACT:
        full, phones = db.vcard(card)
        return f"{full or name or ''}: {', '.join(phones) or 'no number'}"
    return ""


def shared_items(kind, chat, since, n):
    if kind != "links" and kind not in KINDS:
        raise NotFound(f"Unknown kind {kind!r}. Use one of: links, {', '.join(KINDS)}.")
    c = db.connect()
    where, p = ([], []) if kind == "links" else (["m.ZMESSAGETYPE=?"], [KINDS[kind]])
    if chat:
        pk, name, _ = db.resolve(c, chat)
        where.append("m.ZCHATSESSION=?"); p.append(pk)
    else:
        where.append(db.CHATS["all"])
    if since:
        where.append("m.ZMESSAGEDATE>=?"); p.append(db.start(since))
    extra, join = LINK if kind == "links" else FILE
    rows = c.execute(f"select {COLS}, m.ZCHATSESSION, {extra} {FROM}{join}where {' and '.join(where)} "
                     "order by m.ZMESSAGEDATE desc limit ?", p + [n]).fetchall()
    where_text = f" in {name} (#{pk})" if chat else ""
    if not rows:
        return f"No {kind} found{where_text}."
    names = db.sender_names(c)
    out = [f"# {len(rows)} {kind}{where_text}, newest last"]
    for r in rows[::-1]:
        prefix = "" if chat else f"[{r[9]} #{r[11]}] "
        if kind == "links":
            title = f"  ({r[13]})" if r[13] else ""
            out.append(f"{prefix}{db.when(r[1])}  {db.speaker(r, names)}: {r[12]}{title} [link #{r[0]}]")
        else:
            extra = detail(KINDS[kind], r)
            out.append(prefix + db.line(r, names) + (f"  {extra}" if extra else ""))
    if kind not in ("contacts", "locations"):
        out.append("Open one with get_media and the number after #.")
    return "\n".join(out)
