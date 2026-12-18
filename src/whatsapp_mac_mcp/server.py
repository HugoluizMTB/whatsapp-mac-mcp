import html
import os
import secrets
import sys
import urllib.error
from urllib.parse import urlparse

import uvicorn
from mcp.server.auth.settings import (
    AuthSettings,
    ClientRegistrationOptions,
    RevocationOptions,
)
from mcp.server.fastmcp import FastMCP, Image
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import FileResponse, Response

from . import db, media
from .auth import SCOPE, STATIC, Provider, extra_callbacks, write_private
from .favorites import Favorites
from .ratelimit import RateLimit

MAX_N = 200
MIN_PASSWORD = 16
MIN_TOKEN = 32
STATIC_FILES = {"banner.jpg", "icon.png", "favicon.png", "login.css"}


def load_password(home):
    env = os.environ.get("WA_MCP_PASSWORD", "")
    if env:
        if len(env) < MIN_PASSWORD:
            sys.exit(f"WA_MCP_PASSWORD must have at least {MIN_PASSWORD} characters.")
        return env, "It's the value of <code>WA_MCP_PASSWORD</code> on the Mac running the server."
    path = os.path.join(home, "password")
    if not os.path.exists(path):
        pw = secrets.token_urlsafe(18)
        write_private(path, pw)
        print(f"\nLogin password (shown once): {pw}\nSaved in {path}. Delete that file and restart to get a new one.\n",
              file=sys.stderr)
    with open(path) as fh:
        pw = fh.read().strip()
    shown = path.replace(os.path.expanduser("~"), "~", 1)
    return pw, f"It was printed when the server first started. Find it again on the Mac with <code>cat {html.escape(shown)}</code>"


def home_dir():
    home = os.path.expanduser(os.environ.get("WA_MCP_HOME", "~/.config/whatsapp-mac-mcp"))
    os.makedirs(home, mode=0o700, exist_ok=True)
    return home


def load_token(home):
    """Optional static bearer token for clients that can't do the OAuth sign-in. Off unless set."""
    env = os.environ.get("WA_MCP_TOKEN", "")
    path = os.path.join(home, "token")
    if env:
        token = env
    elif os.path.exists(path):
        with open(path) as fh:
            token = fh.read().strip()
    else:
        return ""
    if len(token) < MIN_TOKEN:
        sys.exit(f"The static token must have at least {MIN_TOKEN} characters.")
    return token


def new_token(home):
    path = os.path.join(home, "token")
    token = secrets.token_urlsafe(32)
    write_private(path, token)
    print(f"Static token: {token}\nSaved in {path}. Restart the server to use it. Delete that file and restart to turn it off.")


def create_app():
    port = int(os.environ.get("WA_MCP_PORT", "8765"))
    public = os.environ.get("WA_MCP_PUBLIC", f"http://127.0.0.1:{port}").rstrip("/")
    resource = public + "/mcp"
    home = home_dir()
    password, hint = load_password(home)
    try:
        callbacks = extra_callbacks(os.environ.get("WA_MCP_CALLBACKS", ""))
    except ValueError as e:
        sys.exit(f"WA_MCP_CALLBACKS: {e}")
    provider = Provider(home, resource, public + "/login", password, hint, callbacks, load_token(home))
    favorites = Favorites(home)
    local = [f"127.0.0.1:{port}", f"localhost:{port}"]

    mcp = FastMCP(
        os.environ.get("WA_MCP_NAME", "whatsapp"),
        stateless_http=True,
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=public,
            resource_server_url=resource,
            validate_token_resource=True,
            required_scopes=[SCOPE],
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=[SCOPE, "offline_access"], default_scopes=[SCOPE]),
            revocation_options=RevocationOptions(enabled=True),
        ),
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[urlparse(public).netloc, *local],
            allowed_origins=[public, "https://claude.ai", *(f"http://{h}" for h in local)],
        ),
    )

    def safe(fn, *args):
        try:
            return fn(*args)
        except db.NotFound as e:
            return str(e)

    @mcp.tool()
    def find_chats(term: str) -> str:
        """Find WhatsApp chats by contact name, group name or phone number. Returns #id, number, message count, last message date and the groups the person is in."""
        return safe(db.find_chats, term)

    @mcp.tool()
    def read_chat(chat: str, n: int = 60, since: str | None = None, until: str | None = None, text: str | None = None) -> str:
        """Read messages from one chat (name, #id or number), oldest first. since/until are YYYY-MM-DD; text filters by a snippet."""
        return safe(db.read_chat, chat, max(1, min(n, MAX_N)), since, until, text)

    @mcp.tool()
    def messages_from(person: str, n: int = 60, since: str | None = None) -> str:
        """Everything a person (name or number) sent across all your groups. since is YYYY-MM-DD."""
        return safe(db.messages_from, person, max(1, min(n, MAX_N)), since)

    @mcp.tool()
    def add_favorite(chat: str, note: str | None = None) -> str:
        """Save a contact or group (name, #id or number) to the user's favorites list kept by this server, with an optional note about who they are. Does not change anything in WhatsApp."""
        return safe(favorites.add, chat, note)

    @mcp.tool()
    def remove_favorite(chat: str) -> str:
        """Remove a contact or group (name or #id) from the favorites list."""
        return favorites.remove(chat)

    @mcp.tool()
    def list_favorites() -> str:
        """List the user's favorite contacts and groups with their notes."""
        return favorites.list()

    @mcp.tool()
    def favorites_recent(days: int = 1, n: int = 30) -> str:
        """What the favorites sent recently: their chats plus, for contacts, what they wrote in groups. days=1 means today."""
        return safe(favorites.recent, days, max(1, min(n, MAX_N)))

    @mcp.tool()
    def view_photo(message: int):
        """Show the photo of a message. Use the number after "photo #" in read_chat or messages_from output. Photos not downloaded on the Mac are fetched from WhatsApp's media server while they still exist there (a few weeks)."""
        try:
            found = db.photo(message)
        except db.NotFound as e:
            return str(e)
        try:
            data = db.read_local(found.path) or media.download(found.url, found.key, db.PHOTO)
            return Image(data=data, format=media.image_format(data))
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410):
                return f"WhatsApp no longer has this photo on its server (HTTP {e.code})."
            return f"Download failed: HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError) as e:
            return f"Download failed: {e}"
        except media.MediaError as e:
            return f"Could not open the photo: {e}"

    @mcp.custom_route("/login", methods=["GET", "POST"])
    async def login(request: Request):
        return await provider.login(request)

    @mcp.custom_route("/static/{name}", methods=["GET"])
    async def static(request: Request):
        name = request.path_params["name"]
        if name not in STATIC_FILES:
            return Response(status_code=404)
        return FileResponse(str(STATIC.joinpath(name)), headers={"Cache-Control": "public, max-age=86400"})

    return mcp, port, resource


def main():
    if sys.argv[1:] == ["new-token"]:
        return new_token(home_dir())
    mcp, port, resource = create_app()
    host = os.environ.get("WA_MCP_HOST", "127.0.0.1")
    print(f"WhatsApp MCP listening on http://{host}:{port}/mcp, public URL {resource}", file=sys.stderr)
    uvicorn.run(RateLimit(mcp.streamable_http_app()), host=host, port=port, log_level="warning", proxy_headers=False)


if __name__ == "__main__":
    main()
