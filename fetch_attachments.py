#!/usr/bin/env python3
"""Download PDF attachments of given Gmail threads (read-only) and extract their text.

Usage: fetch_attachments.py <data dir> <thread id> [<thread id> ...]
Output: review/attachments/<thread id>/<file>.pdf and <file>.txt (via pdftotext).
"""
import base64, shutil, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gmail_common import Limiter, call, service_for  # noqa: E402

THREAD_GET_UNITS = 10
ATTACHMENT_GET_UNITS = 5


def pdf_parts(payload):
    found = []
    def walk(part):
        name = part.get('filename') or ''
        if name.lower().endswith('.pdf') and part.get('body', {}).get('attachmentId'): found.append((name, part['body']['attachmentId']))
        for sub in part.get('parts', []) or []: walk(sub)
    walk(payload)
    return found


def main():
    if len(sys.argv) < 3: sys.exit('Usage: fetch_attachments.py <data folder> <thread id> [...]')
    if not shutil.which('pdftotext'): sys.exit('Missing pdftotext: brew install poppler')
    base = Path(sys.argv[1]).expanduser().resolve()
    service = service_for(base); limiter = Limiter(2000)
    for tid in sys.argv[2:]:
        out_dir = base / 'review' / 'attachments' / tid; out_dir.mkdir(parents=True, exist_ok=True)
        thread = call(lambda: service.users().threads().get(userId='me', id=tid, format='full').execute(), limiter, THREAD_GET_UNITS)
        for msg in thread.get('messages', []):
            for i, (name, att_id) in enumerate(pdf_parts(msg.get('payload', {}))):
                att = call(lambda: service.users().messages().attachments().get(userId='me', messageId=msg['id'], id=att_id).execute(), limiter, ATTACHMENT_GET_UNITS)
                # Prefix with message ID so files with the same name in different messages do not collide.
                safe = ''.join(c if c.isalnum() or c in '._-' else '_' for c in name)[-120:]
                pdf = out_dir / f"{msg['id']}-{i}-{safe}"
                pdf.write_bytes(base64.urlsafe_b64decode(att['data'] + '=' * (-len(att['data']) % 4)))
                subprocess.run(['pdftotext', '-layout', str(pdf), str(pdf.with_suffix('.txt'))], check=False)
                print(f'{tid}: {pdf.name}', flush=True)


if __name__ == '__main__': main()
