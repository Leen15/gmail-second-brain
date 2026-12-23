#!/usr/bin/env python3
"""Check the facts extracted by the LLM, so that they do not need a manual review.

Input:  review/facts.jsonl, written with prompts/extract-facts.md
Output: review/facts-to-save.jsonl  facts that passed every check, with their final tags
        review/facts-held.md        facts that are not saved, with the reason

A fact is saved only if it is certain, not sensitive, uses tags listed in tags.json,
cites downloaded threads and contains no credentials or bank details.
Slugs listed in review/saved.txt were saved in an earlier run and are skipped.
"""
import json, re, sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dump_threads import IBAN, SECRET_LINE  # noqa: E402

FIXED_TAGS = ['source:gmail', 'import:gmail-biography']
SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
CARD = re.compile(r'\b(?:\d[ -]?){15}\d\b')
MAX_TOPICS = 3


def load_tags(path):
    if not path.exists(): sys.exit(f'Missing {path}: copy tags.example.json there and edit it.')
    data = json.loads(path.read_text(encoding='utf-8'))
    allowed = {key: set(data.get(key, {})) for key in ('topics', 'people', 'projects')}
    for names in allowed.values():
        for name in names:
            if not SLUG.fullmatch(name): sys.exit(f'Invalid tag name {name!r} in {path.name}: use lowercase kebab-case.')
    return allowed


def is_date(value):
    try: date.fromisoformat(value); return True
    except (TypeError, ValueError): return False


def problems(fact, allowed, threads, seen):
    found = []; slug = fact.get('slug'); text = fact.get('text')
    if not isinstance(slug, str) or not SLUG.fullmatch(slug): found.append('invalid slug')
    elif slug in seen: found.append('duplicate slug')
    if not isinstance(text, str) or not text.strip(): found.append('missing text')
    elif SECRET_LINE.search(text) or IBAN.search(text) or CARD.search(text): found.append('possible credential or bank detail')
    if fact.get('certainty') != 'certain': found.append('not certain')
    if fact.get('sensitive') is not False: found.append('sensitive')
    if fact.get('date') is not None and not is_date(fact['date']): found.append('invalid date')
    for key in ('topics', 'people', 'projects'):
        values = fact.get(key, [])
        if not isinstance(values, list): found.append(f'{key} is not a list'); continue
        unknown = [str(v) for v in values if not isinstance(v, str) or v not in allowed[key]]
        if unknown: found.append(f"{key} not in tags.json: {', '.join(unknown)}")
    topics = fact.get('topics')
    if not isinstance(topics, list) or not 1 <= len(topics) <= MAX_TOPICS: found.append(f'needs 1 to {MAX_TOPICS} topics')
    sources = fact.get('threads')
    if not isinstance(sources, list) or not sources: found.append('no source thread')
    elif any(not isinstance(s, str) or s not in threads for s in sources): found.append('source thread not found')
    return found


def final_tags(fact):
    tags = [f'topic:{t}' for t in fact['topics']] + [f'person:{p}' for p in fact.get('people', [])] + [f'project:{p}' for p in fact.get('projects', [])]
    return FIXED_TAGS + sorted(set(tags))


def main():
    if len(sys.argv) != 2: sys.exit('Usage: check_facts.py <data folder>')
    base = Path(sys.argv[1]).expanduser().resolve(); review = base / 'review'
    source = review / 'facts.jsonl'
    if not source.exists(): sys.exit(f'Missing {source}: extract the facts first.')
    allowed = load_tags(base / 'tags.json')
    threads = {m for p in (review / 'threads').glob('*.md') for m in re.findall(r'(?m)^## Thread (\S+)', p.read_text(encoding='utf-8'))}
    saved_path = review / 'saved.txt'
    saved = set(saved_path.read_text(encoding='utf-8').split()) if saved_path.exists() else set()
    ready, held, seen, skipped = [], [], set(), 0
    for number, line in enumerate(source.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip(): continue
        try: fact = json.loads(line)
        except json.JSONDecodeError: fact = None
        if not isinstance(fact, dict): held.append((f'line {number}', line[:200], ['invalid JSON'])); continue
        found = problems(fact, allowed, threads, seen); slug = fact.get('slug')
        if isinstance(slug, str): seen.add(slug)
        if found: held.append((slug if isinstance(slug, str) else f'line {number}', fact.get('text', ''), found)); continue
        if slug in saved: skipped += 1; continue
        ready.append({'document_id': f'gmail-biography:{slug}', 'content': fact['text'].strip(), 'timestamp': fact.get('date'),
                      'tags': final_tags(fact), 'metadata': {'source_threads': ','.join(fact['threads'])}})
    (review / 'facts-to-save.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in ready), encoding='utf-8')
    (review / 'facts-held.md').write_text('# Facts not saved\n\n' + ''.join(f"- **{s}** ({'; '.join(why)}): {t}\n" for s, t, why in held), encoding='utf-8')
    print(f'{len(ready)} ready to save, {len(held)} held, {skipped} already saved')


if __name__ == '__main__': main()
