import json
import os
import time
from datetime import date, timedelta

from . import db
from .auth import write_private


class Favorites:
    def __init__(self, home):
        self.path = os.path.join(home, "favorites.json")

    def load(self):
        try:
            with open(self.path) as fh:
                return json.load(fh)
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    def save(self, items):
        write_private(self.path, json.dumps(items, ensure_ascii=False, indent=2))

    def add(self, chat, note=None):
        pk, name, jid = db.resolve(db.connect(), chat)
        items = [f for f in self.load() if f["id"] != pk]
        items.append({"id": pk, "name": name, "jid": jid, "note": note or "", "added": int(time.time())})
        self.save(items)
        return f"Added {name} (#{pk}) to favorites" + (f" with note: {note}" if note else "") + f". {len(items)} favorites now."

    def remove(self, chat):
        items = self.load()
        key = db.fold(chat).lstrip("#")
        keep = [f for f in items if str(f["id"]) != key and db.fold(f["name"]) != key]
        if len(keep) == len(items):
            return f"{chat} is not in your favorites."
        self.save(keep)
        return f"Removed {chat} from favorites. {len(keep)} left."

    def list(self):
        items = self.load()
        if not items:
            return "No favorites yet. Ask to add someone, e.g. \"add Ana to my favorites\"."
        return "\n".join(f"#{f['id']}  {f['name']}" + (f"  ({f['note']})" if f["note"] else "") for f in items)

    def recent(self, days, n):
        items = self.load()
        if not items:
            return self.list()
        since = (date.today() - timedelta(days=max(1, days) - 1)).isoformat()
        out = []
        for f in items:
            parts = [db.read_chat(str(f["id"]), n, since=since)]
            if (f["jid"] or "").endswith("@s.whatsapp.net"):
                groups = db.messages_from(f["jid"].split("@")[0], n, since=since)
                if groups:
                    parts.append(f"# {f['name']} in groups\n{groups}")
            out += [p for p in parts if p]
        return "\n\n".join(out) or f"Nothing from your favorites since {since}."
