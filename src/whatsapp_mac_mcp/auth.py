import asyncio
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import time
from importlib.resources import files
from string import Template
from urllib.parse import urlparse

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from .factors import write_private

SCOPE = "whatsapp"
ACCESS_TTL = 3600
REFRESH_TTL = 30 * 86400
CODE_TTL = 120
REQUEST_TTL = 600
MAX_TRIES = 5
FAIL_DELAY = 1.0
MAX_CLIENTS = 50
MAX_REQUESTS = 20
CALLBACK_RE = re.compile(r"^(https://claude\.ai/api/mcp/auth_callback|http://(localhost|127\.0\.0\.1)(:\d+)?/callback)$")

STATIC = files("whatsapp_mac_mcp") / "static"
LOGIN = Template(STATIC.joinpath("login.html").read_text())
MESSAGE = Template(STATIC.joinpath("message.html").read_text())
SETUP = Template(STATIC.joinpath("setup.html").read_text())
ERROR_ICON = STATIC.joinpath("error-icon.svg").read_text().strip()
CHECK_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>'



def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def extra_callbacks(value):
    """Parse WA_MCP_CALLBACKS: exact https redirect URIs for MCP clients other than Claude."""
    uris = value.replace(",", " ").split()
    for uri in uris:
        u = urlparse(uri)
        if u.scheme != "https" or not u.hostname or u.fragment or "*" in uri:
            raise ValueError(f"{uri!r} is not an exact https:// URL")
    return frozenset(uris)


def origin(uri):
    u = urlparse(uri)
    return f"{u.scheme}://{u.netloc}"


def requester(redirect_uri):
    host = urlparse(str(redirect_uri)).hostname or ""
    if host == "claude.ai":
        return "Claude (claude.ai)"
    if host in ("localhost", "127.0.0.1"):
        return "Claude Code on this Mac"
    return html.escape(host or "an unknown app")


def page(template, status=200, form_action=(), **values):
    nonce = secrets.token_urlsafe(16)
    targets = " ".join(["'self'", "https://claude.ai", *form_action, "http://localhost:*", "http://127.0.0.1:*"])
    csp = (f"default-src 'none'; img-src 'self'; style-src 'self'; script-src 'nonce-{nonce}'; "
           f"form-action {targets}; base-uri 'none'; frame-ancestors 'none'")
    return HTMLResponse(template.substitute(nonce=nonce, **values), status_code=status, headers={
        "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": csp})


