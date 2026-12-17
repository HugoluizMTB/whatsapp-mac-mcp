"""Who is in a group, who runs it and who left."""
from . import db
from .db import NotFound, when

MAX_MEMBERS = 150
MAX_LEFT = 15


def group_info(chat):
    c = db.connect()
    pk, name, jid = db.resolve(c, chat)
    if db.label(jid) != "group":
        raise NotFound(f"{name} (#{pk}) is a one-to-one chat, not a group.")
    names = db.people(c)
    created, creator, messages, last, unread = c.execute(
        "select g.ZCREATIONDATE, g.ZCREATORJID, (select count(*) from ZWAMESSAGE where ZCHATSESSION=s.Z_PK), "
        f"{db.LAST}, s.ZUNREADCOUNT from ZWACHATSESSION s left join ZWAGROUPINFO g on g.Z_PK=s.ZGROUPINFO "
        "where s.Z_PK=?", (pk,)).fetchone()
    rows = c.execute("select ZCONTACTNAME, ZMEMBERJID, ZISADMIN, ZISACTIVE from ZWAGROUPMEMBER where ZCHATSESSION=?",
                     (pk,)).fetchall()
    for member, mjid, _, _ in rows:
        if member and mjid:
            names.setdefault(mjid, member)
    rows = [r[:3] for r in rows if r[3]]
    people = sorted(((not admin, db.fold(member or names.get(mjid or "", "")), member or db.person(names, mjid), admin)
                     for member, mjid, admin in rows))
    out = [f"# {name} (#{pk})",
           f"Created {when(created)}" + (f" by {db.person(names, creator)}" if creator else ""),
           f"{messages} messages on this Mac, last {when(last)}{db.unread(unread)}",
           f"{len(people)} other members, {sum(1 for p in people if p[3])} of them admins:"]
    out += [f"  {who}{' (admin)' if admin else ''}" for _, _, who, admin in people[:MAX_MEMBERS]]
    if len(people) > MAX_MEMBERS:
        out.append(f"  and {len(people) - MAX_MEMBERS} more")
    left = c.execute("select ZCHANGEDATE, ZMEMBERJIDS from ZWAGROUPMEMBERSCHANGE where ZGROUPJID=? "
                     "order by ZCHANGEDATE desc limit ?", (jid, MAX_LEFT)).fetchall()
    if left:
        out.append("Left or were removed:")
        out += [f"  {when(date)}  {db.person(names, member)}" for date, member in left]
    return "\n".join(out)
