"""Opens whatever a message carries, in the form a model can use: an image, a transcript, the text of a
document, or a description when the file itself is no use."""
import re
import urllib.error

from mcp.server.fastmcp.utilities.types import Audio, Image

from . import db, documents, media, transcribe
from .shared import place

IMAGE_LIMIT = 5 * 1024 * 1024
FILE_LIMIT = 25 * 1024 * 1024
PAGE = 30000
MAX_NAME = 120
AUDIO_FORMATS = {"audio/ogg": "ogg", "audio/mpeg": "mpeg", "audio/mp4": "mp4", "audio/aac": "aac"}
SUFFIXES = {"ogg": ".ogg", "mpeg": ".mp3", "mp4": ".m4a", "aac": ".aac"}


class Unavailable(Exception):
    pass


def fetch(it, limit):
    """The file of a message: from the Mac if WhatsApp downloaded it, otherwise from WhatsApp's media
    server, which keeps files for a few weeks."""
    if it.size and it.size > limit:
        raise Unavailable(f"The file has {db.size(it.size)}, more than the {limit // 1048576} MB this server opens.")
    data = db.read_local(it.path, limit)
    if data:
        return data
    if not it.url:
        raise Unavailable("The file is not on this Mac and has no server link.")
    try:
        return media.download(it.url, it.key, it.kind, limit)
    except urllib.error.HTTPError as e:
        if e.code in (403, 404, 410):
            raise Unavailable(f"WhatsApp no longer has this file on its server (HTTP {e.code}).")
        raise Unavailable(f"Download failed: HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError) as e:
        raise Unavailable(f"Download failed: {e}")
    except media.MediaError as e:
        raise Unavailable(f"Could not open the file: {e}")


def preview(it):
    data = db.read_local(it.thumb)
    try:
        return Image(data=data, format=media.image_format(data)) if data else None
    except media.MediaError:
        return None


def facts(it):
    parts = [db.clock(it.duration) if it.duration and it.kind in (db.VIDEO, db.AUDIO, db.GIF) else "",
             db.size(it.size) if it.size else ""]
    return ", ".join(p for p in parts if p)


def file_name(it):
    """WhatsApp keeps a document's name in the message text and its caption in the title, or the other way round."""
    for value in (it.text, it.title):
        value = (value or "").strip()
        if len(value) <= MAX_NAME and re.search(r"\.\w{1,5}$", value) and "\n" not in value:
            return value
    return "document"


def image(it, what):
    try:
        data = fetch(it, IMAGE_LIMIT)
        return Image(data=data, format=media.image_format(data))
    except (Unavailable, media.MediaError) as e:
        reason = str(e) if isinstance(e, Unavailable) else f"Could not show the {what}: {e}."
        small = preview(it)
        return [f"{reason} This is the small preview kept on the Mac.", small] if small else reason


def video(it):
    small = preview(it)
    about = f"A {db.TYPES[it.kind]} ({facts(it)}). Videos can't be played here"
    return [about + "; this is its preview frame.", small] if small else about + ", and there is no preview on this Mac."


def audio(it, transcriber):
    kind = AUDIO_FORMATS.get((it.mime or "").split(";")[0].strip(), "ogg")
    if not transcriber:
        about = f"Audio ({facts(it)}). This server has no transcriber set up (WA_MCP_TRANSCRIBE)"
        try:
            return [about + ", so here is the audio itself.", Audio(data=fetch(it, IMAGE_LIMIT), format=kind)]
        except Unavailable as e:
            return f"{about}. {e}"
    data = fetch(it, FILE_LIMIT)
    try:
        return f"Transcript of the audio ({facts(it)}):\n{transcribe.run(transcriber, data, SUFFIXES[kind])}"
    except transcribe.TranscribeError as e:
        return f"Could not transcribe the audio ({facts(it)}): {e}."


def document(it, page):
    name = file_name(it)
    head = f"{name} ({', '.join(p for p in (it.mime, facts(it)) if p)})"
    if (it.mime or "").startswith("image/"):
        return image(it, "image")
    data = fetch(it, FILE_LIMIT)
    try:
        text = documents.text(data, it.mime, name)
    except documents.Unreadable as e:
        return f"{head}: {e}."
    if text is None:
        return f"{head}: this kind of file can't be read as text here."
    pages = max(1, -(-len(text) // PAGE))
    page = max(1, min(page, pages))
    more = f" Ask for page {page + 1} to continue." if page < pages else ""
    return f"# {head}, page {page} of {pages}.{more}\n{text[(page - 1) * PAGE:page * PAGE]}"


def location(it):
    if it.lat is None or it.lon is None:
        return "This location has no coordinates on this Mac."
    return "Location: " + place(it.lat, it.lon, it.name)


def contact(it):
    name, phones = db.vcard(it.mime)
    return f"Contact card: {name or it.name or 'no name'}, {', '.join(phones) or 'no phone number'}"


def link(it, message):
    found = db.link(message)
    if not found:
        return (it.text or "").strip() or "This link has no preview."
    url, title, summary = found
    about = "\n".join(p for p in (url, title, summary) if p)
    small = preview(it)
    return [about, small] if small else about


def get(message, page=1, transcriber=None):
    """What the tool returns: text, an image, or a list mixing both."""
    it = db.item(message)
    try:
        if it.kind == db.PHOTO:
            return image(it, "photo")
        if it.kind == db.STICKER:
            return image(it, "sticker")
        if it.kind in (db.VIDEO, db.GIF):
            return video(it)
        if it.kind == db.AUDIO:
            return audio(it, transcriber)
        if it.kind == db.DOCUMENT:
            return document(it, page)
    except Unavailable as e:
        return str(e)
    if it.kind == db.LOCATION:
        return location(it)
    if it.kind == db.CONTACT:
        return contact(it)
    if it.kind == db.LINK:
        return link(it, message)
    raise db.NotFound(f"Message #{message} is a {db.TYPES.get(it.kind, 'system')} message, with nothing to open.")
