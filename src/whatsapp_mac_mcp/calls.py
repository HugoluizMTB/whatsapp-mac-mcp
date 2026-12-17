"""Call history. WhatsApp Desktop keeps it in a database of its own, and only for the last few weeks."""
import os
import sqlite3

from . import db
from .db import NotFound, clock, when


def describe(incoming, missed, video, duration, who):
    kind = "video call" if video else "call"
    if incoming and missed:
        return f"missed {kind} from {who}"
    if incoming:
        return f"{kind} from {who}, {clock(duration)}" if duration else f"{kind} from {who}, not answered here"
    return f"{kind} to {who}, {clock(duration)}" if duration else f"{kind} to {who}, not answered"


def list_calls(n, missed, since):
    if not os.path.exists(db.CALLS):
        raise NotFound("WhatsApp has no call history on this Mac.")
    c = db.connect()
    names = db.people(c)
    groups = dict(c.execute("select ZCONTACTJID, ZPARTNERNAME from ZWACHATSESSION where ZCONTACTJID like '%@g.us'"))
    q, p = ("select e.Z_PK, e.ZDATE, e.ZDURATION, e.ZGROUPJIDSTRING, a.ZINCOMING, a.ZMISSED, a.ZVIDEO, "
            "e.ZGROUPCALLCREATORUSERJIDSTRING "
            "from ZWACDCALLEVENT e join ZWAAGGREGATECALLEVENT a on a.Z_PK=e.Z1CALLEVENTS where 1"), []
    if missed:
        q += " and a.ZINCOMING=1 and a.ZMISSED=1"
    if since:
        q += " and e.ZDATE>=?"; p.append(db.start(since))
    with sqlite3.connect(f"file:{db.CALLS}?mode=ro", uri=True) as calls:
        rows = calls.execute(q + " order by e.ZDATE desc limit ?", p + [n]).fetchall()
        out = []
        for pk, date, duration, group, incoming, was_missed, video, creator in rows[::-1]:
            others = [jid for (jid,) in calls.execute(
                "select ZJIDSTRING from ZWACDCALLEVENTPARTICIPANT where Z1PARTICIPANTS=?", (pk,))]
            if not others and incoming and creator:
                others = [creator]  # some calls only record who started them
            who = ", ".join(db.person(names, jid) for jid in others) or "unknown"
            where = f" (group {groups.get(group, group.split('@')[0])})" if group else ""
            out.append(f"{when(date)}  {describe(incoming, was_missed, video, duration, who)}{where}")
    if not out:
        return "No missed calls." if missed else "No calls."
    return "\n".join([f"# {len(out)} {'missed calls' if missed else 'calls'}, newest last"] + out)
