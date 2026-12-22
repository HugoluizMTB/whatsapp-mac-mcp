import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
from urllib.parse import quote, urlparse

import segno
from webauthn import (
    base64url_to_bytes,
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

STEP = 30
DIGITS = 6
SETUP_TTL = 600
ISSUER = "WhatsApp MCP"


def write_private(path, text):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.replace(tmp, path)


def totp(secret, step):
    key = base64.b32decode(secret)
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF
    return str(value % 10 ** DIGITS).zfill(DIGITS)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Factors:
    def __init__(self, home, public):
        self.path = os.path.join(home, "factors.json")
        self.origin = public.rstrip("/")
        self.rp_id = urlparse(self.origin).hostname or "localhost"

    def load(self):
        try:
            with open(self.path) as fh:
                return json.load(fh)
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def save(self, state):
        write_private(self.path, json.dumps(state))

    def ready(self):
        s = self.load()
        return bool(s.get("totp") and s.get("passkeys"))

    def check_code(self, given, state, secret, last_key):
        given = "".join(ch for ch in given if ch.isdigit())
        if len(given) != DIGITS:
            return False
        now = int(time.time() // STEP)
        for step in (now - 1, now, now + 1):
            if step > state.get(last_key, 0) and hmac.compare_digest(totp(secret, step), given):
                state[last_key] = step
                return True
        return False

    def start_setup(self):
        s = self.load()
        token = secrets.token_urlsafe(24)
        s["setup"] = {"token": digest(token), "exp": time.time() + SETUP_TTL,
                      "secret": base64.b32encode(secrets.token_bytes(20)).decode(), "challenge": None}
        self.save(s)
        return f"{self.origin}/setup?token={token}"

    def setup_state(self, token):
        s = self.load()
        st = s.get("setup")
        if not st or st["exp"] < time.time() or not hmac.compare_digest(st["token"], digest(token or "")):
            return None, None
        return s, st

    def setup_qr(self, st):
        label = quote(f"{ISSUER}:{self.rp_id}")
        uri = f"otpauth://totp/{label}?secret={st['secret']}&issuer={quote(ISSUER)}&digits={DIGITS}&period={STEP}"
        return segno.make(uri, error="m").svg_inline(omitsize=True, border=4, dark="#111", light="#fff")

    def registration_options(self, s, st):
        options = generate_registration_options(
            rp_id=self.rp_id, rp_name=ISSUER, user_name="owner", user_id=b"owner", user_display_name="Owner",
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.REQUIRED))
        st["challenge"] = bytes_to_base64url(options.challenge)
        self.save(s)
        return options_to_json(options)

    def finish_setup(self, s, st, code, credential):
        if not st.get("challenge"):
            return "Reload this page and try again."
        if not self.check_code(code, st, st["secret"], "last"):
            return "That code isn't right. Use the 6 digits the authenticator app shows now."
        try:
            v = verify_registration_response(
                credential=credential, expected_challenge=base64url_to_bytes(st["challenge"]),
                expected_rp_id=self.rp_id, expected_origin=self.origin, require_user_verification=True)
        except (WebAuthnException, ValueError, KeyError, TypeError):
            return "The passkey could not be verified. Try again."
        s["totp"] = st["secret"]
        s["totp_last"] = st.get("last", 0)
        s["passkeys"] = [{"id": bytes_to_base64url(v.credential_id),
                          "key": bytes_to_base64url(v.credential_public_key), "count": v.sign_count}]
        s.pop("setup", None)
        self.save(s)
        return None

    def login_options(self, req):
        s = self.load()
        options = generate_authentication_options(
            rp_id=self.rp_id, user_verification=UserVerificationRequirement.REQUIRED,
            allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(p["id"])) for p in s.get("passkeys", [])])
        req["challenge"] = options.challenge
        return options_to_json(options)

    def verify_login(self, req, code, credential):
        s = self.load()
        if not s.get("totp") or not s.get("passkeys") or not req.get("challenge"):
            return False
        try:
            raw_id = json.loads(credential).get("rawId", "")
        except (ValueError, AttributeError):
            return False
        key = next((p for p in s["passkeys"] if p["id"] == raw_id), None)
        if not key:
            return False
        try:
            v = verify_authentication_response(
                credential=credential, expected_challenge=req["challenge"], expected_rp_id=self.rp_id,
                expected_origin=self.origin, credential_public_key=base64url_to_bytes(key["key"]),
                credential_current_sign_count=key["count"], require_user_verification=True)
        except (WebAuthnException, ValueError, KeyError, TypeError):
            return False
        if not self.check_code(code, s, s["totp"], "totp_last"):
            return False
        key["count"] = v.new_sign_count
        self.save(s)
        return True
