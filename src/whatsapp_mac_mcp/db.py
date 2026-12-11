import os
import re
import sqlite3
import unicodedata
from collections import namedtuple
from datetime import datetime

BASE = os.path.expanduser("~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared")
DB = os.path.join(BASE, "ChatStorage.sqlite")
MEDIA = os.path.join(BASE, "Message")
CONTACTS = os.path.join(BASE, "ContactsV2.sqlite")
ME = os.environ.get("WA_MCP_ME", "Me")
EPOCH = 978307200
PHOTO = 1
MAX_LOCAL = 5 * 1024 * 1024
Photo = namedtuple("Photo", "path url key")
TYPES = {0: "text", 1: "photo", 2: "video", 3: "audio", 4: "contact", 5: "location", 6: "event",
         7: "link", 8: "document", 11: "gif", 14: "deleted", 15: "sticker"}


class NotFound(Exception):
    pass


def fold(s):
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()


def digits(s):
    return re.sub(r"\D", "", s or "")


def connect():
    if not os.path.exists(DB):
        raise NotFound("WhatsApp Desktop database not found. Is WhatsApp Desktop installed, and does this process have Full Disk Access?")
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    c.create_function("fold", 1, fold)
    return c


def when(v):
    return datetime.fromtimestamp(v + EPOCH).strftime("%Y-%m-%d %H:%M") if v else "-"


