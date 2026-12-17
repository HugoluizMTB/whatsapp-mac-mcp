"""Views over many chats at once: what is unread, who is waiting, what arrived, what was said to me."""
import time

from . import db, proto
from .db import COLS, CONTENT, EPOCH, FROM, NotFound, label, when

SHOWS = ("recent", "unread", "waiting_for_me", "waiting_for_them")
STATUS = {1: "sent", 6: "delivered", 8: "read"}
SNIPPET = 80
SCAN = 20000
ME = set()
SCANNED = []


def ago(seconds):
    minutes = max(0, int(seconds // 60))
    if minutes >= 1440:
        return f"{minutes // 1440}d"
    return f"{minutes // 60}h" if minutes >= 60 else f"{minutes}m"


def list_chats(show, n, days):
    if show not in SHOWS:
        raise NotFound(f"Unknown view {show!r}. Use one of: {', '.join(SHOWS)}.")
    c = db.connect()
    if show in ("recent", "unread"):
        return recent(c, n, show == "unread")
    return waiting(c, n, days, mine=show == "waiting_for_them")


def recent(c, n, only_unread):
    """Chats by latest activity: people and groups, not channels, broadcast lists or statuses. WhatsApp
    pins a chat by moving its ZLASTMESSAGEDATE past the year 3000, so the date shown and sorted by is the
    one of the last message."""
    where = f"where {db.CHATS['all']}" + (" and s.ZUNREADCOUNT<>0" if only_unread else "")
    total = c.execute(f"select count(*) from ZWACHATSESSION s {where}").fetchone()[0]
    if not total:
        return "No unread chats." if only_unread else "No chats found."
    rows = c.execute(f"select s.Z_PK, s.ZPARTNERNAME, s.ZCONTACTJID, {db.LAST}, s.ZUNREADCOUNT, s.ZARCHIVED, "
                     f"s.ZLASTMESSAGEDATE>? from ZWACHATSESSION s {where} order by 4 desc limit ?", (db.PINNED, n)).fetchall()
    out = [f"# {total} {'unread chats' if only_unread else 'chats'}, showing the {len(rows)} most recent"]
    for pk, name, jid, last, count, archived, pinned in rows:
        out.append(f"#{pk}  {name}  ({label(jid)}, last {when(last)}{db.unread(count)}"
                   f"{', pinned' if pinned else ''}{', archived' if archived else ''})")
    return "\n".join(out)


def waiting(c, n, days, mine):
    """One-to-one chats whose last message, within `days`, is theirs (I owe a reply) or mine (they do).
    SQLite fills the other columns from the row that holds max(), which is that last message."""
    now = time.time() - EPOCH
    rows = c.execute(
        "select s.Z_PK, s.ZPARTNERNAME, m.ZISFROMME, max(m.ZMESSAGEDATE), m.ZMESSAGESTATUS, s.ZUNREADCOUNT, s.ZARCHIVED "
        "from ZWAMESSAGE m join ZWACHATSESSION s on s.Z_PK=m.ZCHATSESSION "
        f"where m.ZMESSAGEDATE>=? and m.ZMESSAGETYPE in {CONTENT} and {db.CONTACT_CHAT} "
        "group by s.Z_PK order by 4 desc", (now - days * 86400,)).fetchall()
    rows = [r for r in rows if bool(r[2]) == mine]
    if not rows:
        return f"Nobody is waiting for {'their' if mine else 'your'} reply in the last {days} days."
    out = [f"# {len(rows)} chats where the last message is {'yours' if mine else 'theirs'}, in the last {days} days"
           + (f", showing the {n} most recent" if len(rows) > n else "")]
    for pk, name, _, date, status, count, archived in rows[:n]:
        state = f", {STATUS[status]}" if mine and status in STATUS else ""
        out.append(f"#{pk}  {name}  ({'you' if mine else 'they'} wrote {when(date)}, {ago(now - date)} ago"
                   f"{state}{db.unread(count)}{', archived' if archived else ''})")
    return "\n".join(out)


def whats_new(since, n, chats):
    """Messages since a moment, grouped by chat, for the chats where somebody else wrote."""
    c = db.connect()
    start = db.start(since)
    theirs = f"select ZCHATSESSION from ZWAMESSAGE where ZISFROMME=0 and ZMESSAGEDATE>=? and ZMESSAGETYPE in {CONTENT}"
    rows = c.execute(f"select {COLS}, m.ZCHATSESSION, s.ZCONTACTJID, s.ZUNREADCOUNT {FROM}"
                     f"where m.ZMESSAGEDATE>=? and m.ZMESSAGETYPE in {CONTENT} and {db.scope(chats)} "
                     f"and m.ZCHATSESSION in ({theirs}) order by m.ZMESSAGEDATE desc limit ?", (start, start, n + 1)).fetchall()
    cut = len(rows) > n
    grouped = {}
    for r in rows[:n]:
        grouped.setdefault(r[11], []).append(r)
    period = f"since {when(start)} (now {when(time.time() - EPOCH)})"
    if not grouped:
        return f"Nothing new {period}."
    names = db.sender_names(c)
    out = [f"# {sum(len(rs) for rs in grouped.values())} messages in {len(grouped)} chats {period}"]
    for pk, rs in grouped.items():
        out.append(f"\n# {rs[0][9]} (#{pk}), {label(rs[0][12])}{db.unread(rs[0][13])}")
        out += [db.line(r, names) for r in rs[::-1]]
    if cut:
        out.append(f"\nOnly the latest {n} messages fit. Ask again with a shorter span or a bigger n for the rest.")
    return "\n".join(out)


def search(text, n, since, chats):
    """Messages containing a text, in every chat."""
    needle = db.fold(text or "").strip()
    if len(needle) < 2:
        raise NotFound("Give at least two characters to search for.")
    c = db.connect()
    q, p = f"select {COLS}, m.ZCHATSESSION {FROM}where instr(fold(m.ZTEXT), ?)>0 and {db.scope(chats)}", [needle]
    if since:
        q += " and m.ZMESSAGEDATE>=?"; p.append(db.start(since))
    rows = c.execute(q + " order by m.ZMESSAGEDATE desc limit ?", p + [n]).fetchall()
    if not rows:
        return "No messages match."
    names = db.sender_names(c)
    return "\n".join([f"# {len(rows)} messages with {text!r}, newest last"]
                     + [f"[{r[9]} #{r[11]}] " + db.line(r, names) for r in rows[::-1]])


def quoting_me(c, rows):
    """{message: text of my message it replies to} for rows that end with (chat, metadata), and the JIDs
    those replies call me by. WhatsApp doesn't store my own JID anywhere obvious, but a reply names the
    author of what it quotes."""
    quotes = {r[0]: proto.quoted(r[-1]) for r in rows}
    ids = sorted({q for q in quotes.values() if q})
    mine = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        mine.update({(stanza, chat): text or "" for stanza, chat, text in c.execute(
            "select ZSTANZAID, ZCHATSESSION, ZTEXT from ZWAMESSAGE where ZISFROMME=1 and ZSTANZAID in "
            f"({','.join('?' * len(part))})", part)})
    replies = {r[0]: mine[quotes[r[0]], r[-2]] for r in rows if (quotes[r[0]], r[-2]) in mine}
    return replies, {jid for r in rows if r[0] in replies and (jid := proto.author(r[-1]))}


def my_jids(c, found):
    """I can go by more than one JID (a LID and a phone number), so besides what the period asked for
    shows, the latest messages of all time are scanned, once per run of the server."""
    ME.update(found)
    if SCANNED:
        return ME
    SCANNED.append(True)
    rows = c.execute("select m.Z_PK, m.ZCHATSESSION, i.ZMETADATA from ZWAMESSAGE m join ZWAMEDIAITEM i on i.Z_PK=m.ZMEDIAITEM "
                     "where m.ZISFROMME=0 and i.ZMETADATA is not null order by m.Z_PK desc limit ?", (SCAN,)).fetchall()
    ME.update(quoting_me(c, rows)[1])
    return ME


def replies_to_me(since, n):
    """What others wrote in groups in reply to a message of mine, or mentioning me."""
    c = db.connect()
    start = db.start(since)
    rows = c.execute(f"select {COLS}, m.ZCHATSESSION, i.ZMETADATA {FROM}where m.ZISFROMME=0 and m.ZMESSAGEDATE>=? "
                     f"and i.ZMETADATA is not null and {db.CHATS['groups']} order by m.ZMESSAGEDATE desc limit ?",
                     (start, SCAN)).fetchall()
    replies, found = quoting_me(c, rows)
    me = my_jids(c, found)
    mentions = {r[0] for r in rows if me.intersection(proto.mentions(r[-1]))}
    rows = [r for r in rows if r[0] in replies or r[0] in mentions][:n]
    if not rows:
        return f"No replies to you or mentions of you in groups since {when(start)}."
    names = db.sender_names(c)
    out = [f"# {len(rows)} replies and mentions in groups, newest last"]
    for r in rows[::-1]:
        out.append(f"[{r[9]} #{r[11]}] " + db.line(r, names) + (" (mentions you)" if r[0] in mentions else ""))
        if r[0] in replies:
            said = replies[r[0]].replace("\n", " / ")
            said = said[:SNIPPET] + "…" if len(said) > SNIPPET else said
            out.append(f"    in reply to your message: {said or '(not text)'}")
    return "\n".join(out)


def read_receipts(chat, n):
    """Delivery and read state of my latest messages in one chat."""
    c = db.connect()
    pk, name, jid = db.resolve(c, chat)
    rows = c.execute(f"select {COLS}, m.ZMESSAGESTATUS, (select ZRECEIPTINFO from ZWAMESSAGEINFO where Z_PK=m.ZMESSAGEINFO) "
                     f"{FROM}where m.ZCHATSESSION=? and m.ZISFROMME=1 and m.ZMESSAGETYPE in {CONTENT} "
                     "order by m.ZMESSAGEDATE desc limit ?", (pk, n)).fetchall()
    if not rows:
        return f"You have no messages in {name} (#{pk})."
    group = label(jid) == "group"
    out = [f"# {name} (#{pk}), your last {len(rows)} messages"]
    for r in rows[::-1]:
        state = STATUS.get(r[11], "state unknown")
        if group:
            total, read = proto.receipts(r[12])
            if total:
                state = f"read by all {total}" if read == total else f"read by {read} of {total}"
        out.append(f"{db.line(r, {})}  → {state}")
    if not group:
        out.append("A contact who turned read receipts off never shows as read, and neither do yours to them if you turned them off.")
    return "\n".join(out)
