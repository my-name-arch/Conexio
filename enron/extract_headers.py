"""Stream the Enron tarball and keep only header fields (no message bodies), without extracting to disk.

Usage: python -I extract_headers.py <enron.tar.gz> <out.csv>
"""
import csv
import email.utils
from email.parser import BytesHeaderParser
import re
import sys
import tarfile

src, out = sys.argv[1], sys.argv[2]
parser = BytesHeaderParser()
ADDR = re.compile(r"[\w.+'-]+@[\w.-]+")
seen = set()
kept = scanned = 0

with tarfile.open(src, "r|gz") as tar, open(out, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["msg_id", "ts", "sender", "recipients", "n_recipients", "subject"])
    for member in tar:
        if not member.isfile():
            continue
        scanned += 1
        fh = tar.extractfile(member)
        raw = fh.read(16384)  # headers are at the top; never read the rest of the message
        head = raw.split(b"\r\n\r\n", 1)[0].split(b"\n\n", 1)[0]
        msg = parser.parsebytes(head)
        mid = str(msg.get("Message-ID") or "").strip()
        if not mid or mid in seen:  # the same email appears in several folders
            continue
        seen.add(mid)
        try:
            dt = email.utils.parsedate_to_datetime(str(msg.get("Date")))
        except Exception:
            continue
        if dt is None or dt.tzinfo is None or not (1998 <= dt.year <= 2002):
            continue
        sender = ADDR.findall(str(msg.get("From") or "").lower())
        rcpts = sorted(set(ADDR.findall(" ".join(str(h) for h in msg.get_all("To", []) + msg.get_all("Cc", []) + msg.get_all("Bcc", [])).lower())))
        if not sender or not rcpts:
            continue
        subj = re.sub(r"\s+", " ", str(msg.get("Subject") or "")).strip()[:120]
        w.writerow([mid, int(dt.timestamp()), sender[0], ";".join(rcpts), len(rcpts), subj])
        kept += 1
        if scanned % 100000 == 0:
            print(f"scanned {scanned:,} files, kept {kept:,} unique emails", flush=True)

print(f"done: scanned {scanned:,} files, kept {kept:,} unique emails with valid headers")
