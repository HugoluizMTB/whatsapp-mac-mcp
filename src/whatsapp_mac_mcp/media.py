import hashlib
import hmac
import urllib.request

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAX_BYTES = 5 * 1024 * 1024
KEY_INFO = {1: b"WhatsApp Image Keys", 2: b"WhatsApp Video Keys", 3: b"WhatsApp Audio Keys", 8: b"WhatsApp Document Keys"}
USER_AGENT = "whatsapp-mac-mcp"
FORMATS = ((b"\xff\xd8\xff", "jpeg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"GIF8", "gif"))


class MediaError(Exception):
    pass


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


def download(url, blob, kind):
    keys = HKDF(algorithm=hashes.SHA256(), length=112, salt=None, info=KEY_INFO[kind]).derive(media_key(blob))
    iv, cipher_key, mac_key = keys[:16], keys[16:48], keys[48:80]
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=30) as r:
        data = r.read(MAX_BYTES + 11)
    if len(data) > MAX_BYTES + 10:
        raise MediaError("file is larger than 5 MB")
    body, mac = data[:-10], data[-10:]
    if len(body) % 16 or not hmac.compare_digest(hmac.new(mac_key, iv + body, hashlib.sha256).digest()[:10], mac):
        raise MediaError("file does not match its key")
    decryptor = Cipher(algorithms.AES(cipher_key), modes.CBC(iv)).decryptor()
    return unpad(decryptor.update(body) + decryptor.finalize())
