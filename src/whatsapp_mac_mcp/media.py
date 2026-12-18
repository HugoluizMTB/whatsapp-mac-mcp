import hashlib
import hmac
import urllib.request
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAX_BYTES = 5 * 1024 * 1024
KEY_INFO = {1: b"WhatsApp Image Keys", 2: b"WhatsApp Video Keys", 3: b"WhatsApp Audio Keys", 8: b"WhatsApp Document Keys",
            15: b"WhatsApp Image Keys"}
USER_AGENT = "whatsapp-mac-mcp"
FORMATS = ((b"\xff\xd8\xff", "jpeg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"GIF8", "gif"))


class MediaError(Exception):
    pass


def check_url(url):
    u = urlparse(url or "")
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not (host == "whatsapp.net" or host.endswith(".whatsapp.net")):
        raise MediaError("the file's address is not a WhatsApp media server")
    return url


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, check_url(newurl))


OPENER = urllib.request.build_opener(SafeRedirect)


def image_format(data):
    for magic, name in FORMATS:
        if data.startswith(magic):
            return name
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    raise MediaError("not an image format Claude can show")


def media_key(blob):
    if not blob or len(blob) < 34 or blob[0] != 0x0A or blob[1] != 32:
        raise MediaError("this message has no media key")
    return bytes(blob[2:34])


def unpad(data):
    n = data[-1] if data else 0
    if not 1 <= n <= 16 or data[-n:] != bytes([n]) * n:
        raise MediaError("file did not decrypt cleanly")
    return data[:-n]


def download(url, blob, kind, limit=MAX_BYTES):
    check_url(url)
    keys = HKDF(algorithm=hashes.SHA256(), length=112, salt=None, info=KEY_INFO[kind]).derive(media_key(blob))
    iv, cipher_key, mac_key = keys[:16], keys[16:48], keys[48:80]
    with OPENER.open(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=30) as r:
        data = r.read(limit + 11)
    if len(data) > limit + 10:
        raise MediaError(f"file is larger than {limit // (1024 * 1024)} MB")
    body, mac = data[:-10], data[-10:]
    if len(body) % 16 or not hmac.compare_digest(hmac.new(mac_key, iv + body, hashlib.sha256).digest()[:10], mac):
        raise MediaError("file does not match its key")
    decryptor = Cipher(algorithms.AES(cipher_key), modes.CBC(iv)).decryptor()
    return unpad(decryptor.update(body) + decryptor.finalize())
