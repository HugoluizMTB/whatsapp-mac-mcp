"""A miniature WhatsApp Desktop on disk: the tables and columns the server reads, and nothing else."""
import os
import sqlite3
import time

import pytest

from whatsapp_mac_mcp import db, inbox

CHAT_SCHEMA = """
create table ZWACHATSESSION (Z_PK integer primary key, ZPARTNERNAME, ZCONTACTJID, ZLASTMESSAGEDATE, ZLASTMESSAGE,
    ZUNREADCOUNT default 0, ZARCHIVED default 0, ZGROUPINFO);
create table ZWAMESSAGE (Z_PK integer primary key, ZCHATSESSION, ZGROUPMEMBER, ZMEDIAITEM, ZMESSAGEINFO, ZMESSAGEDATE,
    ZISFROMME default 0, ZMESSAGETYPE default 0, ZTEXT, ZSTARRED default 0, ZMESSAGESTATUS default 0, ZSTANZAID);
create table ZWAMEDIAITEM (Z_PK integer primary key, ZMEDIALOCALPATH, ZMEDIAURL, ZMEDIAKEY, ZXMPPTHUMBPATH, ZVCARDSTRING,
    ZFILESIZE, ZMOVIEDURATION, ZTITLE, ZVCARDNAME, ZLATITUDE, ZLONGITUDE, ZMETADATA);
create table ZWAGROUPMEMBER (Z_PK integer primary key, ZCHATSESSION, ZCONTACTNAME, ZMEMBERJID, ZISACTIVE default 1,
    ZISADMIN default 0);
create table ZWAGROUPINFO (Z_PK integer primary key, ZCREATIONDATE, ZCREATORJID);
create table ZWAGROUPMEMBERSCHANGE (Z_PK integer primary key, ZCHANGEDATE, ZGROUPJID, ZMEMBERJIDS);
create table ZWAPROFILEPUSHNAME (ZJID, ZPUSHNAME);
create table ZWAMESSAGEINFO (Z_PK integer primary key, ZRECEIPTINFO);
create table ZWAMESSAGEDATAITEM (Z_PK integer primary key, ZMESSAGE, ZINDEX default 0, ZCONTENT1, ZTITLE, ZSUMMARY);
"""
CALL_SCHEMA = """
create table ZWAAGGREGATECALLEVENT (Z_PK integer primary key, ZINCOMING, ZMISSED, ZVIDEO);
create table ZWACDCALLEVENT (Z_PK integer primary key, Z1CALLEVENTS, ZDATE, ZDURATION, ZGROUPJIDSTRING,
    ZGROUPCALLCREATORUSERJIDSTRING);
create table ZWACDCALLEVENTPARTICIPANT (Z_PK integer primary key, Z1PARTICIPANTS, ZJIDSTRING);
"""
MEDIA_COLUMNS = {"path": "ZMEDIALOCALPATH", "url": "ZMEDIAURL", "key": "ZMEDIAKEY", "thumb": "ZXMPPTHUMBPATH",
                 "mime": "ZVCARDSTRING", "size": "ZFILESIZE", "duration": "ZMOVIEDURATION", "title": "ZTITLE",
                 "name": "ZVCARDNAME", "lat": "ZLATITUDE", "lon": "ZLONGITUDE", "metadata": "ZMETADATA"}
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def pb(*pairs):
    """Encodes (field, value) pairs as a protobuf message: ints as varints, bytes and str length-delimited."""
    def varint(n):
        out = bytearray()
        while True:
            out.append((n & 0x7F) | (0x80 if n > 0x7F else 0))
            n >>= 7
            if not n:
                return bytes(out)
    out = b""
    for field, value in pairs:
        if isinstance(value, int):
            out += varint(field << 3) + varint(value)
        else:
            value = value.encode() if isinstance(value, str) else value
            out += varint((field << 3) | 2) + varint(len(value)) + value
    return out


