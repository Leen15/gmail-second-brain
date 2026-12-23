#!/usr/bin/env python3
"""Local, read-only Gmail census. Every command is resumable and writes only inside --data.

  auth       authorize Gmail in the browser (read-only)
  list-ids   list every message ID, per year (no content)
  sample     fetch sender/subject/snippet for a per-year sample
  senders    build senders-review.csv from the sample
"""
import argparse, csv, json, os, random, re, sys, time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gmail_common import Limiter, authorize, call, is_retryable, service_for  # noqa: E402

BASE_QUERY = '-in:spam -in:trash -in:drafts'
LIST_UNITS = 5
GET_UNITS = 5
BATCH_SIZE = 40
AUTO_SENDER = re.compile(r'no[._-]?reply|do[._-]?not[._-]?reply|newsletter|notifica|notification|mailer|news@|marketing|bounce|alert|digest|updates?@|info@|promo', re.I)
IMPORTANT_HINT = re.compile(r'notai|notar|commercialist|rogito|contratt|fattur|f24|agenzia delle entrate|avvocat|banca|mutuo|assicuraz|inps|comune di|tribunale|condominio|medic|ospedal|scuola|universit', re.I)


def atomic_json(path, data):
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    os.replace(tmp, path)


def list_all(service, limiter, query, label):
    """Yield (id, thread_id) for every message matching query."""
    token = None; pages = 0
    while True:
        kwargs = {'userId': 'me', 'q': query, 'maxResults': 500, 'fields': 'messages(id,threadId),nextPageToken'}
        if token: kwargs['pageToken'] = token
        result = call(lambda: service.users().messages().list(**kwargs).execute(), limiter, LIST_UNITS)
        for ref in result.get('messages', []): yield ref['id'], ref['threadId']
        pages += 1; token = result.get('nextPageToken')
        if not token: break
        if pages % 20 == 0: print(f'  {label}: {pages} pages', flush=True)


def year_bounds(year):
    start = int(datetime(year, 1, 1, tzinfo=timezone.utc).timestamp()) - 1
    end = int(datetime(year + 1, 1, 1, tzinfo=timezone.utc).timestamp())
    return f'after:{start} before:{end}'


def cmd_auth(a, base):
    authorize(base)
    print('Connected account:', service_for(base).users().getProfile(userId='me').execute()['emailAddress'])


def cmd_list_ids(a, base):
    out_dir = base / 'census'; out_dir.mkdir(exist_ok=True)
    progress_path = out_dir / 'progress.json'
    if progress_path.exists(): progress = json.loads(progress_path.read_text())
    else:
        # Freeze the scope on the first run, so a resumed census stays consistent.
        now = datetime.now(timezone.utc)
        progress = {'first_year': a.first_year, 'last_year': now.year, 'cutoff': int(now.timestamp()), 'years': {}}
        atomic_json(progress_path, progress)
    service = service_for(base); limiter = Limiter(a.units_per_minute)
    for year in range(progress['first_year'], progress['last_year'] + 1):
        if str(year) in progress['years']: continue
        query = f"{year_bounds(year)} before:{progress['cutoff']} {BASE_QUERY}"
        rows = list(list_all(service, limiter, query, str(year)))
        with (out_dir / f'ids-{year}.tsv').open('w', encoding='utf-8') as f:
            for mid, tid in rows: f.write(f'{mid}\t{tid}\n')
        progress['years'][str(year)] = len(rows); atomic_json(progress_path, progress)
        print(f'{year}: {len(rows)} messages', flush=True)
    print(f'Total messages: {sum(progress["years"].values())}')


def load_known(base):
    known = {}
    if not (base / 'metadata.jsonl').exists(): return known
    with (base / 'metadata.jsonl').open(encoding='utf-8') as f:
        for line in f:
            if line.strip():
                row = json.loads(line); known[row['id']] = row
    return known


def year_ids(base):
    out = {}
    for path in sorted((base / 'census').glob('ids-*.tsv')):
        year = int(path.stem.split('-')[1])
        out[year] = [line.split('\t')[0] for line in path.read_text(encoding='utf-8').splitlines() if line]
    if not out: sys.exit('Run list-ids first.')
    return out


