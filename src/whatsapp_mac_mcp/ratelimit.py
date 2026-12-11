import hashlib
import time

MAX_KEYS = 1000
LIMITS = {
    "register": (5, 3600),
    "login": (20, 60),
    "token": (30, 60),
    "mcp": (120, 60),
    "anon": (60, 60),
    "other": (120, 60),
}
GROUPS = {"/register": "register", "/authorize": "login", "/login": "login", "/token": "token", "/revoke": "token"}


class Bucket:
    __slots__ = ("at", "tokens")

    def __init__(self, size):
        self.tokens = float(size)
        self.at = time.monotonic()

    def take(self, size, period):
        now = time.monotonic()
        self.tokens = min(size, self.tokens + (now - self.at) * size / period)
        self.at = now
        if self.tokens < 1:
            return (1 - self.tokens) * period / size
        self.tokens -= 1
        return 0


class RateLimit:
    def __init__(self, app):
        self.app = app
        self.buckets = {}

    def key(self, scope):
        path = scope["path"].rstrip("/") or "/"
        if path in GROUPS:
            return GROUPS[path]
        if path == "/mcp":
            auth = dict(scope["headers"]).get(b"authorization", b"")
            if auth.lower().startswith(b"bearer "):
                return "mcp:" + hashlib.sha256(auth[7:].strip()).hexdigest()
            return "anon"
        return "other"

    def prune(self):
        now = time.monotonic()
        for k, b in list(self.buckets.items()):
            size, period = LIMITS[k.split(":")[0]]
            if b.tokens + (now - b.at) * size / period >= size:
                del self.buckets[k]

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        key = self.key(scope)
        size, period = LIMITS[key.split(":")[0]]
        if key not in self.buckets and len(self.buckets) >= MAX_KEYS:
            self.prune()
        if key not in self.buckets and len(self.buckets) >= MAX_KEYS:
            wait = 1
        else:
            wait = self.buckets.setdefault(key, Bucket(size)).take(size, period)
        if not wait:
            return await self.app(scope, receive, send)
        await send({"type": "http.response.start", "status": 429,
                    "headers": [(b"content-type", b"text/plain"), (b"retry-after", str(int(wait) + 1).encode())]})
        await send({"type": "http.response.body", "body": b"Too many requests, try again shortly.\n"})
