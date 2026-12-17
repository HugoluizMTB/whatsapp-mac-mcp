import hashlib
import hmac
import io
import os
import sys
import urllib.error
import zipfile

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from mcp.server.fastmcp.utilities.types import Audio, Image

from conftest import JPEG
from whatsapp_mac_mcp import content, db, documents, media, transcribe

ANA = "5511911110000@s.whatsapp.net"
URL = "https://mmg.whatsapp.net/v/file.enc"
KEY = b"\x0a\x20" + bytes(range(32))
SAY = [sys.executable, "-c", "import sys; print('heard', open(sys.argv[1], 'rb').read().decode())"]


def encrypted(data, kind):
    """What WhatsApp's media server holds for a file: AES-CBC with keys derived from the message's media key."""
    keys = HKDF(algorithm=hashes.SHA256(), length=112, salt=None, info=media.KEY_INFO[kind]).derive(KEY[2:34])
    iv, cipher_key, mac_key = keys[:16], keys[16:48], keys[48:80]
    pad = 16 - len(data) % 16
    enc = Cipher(algorithms.AES(cipher_key), modes.CBC(iv)).encryptor()
    body = enc.update(data + bytes([pad]) * pad) + enc.finalize()
    return body + hmac.new(mac_key, iv + body, hashlib.sha256).digest()[:10]


@pytest.fixture
def server(monkeypatch):
    """Stands in for WhatsApp's media server: serves `files[url]`, or fails with `status`."""
    state = {"files": {}, "status": None, "asked": []}

    def fake_open(request, timeout=None):
        state["asked"].append(request.full_url)
        if state["status"]:
            raise urllib.error.HTTPError(request.full_url, state["status"], "gone", None, None)
        return io.BytesIO(state["files"][request.full_url])
    monkeypatch.setattr(media.OPENER, "open", fake_open)
    return state


@pytest.fixture
def ana(world):
    return world.chat("Ana", ANA)


def pdf_with(text):
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, body)
    xref = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref


def docx_with(*paragraphs):
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document><w:body>{body}</w:body></w:document>')
    return data.getvalue()


def test_a_photo_on_the_mac_is_returned_without_asking_the_server(world, ana, server):
    pk = world.message(ana, None, kind=1, path=world.file("Media/a/photo.jpg", JPEG), url=URL, key=KEY)
    out = content.get(pk)
    assert isinstance(out, Image) and out.data == JPEG and server["asked"] == []


def test_a_photo_not_on_the_mac_is_downloaded_and_decrypted(world, ana, server):
    server["files"][URL] = encrypted(JPEG, db.PHOTO)
    out = content.get(world.message(ana, None, kind=1, url=URL, key=KEY))
    assert isinstance(out, Image) and out.data == JPEG


def test_a_photo_the_server_dropped_falls_back_to_the_preview_on_the_mac(world, ana, server):
    server["status"] = 410
    thumb = world.file("Media/a/photo.thumb", JPEG + b"small")
    text, image = content.get(world.message(ana, None, kind=1, url=URL, key=KEY, thumb=thumb))
    assert text == "WhatsApp no longer has this file on its server (HTTP 410). This is the small preview kept on the Mac."
    assert isinstance(image, Image) and image.data == JPEG + b"small"
    assert content.get(world.message(ana, None, kind=1, url=URL, key=KEY)) == \
        "WhatsApp no longer has this file on its server (HTTP 410)."


def test_a_file_that_does_not_match_its_key_is_refused(world, ana, server):
    server["files"][URL] = encrypted(JPEG, db.PHOTO)[:-1] + b"\x00"
    assert content.get(world.message(ana, None, kind=1, url=URL, key=KEY)) == \
        "Could not open the file: file does not match its key"


def test_a_file_bigger_than_the_limit_is_not_even_downloaded(world, ana, server):
    pk = world.message(ana, "huge.pdf", kind=8, url=URL, key=KEY, mime="application/pdf", size=40 * 1048576)
    assert content.get(pk) == "The file has 40.0 MB, more than the 25 MB this server opens."
    assert server["asked"] == []


def test_download_stops_at_the_limit_when_the_size_was_not_known(server):
    server["files"][URL] = encrypted(b"x" * 4096, db.DOCUMENT)
    with pytest.raises(media.MediaError, match="larger than"):
        media.download(URL, KEY, db.DOCUMENT, limit=1024)


