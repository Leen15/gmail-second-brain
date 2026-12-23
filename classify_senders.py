#!/usr/bin/env python3
"""Classify senders with generic heuristics plus the personal rules in rules.json.

  classify   senders-review.csv -> senders-classified.csv
  select     senders marked keep -> selection-keep.tsv, input of dump_threads.py

Decisions: keep (read), noise (automated), exclude (out of scope), ask (decide by hand).
To decide, add a rule to rules.json and run classify again: the CSV is regenerated.
"""
import argparse, csv, json, re, sys
from pathlib import Path

DECISIONS = {'keep', 'noise', 'exclude', 'ask'}
AUTOMATED = re.compile(r'no[._-]?reply|do[._-]?not[._-]?reply|newsletter|notifica|notification|notifier|mailer|^news@|marketing|bounce|alert|digest|^updates?@|promo|^info@|status|forum|^calendar-|^drive-shares|^billing@|^orders?@|^shipment|^transaction|^feedback@|^servizioclienti@', re.I)
PERSONAL_DOMAIN = re.compile(r'@(?:gmail|googlemail|hotmail|live|outlook|yahoo|libero|virgilio|tin|alice|tiscali|fastwebnet|icloud|me|email)\.', re.I)
SENDERS_PER_FILE = 10


def load_rules(path):
    if not path.exists(): sys.exit(f'Missing {path}: copy rules.example.json there and edit it.')
    data = json.loads(path.read_text(encoding='utf-8')); rules = []
    for r in data.get('rules', []):
        if r['decision'] not in DECISIONS: sys.exit(f"Invalid decision {r['decision']!r} for {r['pattern']!r}")
        rules.append((re.compile(r['pattern'], re.I), r['decision'], r.get('reason', 'personal rule')))
    return rules, data.get('ask_threshold', 60)


def classify(row, rules, ask_threshold):
    sender = row['sender']; many = int(row['est_messages']) >= ask_threshold
    for pattern, decision, reason in rules:
        if pattern.search(sender): return decision, reason
    if not sender: return 'noise', 'missing sender'
    talked = row['in_threads_with_me'] != '0'
    # A PEC (certified mail) or an admin/legal keyword is worth a look even when automated.
    if re.search(r'@(?:[\w-]+\.)*pec\.', sender, re.I) or row['reason'] == 'admin/legal keyword':
        return ('ask', 'admin/legal, many messages') if many else ('keep', 'admin/legal, few messages')
    if AUTOMATED.search(sender) and not talked: return 'noise', 'automated sender'
    if re.search(r'promotions:\d+|social:\d+', row['categories']) and not talked: return 'noise', 'promotions/social'
    if many and not talked and not PERSONAL_DOMAIN.search(sender): return 'ask', 'many messages, unclear'
    return 'keep', 'person or low volume'


def cmd_classify(a, base):
    rules, threshold = load_rules(base / 'rules.json')
    source = base / 'senders-review.csv'
    if not source.exists(): sys.exit('Run "gmail_census.py senders" first.')
    with source.open(encoding='utf-8') as f: rows = list(csv.DictReader(f))
    if not rows: sys.exit('senders-review.csv is empty.')
    for row in rows: row['decision'], row['reason'] = classify(row, rules, threshold)
    with (base / 'senders-classified.csv').open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    for d in sorted(DECISIONS):
        chosen = [r for r in rows if r['decision'] == d]
        print(f"{d}: {len(chosen)} senders, ~{sum(int(r['est_messages']) for r in chosen)} messages")


def cmd_select(a, base):
    source = base / 'senders-classified.csv'
    if not source.exists(): sys.exit('Run classify first.')
    with source.open(encoding='utf-8') as f:
        kept = [r['sender'] for r in csv.DictReader(f) if r['decision'] == 'keep' and r['sender'] and a.min <= int(r['est_messages']) <= a.max]
    lines = [f'keep-{i // SENDERS_PER_FILE + 1:03d}\t{{from:{s} to:{s}}}\t{a.threads}' for i, s in enumerate(kept)]
    (base / 'selection-keep.tsv').write_text('# label\tgmail query\tmax threads\n' + '\n'.join(lines) + '\n', encoding='utf-8')
    print(f'{len(kept)} senders, at most {len(kept) * a.threads} threads -> selection-keep.tsv')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--data', required=True, help='private data folder')
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('classify')
    s = sub.add_parser('select'); s.add_argument('--min', type=int, default=0, help='minimum estimated messages')
    s.add_argument('--max', type=int, default=10**9, help='maximum estimated messages'); s.add_argument('--threads', type=int, default=6, help='threads per sender')
    a = p.parse_args(); base = Path(a.data).expanduser().resolve()
    {'classify': cmd_classify, 'select': cmd_select}[a.cmd](a, base)


if __name__ == '__main__': main()
