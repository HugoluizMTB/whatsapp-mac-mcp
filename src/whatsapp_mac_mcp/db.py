import os
import re
import sqlite3
import time
import unicodedata
from collections import namedtuple
from datetime import datetime

BASE = os.path.expanduser("~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared")
DB = os.path.join(BASE, "ChatStorage.sqlite")
MEDIA = os.path.join(BASE, "Message")
CONTACTS = os.path.join(BASE, "ContactsV2.sqlite")
CALLS = os.path.join(BASE, "CallHistory.sqlite")
ME = os.environ.get("WA_MCP_ME", "Me")
EPOCH = 978307200
PHOTO, VIDEO, AUDIO, CONTACT, LOCATION, LINK, DOCUMENT, GIF, STICKER = 1, 2, 3, 4, 5, 7, 8, 11, 15
MAX_LOCAL = 5 * 1024 * 1024
# mime is ZVCARDSTRING: the MIME type of a file, or the whole vCard when the message is a contact card.
Item = namedtuple("Item", "kind text path url key thumb mime size duration title name lat lon")
TYPES = {0: "text", 1: "photo", 2: "video", 3: "audio", 4: "contact", 5: "location", 6: "event",
         7: "link", 8: "document", 11: "gif", 14: "deleted", 15: "sticker"}
FILES = (PHOTO, VIDEO, AUDIO, DOCUMENT, GIF, STICKER)
# What a person wrote or sent. Leaves out group events, deleted messages and WhatsApp's system notices.
CONTENT = "(0,1,2,3,4,5,7,8,11,15)"
CONTACT_CHAT = "(s.ZCONTACTJID like '%@s.whatsapp.net' or s.ZCONTACTJID like '%@lid')"
CHATS = {"contacts": CONTACT_CHAT, "groups": "s.ZCONTACTJID like '%@g.us'",
         "all": f"(s.ZCONTACTJID like '%@g.us' or {CONTACT_CHAT})"}
SPANS = {"m": 60, "h": 3600, "d": 86400}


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


def start(s):
    """Start of a period: YYYY-MM-DD, YYYY-MM-DD HH:MM, or a span back from now such as 90m, 12h or 3d."""
    s = (s or "").strip()
    span = re.fullmatch(r"(\d+)\s*([mhd])", s.lower())
    if span:
        return time.time() - int(span[1]) * SPANS[span[2]] - EPOCH
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).timestamp() - EPOCH
        except ValueError:
            pass
    raise NotFound(f"Invalid time {s!r}. Use YYYY-MM-DD, YYYY-MM-DD HH:MM, or a span back from now like 2h or 3d.")


def scope(chats):
    if chats not in CHATS:
        raise NotFound(f"Unknown chats filter {chats!r}. Use all, contacts or groups.")
    return CHATS[chats]