class Provider:
    def __init__(self, home, resource, login_url, password, password_hint, factors, callbacks=frozenset(), token="", sends=False):
        self.path = os.path.join(home, "oauth.json")
        self.resource = resource
        self.login_url = login_url
        self.password = password
        self.password_hint = password_hint
        self.callbacks = callbacks
        self.form_action = sorted({origin(u) for u in callbacks})
        self.token = token
        self.sends = sends
        self.factors = factors
        self.requests = {}
        self.codes = {}
        try:
            with open(self.path) as fh:
                state = json.load(fh)
        except (FileNotFoundError, json.JSONDecodeError):
            state = {}
        self.clients = state.get("clients", {})
        self.access = state.get("access", {})
        self.refresh = state.get("refresh", {})

    def save(self):
        now = time.time()
        self.access = {k: v for k, v in self.access.items() if v["exp"] > now}
        self.refresh = {k: v for k, v in self.refresh.items() if v["exp"] > now}
        write_private(self.path, json.dumps({"clients": self.clients, "access": self.access, "refresh": self.refresh}))

    async def get_client(self, client_id):
        c = self.clients.get(client_id)
        return OAuthClientInformationFull.model_validate(c["info"]) if c else None

    async def register_client(self, client_info):
        uris = [str(u) for u in client_info.redirect_uris or []]
        if not uris or not all(CALLBACK_RE.match(u) or u in self.callbacks for u in uris):
            raise RegistrationError(
                "invalid_redirect_uri",
                "Only Claude's callback, localhost /callback URLs and the URLs in WA_MCP_CALLBACKS are allowed. "
                f"Got: {' '.join(uris)[:300] or 'none'}")
        if len(self.clients) >= MAX_CLIENTS:
            self.save()
            live = {t["client_id"] for t in (*self.access.values(), *self.refresh.values())}
            idle = sorted((c["at"], k) for k, c in self.clients.items() if k not in live)
            if len(self.clients) - len(idle) >= MAX_CLIENTS:
                raise RegistrationError("invalid_client_metadata", "Too many connected apps. Revoke one and try again.")
            for _, k in idle[:len(self.clients) - MAX_CLIENTS + 1]:
                del self.clients[k]
        self.clients[client_info.client_id] = {"info": client_info.model_dump(mode="json"), "at": time.time()}
        self.save()

    async def authorize(self, client, params: AuthorizationParams):
        if params.resource and params.resource.rstrip("/") != self.resource:
            raise AuthorizeError("invalid_request", "This server does not issue tokens for that resource")
        now = time.time()
        self.requests = {k: v for k, v in self.requests.items() if v["exp"] > now}
        if len(self.requests) >= MAX_REQUESTS:
            raise AuthorizeError("temporarily_unavailable", "Too many pending sign-ins. Try again in a few minutes.")
        key = secrets.token_urlsafe(24)
        self.requests[key] = {"client_id": client.client_id, "params": params, "exp": now + REQUEST_TTL, "tries": 0}
        return f"{self.login_url}?request={key}"

    async def load_authorization_code(self, client, authorization_code):
        code = self.codes.get(authorization_code)
        return code if code and code.client_id == client.client_id else None

    async def exchange_authorization_code(self, client, authorization_code):
        self.codes.pop(authorization_code.code, None)
        return self.issue(client.client_id, authorization_code.scopes)

    async def load_refresh_token(self, client, refresh_token):
        r = self.refresh.get(digest(refresh_token))
        if not r or not r.get("mfa") or r["client_id"] != client.client_id or r["exp"] < time.time():
            return None
        return RefreshToken(token=refresh_token, client_id=r["client_id"], scopes=r["scopes"], expires_at=r["exp"],
                            resource=self.resource)

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        self.refresh.pop(digest(refresh_token.token), None)
        return self.issue(client.client_id, scopes or refresh_token.scopes)

    async def load_access_token(self, token):
        if self.token and hmac.compare_digest(token.encode(), self.token.encode()):
            return AccessToken(token=token, client_id="static-token", scopes=[SCOPE], resource=self.resource)
        a = self.access.get(digest(token))
        if not a or not a.get("mfa") or a["exp"] < time.time():
            return None
        return AccessToken(token=token, client_id=a["client_id"], scopes=a["scopes"], expires_at=a["exp"],
                           resource=self.resource)

    async def revoke_token(self, token):
        d = digest(token.token)
        self.access.pop(d, None)
        self.refresh.pop(d, None)
        self.save()

    def issue(self, client_id, scopes):
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = int(time.time())
        self.access[digest(access)] = {"client_id": client_id, "scopes": scopes, "exp": now + ACCESS_TTL, "mfa": True}
        self.refresh[digest(refresh)] = {"client_id": client_id, "scopes": scopes, "exp": now + REFRESH_TTL, "mfa": True}
        self.save()
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=ACCESS_TTL, refresh_token=refresh,
                          scope=" ".join(scopes))

    def pending(self, key):
        r = self.requests.get(key or "")
        return r if r and r["exp"] > time.time() else None

    def login_page(self, key, req, error=""):
        return page(
            LOGIN, status=400 if error else 200, form_action=self.form_action, request=html.escape(key, quote=True),
            requester=requester(req["params"].redirect_uri), pass_hint=self.password_hint,
            options=html.escape(self.factors.login_options(req), quote=True),
            title="Allow Claude to read and send on your WhatsApp" if self.sends else "Allow Claude to read your WhatsApp",
            send_line=f'<li class="yes">{CHECK_ICON}Send text messages to your contacts</li>\n' if self.sends else "",
            cannot="Send to groups, delete or change anything" if self.sends else "Send, delete or change anything",
            invalid=' aria-invalid="true" aria-describedby="err"' if error else "",
            error=f'<p class="e" id="err" role="alert">{ERROR_ICON}<span>{html.escape(error)}</span></p>' if error else "")

    def expired(self):
        return page(MESSAGE, status=400, title="This sign-in link expired",
                    message="Go back to Claude and connect the WhatsApp connector again.")

    async def login(self, request: Request):
        if not self.factors.ready():
            return page(MESSAGE, status=503, title="Sign-in isn't set up yet",
                        message="On the Mac running the server, run whatsapp-mac-mcp setup and open the link it prints.")
        if request.method == "GET":
            key = request.query_params.get("request", "")
            req = self.pending(key)
            return self.login_page(key, req) if req else self.expired()
        form = await request.form()
        key, given = str(form.get("request", "")), str(form.get("password", ""))
        code, credential = str(form.get("code", "")), str(form.get("passkey", ""))
        req = self.pending(key)
        if not req:
            return self.expired()
        password_ok = hmac.compare_digest(given.encode(), self.password.encode())
        if not (password_ok and self.factors.verify_login(req, code, credential)):
            await asyncio.sleep(FAIL_DELAY)
            req["tries"] += 1
            if req["tries"] >= MAX_TRIES:
                self.requests.pop(key, None)
                return page(MESSAGE, status=400, title="Too many failed tries",
                            message="Go back to Claude and connect again to get a new sign-in link.")
            return self.login_page(key, req, "The password, the code or the passkey isn't right. Check them and try again.")
        self.requests.pop(key, None)
        params = req["params"]
        code = secrets.token_urlsafe(32)
        self.codes = {k: v for k, v in self.codes.items() if v.expires_at > time.time()}
        self.codes[code] = AuthorizationCode(
            code=code, scopes=sorted(set(params.scopes or []) | {SCOPE}), expires_at=time.time() + CODE_TTL,
            client_id=req["client_id"], code_challenge=params.code_challenge, redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly, resource=self.resource)
        return RedirectResponse(construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state),
                                status_code=302)


async def setup(factors, request: Request):
    token = request.query_params.get("token", "")
    s, st = factors.setup_state(token)
    if not st:
        return page(MESSAGE, status=400, title="This setup link expired",
                    message="On the Mac running the server, run whatsapp-mac-mcp setup again.")
    error = ""
    if request.method == "POST":
        form = await request.form()
        error = factors.finish_setup(s, st, str(form.get("code", "")), str(form.get("passkey", "")))
        if not error:
            return page(MESSAGE, title="Sign-in is set up",
                        message="Next time Claude connects, sign in with the password, the authenticator code and this passkey.")
        s, st = factors.setup_state(token)
        if not st:
            return page(MESSAGE, status=400, title="This setup link expired",
                        message="On the Mac running the server, run whatsapp-mac-mcp setup again.")
    return page(SETUP, status=400 if error else 200, qr=factors.setup_qr(st),
                options=html.escape(factors.registration_options(s, st), quote=True),
                error=f'<p class="e" id="err" role="alert">{ERROR_ICON}<span>{html.escape(error)}</span></p>' if error else "")
