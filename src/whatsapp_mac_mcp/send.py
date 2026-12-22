import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time

from . import db

SHORTCUT = os.environ.get("WA_MCP_SHORTCUT", "WA Enviar")
MAX_TEXT = 4000
PER_HOUR = 20
sent = []


def phone(c, jid, name):
    if jid.endswith("@s.whatsapp.net"):
        return "+" + jid.split("@")[0]
    if jid.endswith("@lid") and os.path.exists(db.CONTACTS):
        with sqlite3.connect(f"file:{db.CONTACTS}?mode=ro", uri=True) as a:
            row = a.execute("select ZWHATSAPPID from ZWAADDRESSBOOKCONTACT where ZLID=? and ZWHATSAPPID is not null",
                            (jid,)).fetchone()
        if row:
            return "+" + row[0].split("@")[0]
    d = db.digits(name)
    if re.sub(r"[^\d+]", "", name).startswith("+") and len(d) >= 10:
        return "+" + d
    raise db.NotFound(f"Could not find the phone number of {name}. Send it a message from WhatsApp once, or use the number instead of the name.")


def last_mine(c, pk):
    return c.execute("select coalesce(max(Z_PK), 0) from ZWAMESSAGE where ZCHATSESSION=? and ZISFROMME=1", (pk,)).fetchone()[0]


def confirmed(pk, after, text, wait=15):
    end = time.time() + wait
    while time.time() < end:
        c = db.connect()
        row = c.execute("select ZTEXT from ZWAMESSAGE where ZCHATSESSION=? and ZISFROMME=1 and Z_PK>? "
                        "order by Z_PK desc limit 1", (pk, after)).fetchone()
        c.close()
        if row and (row[0] or "").strip() == text.strip():
            return True
        time.sleep(1)
    return False


def send(chat, text):
    text = (text or "").strip()
    if not text:
        raise db.NotFound("Empty message.")
    if len(text) > MAX_TEXT:
        raise db.NotFound(f"Message too long ({len(text)} characters, max {MAX_TEXT}).")
    now = time.time()
    sent[:] = [t for t in sent if now - t < 3600]
    if len(sent) >= PER_HOUR:
        raise db.NotFound(f"Already sent {PER_HOUR} messages in the last hour. Try again later.")
    c = db.connect()
    pk, name, jid = db.resolve(c, chat)
    jid = jid or ""
    if jid.endswith("@g.us"):
        raise db.NotFound(f"{name} is a group. Sending to groups is not supported yet.")
    to = phone(c, jid, name)
    before = last_mine(c, pk)
    c.close()
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump({"to": to, "text": text}, fh, ensure_ascii=False)
        path = fh.name
    try:
        r = subprocess.run(["shortcuts", "run", SHORTCUT, "-i", path], check=False, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise db.NotFound(f"The shortcut \"{SHORTCUT}\" did not finish in 60 s. Check WhatsApp before trying again.")
    finally:
        os.unlink(path)
    if r.returncode != 0:
        raise db.NotFound(f"The shortcut \"{SHORTCUT}\" failed: {(r.stderr or r.stdout).strip()[:300]}")
    sent.append(now)
    if confirmed(pk, before, text):
        return f"Sent to {name} ({to}). It is in the chat (#{pk})."
    return f"The shortcut ran for {name} ({to}), but the message is not in the chat yet. Check WhatsApp before sending again."