def cmd_sample(a, base):
    from googleapiclient.errors import HttpError
    by_year = year_ids(base); known = load_known(base)
    rng = random.Random(a.seed); todo = []
    for year, ids in sorted(by_year.items()):
        have = sum(1 for mid in ids if mid in known)
        target = min(len(ids), a.per_year) if a.per_year else len(ids)
        missing = [mid for mid in ids if mid not in known]
        picked = rng.sample(missing, max(0, min(len(missing), target - have)))
        todo.extend(picked)
        print(f'{year}: {len(ids)} total, {have} known, sampling {len(picked)}', flush=True)
    print(f'Fetching metadata for {len(todo)} messages', flush=True)
    service = service_for(base); limiter = Limiter(a.units_per_minute)
    meta = base / 'metadata.jsonl'; done = 0
    for i in range(0, len(todo), BATCH_SIZE):
        pending = todo[i:i + BATCH_SIZE]; results = {}
        for attempt in range(10):
            failed = []
            def callback(rid, response, exc):
                if exc is None: results[rid] = response; return
                if isinstance(exc, HttpError) and is_retryable(exc): failed.append(rid); return
                if isinstance(exc, HttpError) and exc.resp.status == 404: return
                raise exc
            req = service.new_batch_http_request(callback=callback)
            for mid in pending:
                req.add(service.users().messages().get(userId='me', id=mid, format='metadata', metadataHeaders=['From', 'To', 'Cc', 'Subject', 'Date']), request_id=mid)
            call(req.execute, limiter, GET_UNITS * len(pending))
            if not failed: break
            limiter.throttled(); time.sleep(30); pending = failed
        else:
            raise RuntimeError(f'Too many transient Gmail API errors for {len(pending)} messages')
        with meta.open('a', encoding='utf-8') as f:
            for mid in todo[i:i + BATCH_SIZE]:
                m = results.get(mid)
                if not m: continue
                h = {x['name'].lower(): x['value'] for x in m.get('payload', {}).get('headers', [])}
                stamp = datetime.fromtimestamp(int(m['internalDate']) / 1000, timezone.utc).isoformat()
                f.write(json.dumps({'id': mid, 'thread_id': m.get('threadId', mid), 'email_ts': stamp, 'from_': h.get('from', ''), 'subject': h.get('subject', ''), 'labels': m.get('labelIds', []), 'snippet': m.get('snippet', ''), 'body_available': False}, ensure_ascii=False) + '\n')
            f.flush(); os.fsync(f.fileno())
        done += len(results)
        if (i // BATCH_SIZE) % 10 == 0: print(f'  fetched {done}/{len(todo)} | budget {limiter.budget}/min', flush=True)
    print(f'Sample complete: {done} messages appended to metadata.jsonl')


def sender_address(value):
    m = re.search(r'[\w.+=-]+@[\w-]+(?:\.[\w-]+)+', value or '')
    return m.group(0).lower() if m else ''


def sender_name(value):
    name = re.sub(r'[\w.+=-]+@[\w-]+(?:\.[\w-]+)+', '', value or '')
    return re.sub(r'[<>"]', '', name).strip()


def cmd_senders(a, base):
    by_year = year_ids(base); known = load_known(base)
    if not known: sys.exit('Run sample first.')
    year_of = {mid: year for year, ids in by_year.items() for mid in ids}
    sampled = Counter(year_of[mid] for mid in known if mid in year_of)
    # Scale each sampled message by how many real messages it represents in its year.
    weight = {year: len(by_year[year]) / sampled[year] for year in by_year if sampled[year]}
    sent_threads = {r['thread_id'] for r in known.values() if 'SENT' in (r.get('labels') or [])}
    stats = defaultdict(lambda: {'est': 0.0, 'sampled': 0, 'names': Counter(), 'years': set(), 'cats': Counter(), 'subjects': [], 'with_me': 0, 'hint': 0})
    for mid, r in known.items():
        if 'SENT' in (r.get('labels') or []): continue
        year = year_of.get(mid)
        if year is None or year not in weight: continue
        s = stats[sender_address(r.get('from_'))]
        s['est'] += weight[year]; s['sampled'] += 1; s['years'].add(year)
        name = sender_name(r.get('from_'))
        if name: s['names'][name] += 1
        s['cats'][next((l[9:].lower() for l in (r.get('labels') or []) if l.startswith('CATEGORY_')), 'none')] += 1
        if len(s['subjects']) < 4 and r.get('subject'): s['subjects'].append(r['subject'][:80])
        if r.get('thread_id') in sent_threads: s['with_me'] += 1
        if IMPORTANT_HINT.search(f"{r.get('subject', '')} {r.get('from_', '')}"): s['hint'] += 1
    total_est = sum(len(ids) for ids in by_year.values())
    rows = sorted(stats.items(), key=lambda kv: -kv[1]['est'])
    out = base / 'senders-review.csv'; covered = 0.0; written = 0
    with out.open('w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['decision', 'proposed', 'reason', 'sender', 'name', 'est_messages', 'sampled', 'years', 'categories', 'in_threads_with_me', 'subjects'])
        for addr, s in rows:
            if s['est'] < a.min_est: break
            cats = dict(s['cats'].most_common())
            commercial = (cats.get('promotions', 0) + cats.get('social', 0)) / s['sampled']
            if s['with_me'] or s['hint']:
                proposed, reason = 'keep', 'thread with me' if s['with_me'] else 'admin/legal keyword'
            elif AUTO_SENDER.search(addr) or commercial >= 0.5:
                proposed, reason = 'noise', 'automated sender' if AUTO_SENDER.search(addr) else 'promotions/social'
            else:
                proposed, reason = 'sample', 'unclear'
            years = sorted(s['years'])
            w.writerow(['', proposed, reason, addr, s['names'].most_common(1)[0][0] if s['names'] else '', round(s['est']), s['sampled'],
                        f'{years[0]}-{years[-1]}', ' '.join(f'{k}:{v}' for k, v in cats.items()), s['with_me'], ' | '.join(s['subjects'])])
            covered += s['est']; written += 1
    print(f'{written} senders written to {out.name}, covering ~{round(100 * covered / total_est, 1)}% of {total_est} messages (min est {a.min_est})')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--data', required=True, help='private data folder')
    p.add_argument('--units-per-minute', type=int, default=2500)
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('auth')
    s = sub.add_parser('list-ids'); s.add_argument('--first-year', type=int, default=2004)
    s = sub.add_parser('sample'); s.add_argument('--per-year', type=int, default=300, help='0 = every message'); s.add_argument('--seed', type=int, default=19)
    s = sub.add_parser('senders'); s.add_argument('--min-est', type=float, default=1)
    a = p.parse_args(); base = Path(a.data).expanduser().resolve()
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    {'auth': cmd_auth, 'list-ids': cmd_list_ids, 'sample': cmd_sample, 'senders': cmd_senders}[a.cmd](a, base)


if __name__ == '__main__': main()