def clock(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def size(n):
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


def label(jid):
    return "group" if (jid or "").endswith("@g.us") else "contact"


# Pinned chats carry a far-future ZLASTMESSAGEDATE, so read the newest message instead.
LAST_SESSION = ("coalesce((select max(m.ZMESSAGEDATE) from ZWAMESSAGE m where m.ZCHATSESSION = ZWACHATSESSION.Z_PK), "
        "ZLASTMESSAGEDATE)")


def chats(c, term):
    if term.startswith("#") and term[1:].isdigit():
        term = term[1:]
    if term.isdigit() and len(term) < 7:
        return c.execute("select Z_PK, ZPARTNERNAME, ZCONTACTJID, " + LAST_SESSION + " from ZWACHATSESSION where Z_PK=?",
                         (int(term),)).fetchall()
    d, f = digits(term), fold(term)
    rows = c.execute("select Z_PK, ZPARTNERNAME, ZCONTACTJID, " + LAST_SESSION + " from ZWACHATSESSION "
                     "where ZCONTACTJID not like '%status%' "
                     "order by 4 desc").fetchall()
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


def people(c):
    """Best name known for each JID: the address book, then the chat's name, then the name the person set."""
    names = sender_names(c)
    for jid, n in c.execute("select ZCONTACTJID, ZPARTNERNAME from ZWACHATSESSION where ZCONTACTJID like '%@lid'"):
        if jid and n:
            names[jid] = n
    if os.path.exists(CONTACTS):
        with sqlite3.connect(f"file:{CONTACTS}?mode=ro", uri=True) as book:
            for full, wa_id, lid in book.execute("select ZFULLNAME, ZWHATSAPPID, ZLID from ZWAADDRESSBOOKCONTACT"):
                for jid in (wa_id, lid):
                    if jid and full:
                        names[jid] = full
    return names


def person(names, jid):
    jid = jid or ""
    user = jid.split("@")[0]
    return names.get(jid) or ("+" + user if jid.endswith("@s.whatsapp.net") else user) or "someone"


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


def speaker(row, names):
    me, gname, gjid, chat = row[2], row[5], row[6], row[9]
    return ME if me else (gname or names.get(gjid or "", "") or (gjid or "").split("@")[0] or chat)


def line(row, names):
    pk, dt, me, typ, text, gname, gjid, mpath, starred, chat, duration = row[:11]
    kind = TYPES.get(typ, f"type {typ}")
    body = (text or "").replace("\n", " / ")
    extra = ""
    if typ in FILES or mpath:
        length = f"{clock(duration)}, " if duration and typ in (VIDEO, AUDIO) else ""
        extra = f" [{kind} #{pk}: {length}{media_state(mpath)}]"
    elif typ in (CONTACT, LOCATION, LINK):
        extra = f" [{kind} #{pk}]"
    elif typ != 0:
        extra = f" [{kind}]"
    return f"{when(dt)}  {speaker(row, names)}: {body}{extra}{' ★' if starred else ''}"


# Queries add their own columns after COLS; line() and speaker() only read the first eleven.
COLS = ("m.Z_PK, m.ZMESSAGEDATE, m.ZISFROMME, m.ZMESSAGETYPE, m.ZTEXT, g.ZCONTACTNAME, g.ZMEMBERJID, "
        "i.ZMEDIALOCALPATH, m.ZSTARRED, s.ZPARTNERNAME, i.ZMOVIEDURATION")
FROM = ("from ZWAMESSAGE m join ZWACHATSESSION s on s.Z_PK=m.ZCHATSESSION "
        "left join ZWAGROUPMEMBER g on g.Z_PK=m.ZGROUPMEMBER left join ZWAMEDIAITEM i on i.Z_PK=m.ZMEDIAITEM ")
SELECT = f"select {COLS} {FROM}"


def unread(n):
    """WhatsApp stores a chat the user marked as unread by hand as a negative count."""
    if not n:
        return ""
    return ", marked unread" if n < 0 else f", {n} unread"


LAST = "coalesce((select ZMESSAGEDATE from ZWAMESSAGE where Z_PK=s.ZLASTMESSAGE), s.ZLASTMESSAGEDATE)"
PINNED = 32503680000 - EPOCH


def find_chats(term):
    c = connect()
    rs = chats(c, term)
    out = []
    for pk, name, jid, _ in rs[:30]:
        n, count, last = c.execute(f"select (select count(*) from ZWAMESSAGE where ZCHATSESSION=s.Z_PK), s.ZUNREADCOUNT, {LAST} "
                                   "from ZWACHATSESSION s where s.Z_PK=?", (pk,)).fetchone()
        num = " +" + (jid or "").split("@")[0] if (jid or "").endswith("@s.whatsapp.net") else ""
        out.append(f"#{pk}  {name}{num}  ({label(jid)}, {n} messages, last {when(last)}{unread(count)})")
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
        q += " and m.ZMESSAGEDATE>=?"; p.append(start(since))
    if until:
        q += " and m.ZMESSAGEDATE<?"; p.append(day(until) + 86400)
    if text:
        q += " and instr(fold(m.ZTEXT), ?)>0"; p.append(fold(text))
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
        q += " and m.ZMESSAGEDATE>=?"; p.append(start(since))
    q += " order by m.ZMESSAGEDATE desc limit ?"; p.append(n)
    names = sender_names(c)
    out = "\n".join(f"[{r[9]}] " + line(r, names) for r in c.execute(q, p).fetchall()[::-1])
    return out or ("" if since else "No messages.")


def item(message):
    """Everything the database keeps about what one message carries: file, preview, place or contact card."""
    row = connect().execute(
        "select m.ZMESSAGETYPE, m.ZTEXT, i.ZMEDIALOCALPATH, i.ZMEDIAURL, i.ZMEDIAKEY, i.ZXMPPTHUMBPATH, i.ZVCARDSTRING, "
        "i.ZFILESIZE, i.ZMOVIEDURATION, i.ZTITLE, i.ZVCARDNAME, i.ZLATITUDE, i.ZLONGITUDE "
        "from ZWAMESSAGE m left join ZWAMEDIAITEM i on i.Z_PK=m.ZMEDIAITEM where m.Z_PK=?", (message,)).fetchone()
    if not row:
        raise NotFound(f"There is no message #{message}.")
    return Item(*row)


def link(message):
    """(url, title, summary) of the first link WhatsApp previewed in a message."""
    return connect().execute("select ZCONTENT1, ZTITLE, ZSUMMARY from ZWAMESSAGEDATAITEM where ZMESSAGE=? "
                             "order by ZINDEX limit 1", (message,)).fetchone()


def vcard(card):
    """(name, phone numbers) from a contact card."""
    name, phones = "", []
    for raw in (card or "").splitlines():
        key, _, value = raw.partition(":")
        field = key.split(";")[0].split(".")[-1].upper()
        if field == "FN":
            name = value.strip()
        elif field == "TEL" and value.strip():
            phones.append(value.strip())
    return name, phones


def read_local(path, limit=MAX_LOCAL):
    if not path:
        return None
    root = os.path.realpath(MEDIA)
    full = os.path.realpath(os.path.join(MEDIA, path))
    if not full.startswith(root + os.sep) or not os.path.isfile(full) or os.path.getsize(full) > limit:
        return None
    with open(full, "rb") as fh:
        return fh.read()