def day(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d").timestamp() - EPOCH
    except ValueError:
        raise NotFound(f"Invalid date {s!r}, use YYYY-MM-DD.")


def chats(c, term):
    if term.isdigit() and len(term) < 7:
        return c.execute("select Z_PK, ZPARTNERNAME, ZCONTACTJID, ZLASTMESSAGEDATE from ZWACHATSESSION where Z_PK=?",
                         (int(term),)).fetchall()
    d, f = digits(term), fold(term)
    rows = c.execute("select Z_PK, ZPARTNERNAME, ZCONTACTJID, ZLASTMESSAGEDATE from ZWACHATSESSION "
                     "where ZCONTACTJID not like '%status%' "
                     "order by ZLASTMESSAGEDATE desc").fetchall()
    if not d:
        return [r for r in rows if f in fold(r[1])]
    if len(d) < 8:
        return []
    known = address_book(term)

    def number(r):
        jid = r[2] or ""
        if jid in known:
            return True
        if jid.endswith("@lid"):
            return d[-8:] in digits(r[1] or "")
        return d[-8:] in digits(jid.split("@")[0])
    return [r for r in rows if number(r)]


def sender_names(c):
    names = {}
    for jid, n in c.execute("select ZJID, ZPUSHNAME from ZWAPROFILEPUSHNAME"):
        if jid and n:
            names[jid] = n
    for jid, n in c.execute("select ZCONTACTJID, ZPARTNERNAME from ZWACHATSESSION "
                            "where ZCONTACTJID like '%@s.whatsapp.net' or ZCONTACTJID like '%@lid.status'"):
        if jid and n:
            names[jid.removesuffix(".status")] = n
    return names


def address_book(term):
    if not os.path.exists(CONTACTS):
        return set()
    f, d = fold(term), digits(term)
    out = set()
    with sqlite3.connect(f"file:{CONTACTS}?mode=ro", uri=True) as c:
        for full, wa_id, lid in c.execute("select ZFULLNAME, ZWHATSAPPID, ZLID from ZWAADDRESSBOOKCONTACT"):
            if (len(d) >= 8 and d[-8:] in digits((wa_id or "").split("@")[0])) or (not d and f and f in fold(full)):
                out |= {j for j in (wa_id, lid) if j}
    return out


def members(c, term):
    names = sender_names(c)
    known = address_book(term)
    f, d = fold(term), digits(term)
    target = {fold(r[1]) for r in chats(c, term)} if d else set()
    out = []
    for pk, jid, chat in c.execute("select g.Z_PK, g.ZMEMBERJID, s.ZPARTNERNAME from ZWAGROUPMEMBER g "
                                   "join ZWACHATSESSION s on s.Z_PK=g.ZCHATSESSION"):
        n = fold(names.get(jid or "", ""))
        if jid in known or (d and ((len(d) >= 8 and d[-8:] in digits((jid or "").split("@")[0])) or (n and n in target))) \
                or (not d and n and f in n):
            out.append((pk, chat))
    return out


def media_state(path):
    return "on this Mac" if path and os.path.isfile(os.path.join(MEDIA, path)) else "not downloaded"


def line(row, names):
    pk, dt, me, typ, text, gname, gjid, mpath, starred, chat = row
    who = ME if me else (gname or names.get(gjid or "", "") or (gjid or "").split("@")[0] or chat)
    kind = TYPES.get(typ, f"type {typ}")
    body = (text or "").replace("\n", " / ")
    extra = ""
    if typ not in (0, 6, 7, 14) or mpath:
        extra = f" [{kind} #{pk}: {media_state(mpath)}]"
    elif typ != 0:
        extra = f" [{kind}]"
    return f"{when(dt)}  {who}: {body}{extra}{' ★' if starred else ''}"


SELECT = ("select m.Z_PK, m.ZMESSAGEDATE, m.ZISFROMME, m.ZMESSAGETYPE, m.ZTEXT, "
          "g.ZCONTACTNAME, g.ZMEMBERJID, i.ZMEDIALOCALPATH, m.ZSTARRED, s.ZPARTNERNAME "
          "from ZWAMESSAGE m join ZWACHATSESSION s on s.Z_PK=m.ZCHATSESSION "
          "left join ZWAGROUPMEMBER g on g.Z_PK=m.ZGROUPMEMBER left join ZWAMEDIAITEM i on i.Z_PK=m.ZMEDIAITEM ")


def find_chats(term):
    c = connect()
    rs = chats(c, term)
    out = []
    for pk, name, jid, last in rs[:30]:
        n = c.execute("select count(*) from ZWAMESSAGE where ZCHATSESSION=?", (pk,)).fetchone()[0]
        group = (jid or "").endswith("@g.us")
        num = "" if group or (jid or "").endswith("@lid") else " +" + (jid or "").split("@")[0]
        out.append(f"#{pk}  {name}{num}  ({'group' if group else 'contact'}, {n} messages, last {when(last)})")
    groups = sorted({chat for _, chat in members(c, term) if chat})
    if groups:
        out.append("Also a member of: " + "; ".join(groups[:20]))
    return "\n".join(out) or "No chats found."


def resolve(c, chat):
    rs = chats(c, chat)
    if not rs:
        raise NotFound("No chat found. Try find_chats first.")
    if len(rs) > 1 and not chat.isdigit():
        exact = [r for r in rs if fold(r[1]) == fold(chat)]
        if len(exact) != 1:
            raise NotFound("More than one chat matches, pick one by #id:\n" + "\n".join(
                f"#{pk}  {name}  (last {when(last)})" for pk, name, _, last in rs[:20]))
        rs = exact
    return rs[0][:3]


def read_chat(chat, n, since=None, until=None, text=None):
    c = connect()
    pk, name, _ = resolve(c, chat)
    q, p = SELECT + "where m.ZCHATSESSION=?", [pk]
    if since:
        q += " and m.ZMESSAGEDATE>=?"; p.append(day(since))
    if until:
        q += " and m.ZMESSAGEDATE<?"; p.append(day(until) + 86400)
    if text:
        q += " and fold(m.ZTEXT) like ?"; p.append(f"%{fold(text)}%")
    q += " order by m.ZMESSAGEDATE desc limit ?"; p.append(n)
    rows = c.execute(q, p).fetchall()[::-1]
    if not rows and since:
        return ""
    names = sender_names(c)
    return "\n".join([f"# {name} (#{pk}), {len(rows)} messages"] + [line(r, names) for r in rows])


def messages_from(person, n, since=None):
    c = connect()
    ids = [pk for pk, _ in members(c, person)]
    if not ids:
        return "" if since else "Nobody with that name or number in your groups."
    q = SELECT + f"where m.ZGROUPMEMBER in ({','.join('?' * len(ids))})"
    p = list(ids)
    if since:
        q += " and m.ZMESSAGEDATE>=?"; p.append(day(since))
    q += " order by m.ZMESSAGEDATE desc limit ?"; p.append(n)
    names = sender_names(c)
    out = "\n".join(f"[{r[9]}] " + line(r, names) for r in c.execute(q, p).fetchall()[::-1])
    return out or ("" if since else "No messages.")


def photo(message):
    row = connect().execute("select m.ZMESSAGETYPE, i.ZMEDIALOCALPATH, i.ZMEDIAURL, i.ZMEDIAKEY from ZWAMESSAGE m "
                            "join ZWAMEDIAITEM i on i.Z_PK=m.ZMEDIAITEM where m.Z_PK=?", (message,)).fetchone()
    if not row:
        raise NotFound("Message has no media.")
    kind, path, url, key = row
    if kind != PHOTO:
        raise NotFound(f"Message #{message} is a {TYPES.get(kind, kind)}, not a photo.")
    if not path and not url:
        raise NotFound("Photo is not on this Mac and has no server link.")
    return Photo(path, url, key)


def read_local(path):
    if not path:
        return None
    root = os.path.realpath(MEDIA)
    full = os.path.realpath(os.path.join(MEDIA, path))
    if not full.startswith(root + os.sep) or not os.path.isfile(full) or os.path.getsize(full) > MAX_LOCAL:
        return None
    with open(full, "rb") as fh:
        return fh.read()
