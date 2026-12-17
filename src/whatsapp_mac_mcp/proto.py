"""Just enough protobuf to read the two blobs WhatsApp keeps next to a message: who it quotes and
mentions (ZWAMEDIAITEM.ZMETADATA) and who received and read it (ZWAMESSAGEINFO.ZRECEIPTINFO)."""

QUOTED, AUTHOR, MENTION = 5, 6, 8
RECIPIENT, READ = 2, 5


def varint(data, i):
    n = shift = 0
    while True:
        byte = data[i]
        i += 1
        n |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return n, i


def fields(blob):
    """[(field, value)] of a message, with bytes for the length-delimited ones. Empty if it isn't one."""
    out, i, data = [], 0, bytes(blob or b"")
    try:
        while i < len(data):
            key, i = varint(data, i)
            wire = key & 7
            if wire == 0:
                value, i = varint(data, i)
            elif wire == 2:
                n, i = varint(data, i)
                value, i = data[i:i + n], i + n
                if len(value) != n:
                    return []
            elif wire in (1, 5):
                n = 8 if wire == 1 else 4
                value, i = data[i:i + n], i + n
            else:
                return []
            out.append((key >> 3, value))
    except IndexError:
        return []
    return out


def texts(blob, field):
    out = []
    for f, value in fields(blob):
        if f == field and isinstance(value, bytes):
            try:
                out.append(value.decode())
            except UnicodeDecodeError:
                pass
    return out


def quoted(blob):
    """Stanza id of the message this one replies to."""
    return next(iter(texts(blob, QUOTED)), None)


def author(blob):
    """JID of whoever wrote the message this one replies to."""
    return next(iter(texts(blob, AUTHOR)), None)


def mentions(blob):
    return texts(blob, MENTION)


def receipts(blob):
    """(recipients, how many of them read it) for a message of mine."""
    people = [dict(fields(value)) for f, value in fields(blob) if f == RECIPIENT and isinstance(value, bytes)]
    return len(people), sum(1 for p in people if READ in p)
