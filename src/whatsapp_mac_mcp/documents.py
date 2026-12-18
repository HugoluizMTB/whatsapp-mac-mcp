"""Text out of the documents people send: PDF, Word and anything that is already text."""
import html
import io
import re
import zipfile

MAX_PAGES = 300
MAX_XML = 50 * 1024 * 1024
TEXT_TYPES = ("text/", "application/json", "application/xml", "application/x-yaml", "application/sql")
TEXT_NAMES = (".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".yml", ".yaml", ".log", ".html", ".htm", ".sql")
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class Unreadable(Exception):
    pass


def pdf(data):
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise Unreadable("the PDF is password protected")
        pages = [(page.extract_text() or "").strip() for page in reader.pages[:MAX_PAGES]]
    except (PyPdfError, ValueError, KeyError, RecursionError) as e:
        raise Unreadable(f"the PDF could not be parsed ({e})")
    text = "\n\n".join(p for p in pages if p)
    if not text:
        raise Unreadable("the PDF has no text layer, it is probably a scan")
    return text


def docx(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.getinfo("word/document.xml").file_size > MAX_XML:
                raise Unreadable("the document is too large")
            xml = z.read("word/document.xml").decode("utf-8", "replace")
    except (zipfile.BadZipFile, KeyError) as e:
        raise Unreadable(f"the Word file could not be opened ({e})")
    xml = re.sub(r"<w:tab\b[^>]*/>", "\t", xml)
    xml = re.sub(r"<w:br\b[^>]*/>|</w:p>", "\n", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml)).strip()


def text(data, mime, name):
    """The document as text, or None when it is a kind this server can't read."""
    mime, name = (mime or "").lower(), (name or "").lower()
    if mime == "application/pdf" or name.endswith(".pdf") or data.startswith(b"%PDF-"):
        return pdf(data)
    if mime == DOCX or name.endswith(".docx"):
        return docx(data)
    if mime.startswith(TEXT_TYPES) or name.endswith(TEXT_NAMES):
        return data.decode("utf-8", "replace").strip()
    return None