def test_a_file_is_only_fetched_from_whatsapp(world, ana, server):
    pk = world.message(ana, None, kind=1, url="https://evil.example/file.enc", key=KEY)
    assert content.get(pk).startswith("Could not open the file: the file's address is not a WhatsApp media server")
    assert server["asked"] == []


def test_audio_is_transcribed_by_the_configured_program(world, ana, server):
    server["files"][URL] = encrypted(b"voice-bytes", db.AUDIO)
    pk = world.message(ana, None, kind=3, url=URL, key=KEY, mime="audio/ogg; codecs=opus", duration=75, size=20480)
    assert content.get(pk, transcriber=SAY) == "Transcript of the audio (1:15, 20 KB):\nheard voice-bytes"


def test_audio_without_a_transcriber_comes_back_as_audio(world, ana):
    pk = world.message(ana, None, kind=3, path=world.file("Media/a/voice.opus", b"OggS-data"), mime="audio/ogg; codecs=opus")
    text, audio = content.get(pk)
    assert "WA_MCP_TRANSCRIBE" in text and isinstance(audio, Audio) and audio.data == b"OggS-data"
    assert audio.to_audio_content().mimeType == "audio/ogg"


@pytest.mark.parametrize("program, reason", [
    (["/nonexistent/whisper"], "the transcriber was not found: /nonexistent/whisper"),
    ([sys.executable, "-c", "import sys; print('model missing', file=sys.stderr); sys.exit(3)"], "the transcriber failed: model missing"),
    ([sys.executable, "-c", "pass"], "the transcriber returned no text")])
def test_a_transcriber_that_does_not_work_is_reported(world, ana, program, reason):
    pk = world.message(ana, None, kind=3, path=world.file("Media/a/voice.opus", b"OggS"), duration=4)
    assert content.get(pk, transcriber=program) == f"Could not transcribe the audio (0:04): {reason}."


def test_the_transcriber_gets_the_file_where_asked_and_not_the_server_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("WA_MCP_PASSWORD", "do-not-leak")
    monkeypatch.setenv("WA_MCP_TOKEN", "do-not-leak")
    probe = [sys.executable, "-c", "import os, sys; print(sys.argv[1:], os.path.samefile(os.getcwd(), os.path.dirname(sys.argv[2])), "
             "[k for k in os.environ if k.startswith('WA_MCP_')], '/opt/homebrew/bin' in os.environ['PATH'])",
             "--in", "{file}", "--fast"]
    out = transcribe.run(probe, b"data", ".mp3")
    args, in_own_folder, leaked, has_brew = out.rsplit(" ", 3)[0], *out.rsplit(" ", 3)[1:]
    assert args.startswith("['--in', '") and args.endswith("audio.mp3', '--fast']")
    assert (in_own_folder, leaked, has_brew) == ("True", "[]", "True")
    assert not os.path.exists(args.split("'")[3])


def test_transcriber_command_is_split_like_a_shell_would():
    assert transcribe.command('whisper --model "large v3" {file}') == ["whisper", "--model", "large v3", "{file}"]
    assert transcribe.command("") == []
    with pytest.raises(transcribe.TranscribeError):
        transcribe.command('whisper "unclosed')


def test_a_pdf_comes_back_as_text(world, ana):
    path = world.file("Media/a/contract.pdf", pdf_with("Payment due in 30 days"))
    pk = world.message(ana, "contract.pdf", kind=8, path=path, mime="application/pdf", size=2048, title="sign please")
    out = content.get(pk)
    assert out.startswith("# contract.pdf (application/pdf, 2 KB), page 1 of 1.\n") and "Payment due in 30 days" in out


def test_a_long_document_is_read_in_pages(world, ana):
    words = "".join(f"line {i:05d}\n" for i in range(7000))
    pk = world.message(ana, "notes.md", kind=8, path=world.file("Media/a/notes.md", words.encode()), mime="text/markdown")
    first, last = content.get(pk), content.get(pk, page=99)
    assert first.startswith("# notes.md (text/markdown), page 1 of 3. Ask for page 2 to continue.\nline 00000\n")
    assert last.startswith("# notes.md (text/markdown), page 3 of 3.\n") and last.endswith("line 06999")