class World:
    def __init__(self, root):
        self.media = str(root / "Message")
        os.makedirs(self.media)
        self.paths = {name: str(root / f"{name}.sqlite") for name in ("chats", "calls", "contacts")}
        self.db = sqlite3.connect(self.paths["chats"], isolation_level=None)
        self.db.executescript(CHAT_SCHEMA)
        self.calls = sqlite3.connect(self.paths["calls"], isolation_level=None)
        self.calls.executescript(CALL_SCHEMA)
        self.contacts = sqlite3.connect(self.paths["contacts"], isolation_level=None)
        self.contacts.execute("create table ZWAADDRESSBOOKCONTACT (ZFULLNAME, ZWHATSAPPID, ZLID)")
        self.stanza = 0

    def at(self, minutes_ago):
        return time.time() - db.EPOCH - minutes_ago * 60

    def insert(self, conn, table, **values):
        marks = ",".join("?" * len(values))
        return conn.execute(f"insert into {table} ({','.join(values)}) values ({marks})", list(values.values())).lastrowid

    def chat(self, name, jid, unread=0, archived=0, pinned=False, created=None, creator=None):
        info = self.insert(self.db, "ZWAGROUPINFO", ZCREATIONDATE=created, ZCREATORJID=creator) if jid.endswith("@g.us") else None
        pk = self.insert(self.db, "ZWACHATSESSION", ZPARTNERNAME=name, ZCONTACTJID=jid, ZUNREADCOUNT=unread,
                         ZARCHIVED=archived, ZGROUPINFO=info)
        self.pinned = getattr(self, "pinned", set()) | ({pk} if pinned else set())
        return pk

    def member(self, chat, name, jid, admin=0, active=1):
        return self.insert(self.db, "ZWAGROUPMEMBER", ZCHATSESSION=chat, ZCONTACTNAME=name, ZMEMBERJID=jid,
                           ZISADMIN=admin, ZISACTIVE=active)

    def message(self, chat, text=None, me=0, kind=0, minutes_ago=0, member=None, status=0, stanza=None, receipt=None,
                **media):
        item = self.insert(self.db, "ZWAMEDIAITEM", **{MEDIA_COLUMNS[k]: v for k, v in media.items()}) if media else None
        info = self.insert(self.db, "ZWAMESSAGEINFO", ZRECEIPTINFO=receipt) if receipt is not None else None
        self.stanza += 1
        date = self.at(minutes_ago)
        pk = self.insert(self.db, "ZWAMESSAGE", ZCHATSESSION=chat, ZGROUPMEMBER=member, ZMEDIAITEM=item, ZMESSAGEINFO=info,
                         ZMESSAGEDATE=date, ZISFROMME=me, ZMESSAGETYPE=kind, ZTEXT=text, ZMESSAGESTATUS=status,
                         ZSTANZAID=stanza or f"3EB0{self.stanza:012X}")
        shown = db.PINNED + 1000 if chat in self.pinned else date
        self.db.execute("update ZWACHATSESSION set ZLASTMESSAGE=?, ZLASTMESSAGEDATE=? where Z_PK=?", (pk, shown, chat))
        return pk

    def file(self, relative, data):
        full = os.path.join(self.media, relative)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as fh:
            fh.write(data)
        return relative

    def call(self, jid, minutes_ago=0, duration=0, incoming=1, missed=0, video=0, group=None, creator=None):
        agg = self.insert(self.calls, "ZWAAGGREGATECALLEVENT", ZINCOMING=incoming, ZMISSED=missed, ZVIDEO=video)
        event = self.insert(self.calls, "ZWACDCALLEVENT", Z1CALLEVENTS=agg, ZDATE=self.at(minutes_ago), ZDURATION=duration,
                            ZGROUPJIDSTRING=group, ZGROUPCALLCREATORUSERJIDSTRING=creator)
        if jid:
            self.insert(self.calls, "ZWACDCALLEVENTPARTICIPANT", Z1PARTICIPANTS=event, ZJIDSTRING=jid)


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path)
    monkeypatch.setattr(db, "DB", w.paths["chats"])
    monkeypatch.setattr(db, "CALLS", w.paths["calls"])
    monkeypatch.setattr(db, "CONTACTS", w.paths["contacts"])
    monkeypatch.setattr(db, "MEDIA", w.media)
    inbox.ME.clear()
    inbox.SCANNED.clear()
    return w
