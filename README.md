<p align="center"><img src="src/whatsapp_mac_mcp/static/banner.jpg" alt="" width="100%"></p>

# <img src="src/whatsapp_mac_mcp/static/icon.png" alt="" width="36" align="top"> whatsapp-mac-mcp

An MCP server that lets Claude read your WhatsApp chats straight from the WhatsApp Desktop app on your Mac. WhatsApp's database is opened read-only, so nothing is sent, changed or deleted, and there is no unofficial WhatsApp Web session that could get your number banned.

It works with Claude Code on the same Mac and, through an HTTPS tunnel, with claude.ai and the Claude desktop and mobile apps as a custom connector, behind an OAuth sign-in page.

## Tools

| Tool | What it does |
|---|---|
| `list_chats(show, n, days)` | Lists chats with `#id`, last message date and unread count, without any message text. `show` picks the view: `recent`, `unread` (only chats with unread messages), `waiting_for_me` (one-to-one chats where the last message is theirs) or `waiting_for_them` (where the last message is yours, with whether it was delivered or read) |
| `whats_new(since, n, chats)` | What arrived since a moment, across every chat, grouped by chat. `since` is a span back from now (`30m`, `12h`, `3d`), a date or a date and time |
| `find_chats(term)` | Finds chats by contact name, group name or phone number. Lists `#id`, message count, unread count, last message and the groups the person is in |
| `read_chat(chat, n, since, until, text)` | Reads the last `n` messages of a chat (name, `#id` or number), with an optional date range and text filter |
| `search_messages(text, n, since, chats)` | Searches every chat for a text, ignoring case and accents |
| `messages_from(person, n, since)` | Everything one person sent across all your groups |
| `replies_to_me(since, n)` | What people wrote in groups as a reply to one of your messages, or mentioning you with @ |
| `read_receipts(chat, n)` | Whether your latest messages in a chat were sent, delivered or read. In groups, how many members read each one |
| `shared_items(kind, chat, since, n)` | What was shared, in one chat or in all of them: `links` (with page title), `documents`, `photos`, `videos`, `audio`, `locations` or `contacts` |
| `get_media(message, page)` | Opens what a message carries: a photo or sticker as the image, a voice message as its transcript, a PDF, Word or text document as its text, a video as its preview frame, a location as coordinates, a contact card as name and numbers, a link as title and summary. See [Photos, audio and documents](#photos-audio-and-documents) |
| `group_info(chat)` | A group's creation date and creator, members and admins, and who left |
| `list_calls(n, missed, since)` | Your WhatsApp calls: who, when, direction and duration. `missed=true` keeps the ones you missed |
| `add_favorite(chat, note)` | Saves a contact or group to your favorites, with an optional note ("client, Atlas project") |
| `remove_favorite(chat)` | Takes it off the list |
| `list_favorites()` | Your favorites and their notes |
| `favorites_recent(days, n)` | What your favorites sent lately: their chats, plus what each favorite contact wrote in groups |

Favorites live in this server's own folder (`~/.config/whatsapp-mac-mcp/favorites.json`), not in WhatsApp.

Messages come back as plain lines:

```
2026-12-10 20:31  Ana: did the new build go out?
2026-12-10 20:34  Me: yes, it's on TestFlight [photo #48211: not downloaded]
```

Things you can ask:

- *"What did Ana say about the release in the dev group this week?"*
- *"Add Ana to my favorites, she's the client for the Atlas project."*
- *"Anything from my favorites today?"*
- *"Do I have unread chats? Who am I leaving without an answer?"*
- *"What came in over the last two hours?"*
- *"Did anyone reply to me or mention me in the groups this week?"*
- *"What does the voice message Ana just sent say?"*
- *"Summarize the PDF Bruno sent to the finance group."*
- *"Did Carla read my message? Did I miss any calls?"*
- *"Show me the photo Bruno sent yesterday."*

## Photos, audio and documents

WhatsApp Desktop only downloads a file when you open it, so most files are not on the Mac. `get_media` uses the local copy when there is one. Otherwise it fetches the file from WhatsApp's media server and decrypts it with the key stored in your local database. That server keeps files for a few weeks.

- **Photos and stickers** up to 5 MB come back as the image. Once the server has dropped a photo, you get the small preview WhatsApp keeps on the Mac, when it has one.
- **Documents** up to 25 MB come back as text: PDF (unless it is a scan or password protected), Word (`.docx`) and anything already text, such as Markdown, CSV or JSON. Long ones come in pages of 30,000 characters. Images sent as documents come back as images.
- **Videos and GIFs** are never downloaded. You get the duration, the size and the preview frame.
- **Locations, contact cards and links** come back as text.

### Transcribing voice messages

Claude can't listen to audio, so a voice message is only useful as text. Point `WA_MCP_TRANSCRIBE` at a speech-to-text program on the Mac and `get_media` returns the transcript. The audio never leaves the Mac. With [openai-whisper](https://github.com/openai/whisper) (`brew install openai-whisper`):

```sh
WA_MCP_TRANSCRIBE="whisper --model turbo --language pt --fp16 False" whatsapp-mac-mcp
```

The server runs that command with the path of the audio file as the last argument, or wherever you write `{file}`, and returns what the program prints. Any program that follows this works. It runs in a temporary folder that is deleted afterwards, without this server's own `WA_MCP_*` settings, and has 4 minutes to finish.

The first transcription downloads the model (about 1.5 GB for `turbo`, 75 MB for `tiny`). Run the command once by hand on any audio file to get that out of the way.

Without `WA_MCP_TRANSCRIBE`, `get_media` returns the audio file itself when it has up to 5 MB, for clients that can play it.

## What the database can and can't tell

- **Unread counts** are the ones of WhatsApp Desktop on this Mac. They only move while the app is open.
- **Read receipts** come from what your contacts' phones report. With read receipts turned off in WhatsApp's privacy settings, by you or by them, one-to-one messages never show as read. Groups always report.
- **Calls** go back only a few weeks. WhatsApp Desktop doesn't keep more.
- **Members who left a group** are the ones WhatsApp recorded on this Mac. It doesn't tell leaving from being removed.

## Requirements

- macOS with [WhatsApp Desktop](https://www.whatsapp.com/download) logged in. The database only updates while the app is open.
- [uv](https://docs.astral.sh/uv/).
- Full Disk Access for the app that runs the server (Terminal, iTerm or your launcher), in System Settings › Privacy & Security › Full Disk Access. WhatsApp keeps its database in a protected Group Container.

## Quick start

**1. Install and start**

```sh
uv tool install git+https://github.com/HugoluizMTB/whatsapp-mac-mcp
whatsapp-mac-mcp
```

The first run creates a random password and prints it once:

```
Login password (shown once): 3kq9Zr…
Saved in ~/.config/whatsapp-mac-mcp/password. Delete that file and restart to get a new one.
```

Lost it? `cat ~/.config/whatsapp-mac-mcp/password`. To pick your own, set `WA_MCP_PASSWORD` (16+ characters) before starting.

**2. Add it to Claude**

- **Claude Code on the same Mac:** `claude mcp add --transport http whatsapp http://127.0.0.1:8765/mcp`, then `/mcp` › `whatsapp` › Authenticate.
- **claude.ai, desktop and mobile apps:** these reach the server from Anthropic's cloud, so it needs a public HTTPS URL (see [Public URL](#public-url)). Then Settings › Connectors › Add custom connector › `https://<your-url>/mcp` › Connect.

**3. Sign in**

This page opens. It shows which app is asking and what it can do. Type the password and you're done. Claude keeps the session for 30 days and renews it on its own.

<p align="center"><img src="docs/login.jpg" alt="Sign-in page: requested by Claude (claude.ai), can read chats and open what was sent in them, can't send, delete or change anything, password field and Allow access button" width="720"></p>

## Public URL

[Tailscale Funnel](https://tailscale.com/kb/1223/funnel) gives your Mac an HTTPS address without opening ports:

```sh
tailscale funnel --bg 8765
WA_MCP_PUBLIC=https://your-mac.your-tailnet.ts.net whatsapp-mac-mcp
```

`WA_MCP_PUBLIC` must be the exact address Claude uses, without `/mcp`. Requests for any other host are refused. Turn the tunnel off with `tailscale funnel --https=443 off`. Cloudflare Tunnel and ngrok work the same way.

### Tailnet only

If every client that talks to the server is on your tailnet (Claude Code on another machine, a self-hosted agent), you don't need Funnel. `tailscale serve` gives the same HTTPS address, reachable only from your own devices:

```sh
tailscale serve --bg --https=8765 http://127.0.0.1:8765
WA_MCP_PUBLIC=https://your-mac.your-tailnet.ts.net:8765 whatsapp-mac-mcp
```

Keep the port in `WA_MCP_PUBLIC` when it isn't 443. Any free port works, so this can sit next to something you already serve on 443. Turn it off with `tailscale serve --https=8765 off`.

claude.ai and the Claude desktop and mobile apps can't use a tailnet-only address, because they connect from Anthropic's cloud.

### Keeping it running

The server runs while its terminal is open. To keep it up after reboots, start it from a LaunchAgent.

A LaunchAgent doesn't inherit your terminal's Full Disk Access. macOS checks the program that is actually running, which for a `uv tool` install is uv's Python, not the `whatsapp-mac-mcp` script. Find it with:

```sh
realpath "$(uv tool dir)/whatsapp-mac-mcp/bin/python"
```

and add that file in System Settings › Privacy & Security › Full Disk Access. Every script run by that Python gets the same access, so keep that in mind.

## Other MCP clients

Sign-in is only allowed to send you back to Claude (`https://claude.ai/api/mcp/auth_callback`) or to an app on the same machine (`http://localhost:<port>/callback`). A different MCP client with its own web callback is refused at registration with `invalid_redirect_uri`, and the error shows the URL it asked for.

To allow it, list the exact callback URL in `WA_MCP_CALLBACKS`:

```sh
WA_MCP_CALLBACKS=https://agent.example.com/oauth/callback whatsapp-mac-mcp
```

Separate several with commas or spaces. They must be full `https://` URLs and are matched exactly, with no wildcards. Only add callbacks of apps you run or trust: after you type your password, that URL receives the code that gives access to your chats.

## Static token

Some MCP clients can't do the browser sign-in and only take a fixed `Authorization: Bearer` header. For those you can turn on a static token. It's off by default.

```sh
whatsapp-mac-mcp new-token
```

This prints a random token once and saves it in `~/.config/whatsapp-mac-mcp/token`. Restart the server, then give the client your `/mcp` URL and the header `Authorization: Bearer <token>`. To pick your own, set `WA_MCP_TOKEN` (32+ characters).

Run `new-token` again to replace it, or delete the file and restart to turn it off. The password sign-in keeps working either way.

Unlike a sign-in session, this token doesn't expire and isn't tied to one app. Anyone who has it and can reach the server can read your chats, so it fits best when the server is only reachable from your own network.

## Updating

```sh
uv tool upgrade whatsapp-mac-mcp
```

Your password, sign-in state and favorites stay where they are, so Claude stays connected.

## Configuration

| Variable | Default | |
|---|---|---|
| `WA_MCP_PUBLIC` | `http://127.0.0.1:8765` | Public base URL, without `/mcp`. Must match the URL Claude uses, port included |
| `WA_MCP_CALLBACKS` | none | Extra sign-in callback URLs for [other MCP clients](#other-mcp-clients), exact `https://` URLs separated by commas |
| `WA_MCP_PASSWORD` | random, saved to a file | Your own sign-in password, 16+ characters |
| `WA_MCP_TOKEN` | off, or the saved `token` file | [Static token](#static-token) for clients without OAuth, 32+ characters |
| `WA_MCP_PORT` | `8765` | Local port |
| `WA_MCP_HOST` | `127.0.0.1` | Bind address. Keep it on localhost and let the tunnel reach it |
| `WA_MCP_HOME` | `~/.config/whatsapp-mac-mcp` | Where the password, sign-in state and favorites are kept |
| `WA_MCP_NAME` | `whatsapp` | Server name shown to Claude |
| `WA_MCP_ME` | `Me` | Label for your own messages |
| `WA_MCP_SEND` | off | `1` adds `send_message` to this server, so anyone who signs in can send from your account |

## Troubleshooting

| You see | Fix |
|---|---|
| `WhatsApp Desktop database not found` | Install and log in to WhatsApp Desktop, give your terminal Full Disk Access, then restart the terminal |
| The connector fails to authenticate | `WA_MCP_PUBLIC` doesn't match the URL in the connector. Fix it and restart |
| `invalid_redirect_uri` when connecting | The client isn't Claude. Add the URL from the error to `WA_MCP_CALLBACKS`, see [Other MCP clients](#other-mcp-clients) |
| Works from the terminal, `database not found` from a LaunchAgent | Full Disk Access has to go to the Python the LaunchAgent runs, see [Keeping it running](#keeping-it-running) |
| "This sign-in link expired" | Sign-in links last 10 minutes and allow 5 wrong passwords. Connect again from Claude |
| New messages don't show up | Open WhatsApp Desktop. The database only syncs while it runs |

## Security

- WhatsApp's databases are opened with SQLite `mode=ro`. The server never writes inside WhatsApp's container.
- Sign-in is the OAuth 2.1 flow from the [MCP authorization spec](https://modelcontextprotocol.io/specification/2025-06-18/basic/authorization), served by the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk): protected resource metadata (RFC 9728), authorization server metadata (RFC 8414), dynamic client registration, PKCE S256, refresh token rotation and revocation. Tokens are bound to this server's URL (RFC 8707).
- Registration only accepts Claude's callback (`https://claude.ai/api/mcp/auth_callback`), local `http://localhost/callback` URLs and the exact URLs you list in `WA_MCP_CALLBACKS`, so no other site can receive your sign-in codes.
- Each wrong password waits 1 second, and a sign-in link dies after 5 wrong tries. There is no global lockout, so a stranger with your URL can't lock you out. The generated password has 144 bits of randomness, which makes guessing hopeless.
- Every endpoint is rate limited: 5 app registrations per hour, 20 sign-in requests and 30 token requests per minute, 120 tool calls per minute per token. At most 20 sign-ins can be pending at once. Over the limit the server answers 429 for a few seconds.
- Apps that still hold a valid token are never dropped to make room for new registrations, so flooding the registration endpoint can't disconnect you.
- Photos are only downloaded over HTTPS from `*.whatsapp.net`, including after redirects. Any other address stored in a message is refused.
- Requests whose `Host` or `Origin` isn't this server are refused (DNS rebinding protection).
- The sign-in page runs no third-party code, can't be framed and only posts to this server.
- Tokens are stored as SHA-256 hashes. Access tokens last 1 hour, refresh tokens 30 days.
- The optional [static token](#static-token) is off unless you create it. It is kept in a file only you can read, compared in constant time, and rate limited like any other token.
- Anyone with your password and your public URL can read your chats. Treat it like any other password.
- What Claude reads goes into the conversation. Only connect it to Claude accounts you control.

## Limits

- Read-only by default. With `WA_MCP_SEND=1` it can send text to one contact at a time (no groups, at most 20 per hour); it never reacts or marks as read.
- Videos can't be watched: you get the preview frame. Voice messages need a transcriber on the Mac. Spreadsheets, slides and archives aren't read.
- Media expires on WhatsApp's servers. Files you never opened and that are a few weeks old can't be fetched; for photos, the small preview is what is left.
- WhatsApp's database is plain SQLite, but its tables are internal to the app (Core Data), not a public format. An update can rename them. If a tool breaks after an update, open an issue.

## Development

```sh
git clone https://github.com/HugoluizMTB/whatsapp-mac-mcp
cd whatsapp-mac-mcp
uv run whatsapp-mac-mcp
```

The code is in `src/whatsapp_mac_mcp`:

- `db.py` reads the database: chats, messages, names.
- `inbox.py` has the views over many chats: unread, waiting, what's new, search, replies and mentions, read receipts.
- `shared.py`, `groups.py` and `calls.py` list shared items, group details and call history.
- `content.py` opens what a message carries, with `media.py` (download and decryption), `documents.py` (text out of PDF and Word) and `transcribe.py` (voice to text).
- `proto.py` reads the two protobuf blobs WhatsApp keeps next to a message: who it quotes and mentions, and who read it.
- `auth.py` is the OAuth provider and sign-in page, `favorites.py` the favorites list, and `server.py` wires it all into FastMCP.

Tests run against a small WhatsApp database built in a temporary folder, never against yours:

```sh
uv run pytest
```

## Disclaimer

Not affiliated with WhatsApp or Meta. It reads data that is already on your Mac. Use it only with your own account, in line with WhatsApp's terms and the privacy of the people you talk to.

## License

MIT