def test_a_word_document_comes_back_as_paragraphs(world, ana):
    path = world.file("Media/a/minutes.docx", docx_with("First point", "Tom &amp; Jerry"))
    pk = world.message(ana, "a long caption that is not a name", kind=8, path=path, mime=documents.DOCX, title="minutes.docx")
    assert content.get(pk).endswith("page 1 of 1.\nFirst point\nTom & Jerry") and content.get(pk).startswith("# minutes.docx (")


def test_documents_that_are_not_text_say_so(world, ana):
    scan = world.message(ana, "scan.pdf", kind=8, path=world.file("Media/a/scan.pdf", pdf_with("")), mime="application/pdf")
    assert content.get(scan) == "scan.pdf (application/pdf): the PDF has no text layer, it is probably a scan."
    broken = world.message(ana, "broken.pdf", kind=8, path=world.file("Media/a/broken.pdf", b"%PDF-1.4 nope"), mime="application/pdf")
    assert content.get(broken).startswith("broken.pdf (application/pdf): the PDF could not be parsed")
    archive = world.message(ana, "backup.zip", kind=8, path=world.file("Media/a/backup.zip", b"PK"), mime="application/zip")
    assert content.get(archive) == "backup.zip (application/zip): this kind of file can't be read as text here."
    picture = world.message(ana, "shot.png", kind=8, path=world.file("Media/a/shot.png", b"\x89PNG\r\n\x1a\n...."), mime="image/png")
    assert isinstance(content.get(picture), Image)


def test_a_video_shows_its_preview_frame_and_is_never_downloaded(world, ana, server):
    thumb = world.file("Media/a/clip.thumb", JPEG)
    text, image = content.get(world.message(ana, None, kind=2, url=URL, key=KEY, thumb=thumb, duration=95, size=3145728))
    assert text == "A video (1:35, 3.0 MB). Videos can't be played here; this is its preview frame."
    assert isinstance(image, Image) and server["asked"] == []
    assert content.get(world.message(ana, None, kind=11)).endswith("there is no preview on this Mac.")


def test_places_contacts_and_links_come_back_as_text(world, ana):
    place = world.message(ana, None, kind=5, lat=-8.05, lon=-34.9, name="Marco Zero")
    assert content.get(place) == "Location: -8.050000,-34.900000 (Marco Zero) https://maps.google.com/?q=-8.050000,-34.900000"
    card = world.message(ana, None, kind=4, mime="BEGIN:VCARD\nFN:Paulo\nTEL;waid=1:+55 11 95555-0000\nEND:VCARD")
    assert content.get(card) == "Contact card: Paulo, +55 11 95555-0000"
    link = world.message(ana, "see https://example.com", kind=7, title="x")
    world.insert(world.db, "ZWAMESSAGEDATAITEM", ZMESSAGE=link, ZCONTENT1="https://example.com", ZTITLE="Example", ZSUMMARY="A site")
    assert content.get(link) == "https://example.com\nExample\nA site"


def test_messages_with_nothing_to_open(world, ana):
    with pytest.raises(db.NotFound, match="is a text message, with nothing to open"):
        content.get(world.message(ana, "plain"))
    with pytest.raises(db.NotFound, match="There is no message #4242"):
        content.get(4242)


def test_local_files_cannot_escape_the_media_folder(world, ana, tmp_path):
    (tmp_path / "secret.txt").write_text("private")
    pk = world.message(ana, "notes.txt", kind=8, path="../secret.txt", mime="text/plain")
    assert content.get(pk) == "The file is not on this Mac and has no server link."


def test_an_empty_local_file_falls_back_to_the_server(world, ana, server):
    server["files"][URL] = encrypted(JPEG, db.PHOTO)
    out = content.get(world.message(ana, None, kind=1, path=world.file("Media/a/empty.jpg", b""), url=URL, key=KEY))
    assert isinstance(out, Image) and out.data == JPEG


def test_a_long_audio_is_not_handed_over_raw(world, ana, server):
    pk = world.message(ana, None, kind=3, url=URL, key=KEY, mime="audio/mpeg", duration=1200, size=20 * 1048576)
    out = content.get(pk)
    assert out == ("Audio (20:00, 20.0 MB). This server has no transcriber set up (WA_MCP_TRANSCRIBE). "
                   "The file has 20.0 MB, more than the 5 MB this server opens.")
    assert server["asked"] == []
