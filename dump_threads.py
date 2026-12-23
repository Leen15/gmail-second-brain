#!/usr/bin/env python3
"""Download readable text of selected Gmail threads (read-only) for biographical review.

Input: a TSV of `label<TAB>gmail query<TAB>max threads`. Threads are spread over time,
already dumped thread IDs are skipped. Output: review/threads/<label>.md, quoted replies
and credential-like lines removed, each message and thread capped in length.
"""
import base64, html, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gmail_common import Limiter, call, service_for  # noqa: E402

THREAD_LIST_UNITS = 10
THREAD_GET_UNITS = 10
MESSAGE_CHARS = 1500
THREAD_CHARS = 6000
QUOTE_START = re.compile(r'^(?:On .{0,120} wrote:|Il giorno .{0,160} ha scritto:|Il .{0,80} ha scritto:|-{2,} ?(?:Original Message|Messaggio originale|Forwarded message|Messaggio inoltrato) ?-{2,}|-----Original Message-----|Da: .{0,120}$|From: .{0,120}$|Inviato da\b|Sent from my\b)', re.I | re.M)
SECRET_LINE = re.compile(r'(?im)^.*\b(?:password|passwd|pwd|api[_ -]?key|access[_ -]?token|client[_ -]?secret|otp|pin)\b\s*[:=].*$')
SIGNATURE = re.compile(r'^(?:-- ?$|AVVISO DI RISERVATEZZA|PRIVACY NOTICE|CONFIDENTIALITY NOTICE|Links:$|Questo messaggio e i suoi allegati|Le informazioni contenute in questo messaggio)', re.M | re.I)
IBAN = re.compile(r'\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b')


def decode(data):
    return base64.urlsafe_b64decode(data + '=' * (-len(data) % 4)).decode('utf-8', errors='replace')


def body_text(payload):
    plain, markup = [], []
    def walk(part):
        mime = part.get('mimeType', ''); data = part.get('body', {}).get('data')
        if part.get('filename'): return
        if data and mime == 'text/plain': plain.append(decode(data))
        elif data and mime == 'text/html': markup.append(decode(data))
        for sub in part.get('parts', []) or []: walk(sub)
    walk(payload)
    if plain: text = '\n'.join(plain)
    else:
        text = re.sub(r'(?is)<(script|style).*?</\1>', ' ', '\n'.join(markup))
        text = html.unescape(re.sub(r'<br\s*/?>|</p>|</div>', '\n', text, flags=re.I))
        text = re.sub(r'<[^>]+>', ' ', text)
    m = QUOTE_START.search(text)
    if m and m.start() > 40: text = text[:m.start()]
    text = '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('>'))
    # Signatures and legal disclaimers carry no biographical content.
    m = SIGNATURE.search(text)
    if m: text = text[:m.start()]
    text = IBAN.sub('[IBAN]', SECRET_LINE.sub('[REDACTED]', text))
    text = re.sub(r'\n\s*\n+', '\n', re.sub(r'[ \t]+', ' ', text)).strip()
    return text[:MESSAGE_CHARS] + (' […]' if len(text) > MESSAGE_CHARS else '')


def attachments(payload):
    names = []
    def walk(part):
        if part.get('filename'): names.append(part['filename'])
        for sub in part.get('parts', []) or []: walk(sub)
    walk(payload)
    return names


def render(thread):
    msgs = thread.get('messages', [])
    shown = msgs if len(msgs) <= 8 else msgs[:3] + msgs[-5:]
    out = [f"## Thread {thread['id']} ({len(msgs)} messages)"]
    used = 0
    for m in shown:
        h = {x['name'].lower(): x['value'] for x in m.get('payload', {}).get('headers', [])}
        mine = 'SENT' in (m.get('labelIds') or [])
        files = attachments(m.get('payload', {}))
        text = body_text(m.get('payload', {}))
        if used + len(text) > THREAD_CHARS: text = text[:max(0, THREAD_CHARS - used)] + ' […]'
        used += len(text)
        out.append(f"### {h.get('date', '')} | {'ME → ' if mine else ''}From: {h.get('from', '')} | To: {h.get('to', '')[:120]}{' | Cc: ' + h.get('cc', '')[:120] if h.get('cc') else ''}\n"
                   f"Subject: {h.get('subject', '')}{' | Attachments: ' + ', '.join(files[:6]) if files else ''}\n{text}")
    if len(msgs) > len(shown): out.insert(1, f'(showing first 3 and last 5 of {len(msgs)} messages)')
    return '\n\n'.join(out)


def main():
    if len(sys.argv) != 3: sys.exit('Usage: dump_threads.py <data folder> <selection.tsv>')
    base = Path(sys.argv[1]).expanduser().resolve(); selection = Path(sys.argv[2])
    out_dir = base / 'review' / 'threads'; out_dir.mkdir(parents=True, exist_ok=True)
    done_path = base / 'review' / 'threads-done.txt'
    done = set(done_path.read_text().split()) if done_path.exists() else set()
    service = service_for(base); limiter = Limiter(2000)
    for line in selection.read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.startswith('#'): continue
        label, query, limit = line.split('\t'); limit = int(limit)
        if not re.fullmatch(r'[\w-]+', label): sys.exit(f'Invalid label: {label!r} (use letters, digits, - and _)')
        ids = []; token = None
        while True:
            kwargs = {'userId': 'me', 'q': f'{query} -in:spam -in:trash -in:drafts', 'maxResults': 500}
            if token: kwargs['pageToken'] = token
            res = call(lambda: service.users().threads().list(**kwargs).execute(), limiter, THREAD_LIST_UNITS)
            ids += [t['id'] for t in res.get('threads', [])]; token = res.get('nextPageToken')
            if not token or len(ids) >= 2000: break
        fresh = [t for t in ids if t not in done]
        step = max(1, len(fresh) / limit) if fresh else 1
        picked = [fresh[int(i * step)] for i in range(min(limit, len(fresh)))]
        blocks = []
        for tid in picked:
            t = call(lambda tid=tid: service.users().threads().get(userId='me', id=tid, format='full').execute(), limiter, THREAD_GET_UNITS)
            blocks.append(render(t)); done.add(tid)
        with (out_dir / f'{label}.md').open('a', encoding='utf-8') as f:
            f.write(f'# {label}\nQuery: `{query}` | threads found: {len(ids)} | dumped now: {len(picked)}\n\n' + '\n\n'.join(blocks) + '\n\n')
        done_path.write_text('\n'.join(sorted(done)) + '\n')
        print(f'{label}: {len(ids)} threads found, {len(picked)} dumped', flush=True)


if __name__ == '__main__': main()
