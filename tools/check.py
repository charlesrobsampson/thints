#!/usr/bin/env python3
"""Consistency checker for the thints data files.

Run from anywhere:  python3 tools/check.py   (exit code 1 if any ERROR)
    --strict   treat warnings as errors
    --quiet    print only the summary line

Errors are things that break the site or teach something wrong
(missing ids, bad tags, answer keys out of range). Warnings are things
worth a look (a word in an example that doesn't parse as prefix + root).
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ['dictionary.json', 'semantic_groups.json', 'prefixes.json',
         'lessons.json', 'textbook.json', 'pronunciation.json', 'versions.json']

TAG_RE = re.compile(r'\{\{[^}]+\}\}')
SHAVIAN_CH = re.compile(r"[\U00010450-\U0001047F]")
SUFFIX_MENTION = re.compile(r"(?:suffix|ending in|ends? in)\W{0,3}([\U00010450-\U0001047F']+)")
WORD_RE = re.compile(r"[\U00010450-\U0001047F']+")

errors: list[str] = []
warnings: list[str] = []


def err(where, msg):
    errors.append(f'ERROR  {where}: {msg}')


def warn(where, msg):
    warnings.append(f'warn   {where}: {msg}')


# ── Load ──────────────────────────────────────

data = {}
for f in FILES:
    try:
        data[f] = json.loads((ROOT / f).read_text())
    except FileNotFoundError:
        err(f, 'missing')
    except json.JSONDecodeError as e:
        err(f, f'invalid JSON: {e}')
if errors:
    print('\n'.join(errors))
    sys.exit(1)

dictionary = data['dictionary.json']
prefixes = data['prefixes.json']
lessons_data = data['lessons.json']
textbook = data['textbook.json']
semantic = data['semantic_groups.json']

# Prefix index, built the same way as buildPrefixIndex() in the site.
prefix_index = {}
for g in prefixes['groups']:
    for fam in g['families'].values():
        for key, form in fam['forms'].items():
            prefix_index[key] = form
for key, op in prefixes['meta']['operators'].items():
    prefix_index[key] = op

PREFIX_SYMBOLS = sorted({f['symbol'] for f in prefix_index.values()}, key=len, reverse=True)
WORDS = {e['word'] for e in dictionary.values()}
# Real suffixes are what's left of a root after its vowel.
SUFFIXES = {e['word'][len(e['vowel']):] for e in dictionary.values()
            if e.get('vowel') and e['word'].startswith(e['vowel'])}
VOWELS = {e['vowel'] for e in dictionary.values() if e.get('vowel')}

# ── Tag resolution (mirrors src/utils/tagResolver.ts) ──


def resolve_tag(tag, where):
    inner = tag[2:-2].strip()
    if inner.startswith('dict:'):
        rest = inner[5:]
        if '.' not in rest:
            err(where, f'dict tag without field: {tag}')
            return tag
        id_, field = rest.rsplit('.', 1)
        entry = dictionary.get(id_)
        if entry is None:
            err(where, f'unknown dictionary id in {tag}')
            return f'[?{id_}]'
        if field in ('word', 'definition', 'group'):
            return entry[field]
        err(where, f'unsupported dict field in {tag} (the site only resolves word/definition/group here)')
        return entry['word']
    if inner.startswith('prefix:'):
        rest = inner[7:]
        if '-' not in rest:
            err(where, f'prefix tag without field: {tag}')
            return tag
        key, field = rest.rsplit('-', 1)
        entry = prefix_index.get(key)
        if entry is None:
            err(where, f'unknown prefix key in {tag}')
            return f'[?{key}]'
        return entry['label'] if field == 'label' else entry['symbol']
    if inner.startswith('invalid:'):
        return inner[8:]
    err(where, f'unknown tag {tag}')
    return tag


def resolve(s, where):
    if not isinstance(s, str):
        return s
    return TAG_RE.sub(lambda m: resolve_tag(m.group(0), where), s)


def parses(token):
    """True if a Shavian token is a root, a prefix, or prefix + root."""
    if token in WORDS or token in PREFIX_SYMBOLS:
        return True
    # prefixes stack (e.g. 𐑶 scale + 𐑤 end-of-number + digit 𐑸𐑑)
    return any(token.startswith(p) and parses(token[len(p):]) for p in PREFIX_SYMBOLS)


def check_sentence(s, where):
    for tok in WORD_RE.findall(s):
        if not parses(tok):
            warn(where, f'"{tok}" is not a root, a prefix, or prefix + root')


def walk_strings(obj, path):
    """Yield (path, string) for every string inside obj."""
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f'{path}[{i}]')
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f'{path}.{k}')


# ── Dictionary ────────────────────────────────

word_counts = Counter(e['word'] for e in dictionary.values())
for w, n in word_counts.items():
    if n > 1:
        ids = [k for k, e in dictionary.items() if e['word'] == w]
        err('dictionary', f'word {w} used by {n} entries: {ids}')
for id_, e in dictionary.items():
    for field in ('word', 'definition', 'group', 'translations'):
        if not e.get(field):
            err(f'dictionary {id_}', f'empty {field}')

# Semantic groups must agree with the dictionary.
for gid, g in semantic.items():
    if gid.startswith('_'):
        continue  # notes, not a group
    if 'ideas' not in g:
        # id-keyed groups (function words, aliases)
        for id_ in g:
            if id_ not in dictionary:
                err(f'semantic_groups {gid}', f'{id_} not in dictionary')
        continue
    if g.get('count') != len(g.get('ideas', [])):
        err(f'semantic_groups {gid}', f"count {g.get('count')} != {len(g.get('ideas', []))} ideas")
    for idea in g.get('ideas', []):
        e = dictionary.get(idea['id'])
        if e is None:
            err(f'semantic_groups {gid}', f"{idea['id']} not in dictionary")
            continue
        if e['group'] != g['label']:
            err(f'semantic_groups {gid}', f"{idea['id']} is in group '{e['group']}' in the dictionary")
        if idea.get('translations') != e['translations']:
            err(f'semantic_groups {gid}', f"{idea['id']} translations differ from dictionary")
        if idea.get('definition') != e['definition']:
            err(f'semantic_groups {gid}', f"{idea['id']} definition differs from dictionary")

# ── Lessons ───────────────────────────────────

lessons = lessons_data['lessons']
units = lessons_data['units']
section_ids = set()


def collect_sections(secs):
    for s in secs:
        section_ids.add(s['id'])
        collect_sections(s.get('subsections', []))


for ch in textbook['chapters']:
    section_ids.add(ch['id'])
    collect_sections(ch['sections'])

seen_in_units = Counter()
layout = []
for u in units:
    for lid in u['lessons']:
        seen_in_units[lid] += 1
        layout.append(lid)
        if lid not in lessons:
            err(f'unit {u["id"]}', f'lists missing lesson {lid}')
        elif lessons[lid]['unit'] != u['id']:
            err(f'lesson {lid}', f"unit is {lessons[lid]['unit']} but it is listed in {u['id']}")
for lid in lessons:
    if seen_in_units[lid] != 1:
        err(f'lesson {lid}', f'appears in {seen_in_units[lid]} units (should be 1)')
for i, lid in enumerate(layout, 1):
    if lid in lessons and lessons[lid].get('order') != i:
        err(f'lesson {lid}', f"order {lessons[lid].get('order')} but it is #{i} in the unit layout")
if lessons_data['meta'].get('totalLessons') != len(lessons):
    err('lessons meta', f"totalLessons {lessons_data['meta'].get('totalLessons')} != {len(lessons)}")

qids = Counter()
word_sets = Counter()
for lid, L in lessons.items():
    if L.get('id') != lid:
        err(f'lesson {lid}', f"id field is {L.get('id')}")
    for path, s in walk_strings(L, lid):
        resolve(s, path)
    for w in L.get('wordIds', []):
        if w not in dictionary:
            err(f'lesson {lid}', f'wordId {w} not in dictionary')
    word_sets[tuple(sorted(L.get('wordIds', [])))] += 1

    for gb in L.get('grammar', []):
        ref = gb.get('textbookRef')
        if ref and ref not in section_ids:
            err(f'{lid} {gb["id"]}', f'textbookRef {ref} is not a textbook section')
        for ex in gb.get('examples', []):
            check_sentence(resolve(ex['shavian'], gb['id']), f'{lid} {gb["id"]} example')
            for part in ex.get('breakdown', []):
                p = resolve(part['part'], gb['id'])
                if part['role'] == 'suffix' and p not in SUFFIXES:
                    err(f'{lid} {gb["id"]}', f'breakdown suffix {p} is not a real suffix')
                if part['role'] == 'vowel' and p not in VOWELS:
                    err(f'{lid} {gb["id"]}', f'breakdown vowel {p} is not a vowel')

    # Suffixes named in prose ("suffix 𐑯𐑑", "words ending in 𐑛𐑟") must be real.
    for path, s in walk_strings(L, lid):
        for m in SUFFIX_MENTION.finditer(resolve(s, path)):
            if m.group(1) not in SUFFIXES:
                err(path, f'"{m.group(0)}" — {m.group(1)} is not a real suffix')

    if not L.get('practice'):
        err(f'lesson {lid}', 'has no practice questions')
    for q in L.get('practice', []):
        where = f'{lid} {q.get("id")}'
        qids[q.get('id')] += 1
        t = q.get('type')
        if t == 'multipleChoice':
            opts = q.get('options') or []
            ci = q.get('correctIndex')
            if len(opts) < 2:
                err(where, 'fewer than 2 options')
            if not isinstance(ci, int) or not 0 <= ci < len(opts):
                err(where, f'correctIndex {ci} out of range for {len(opts)} options')
            resolved = [resolve(o, where) for o in opts]
            for o, n in Counter(resolved).items():
                if n > 1:
                    err(where, f'duplicate option "{o}"')
            if any('{{invalid:' in o for o in opts):
                warn(where, 'option uses {{invalid:}} — the strikethrough gives the answer away')
            if not q.get('explanation'):
                warn(where, 'no explanation')
        elif t == 'wordMatch':
            pairs = q.get('pairs') or []
            if len(pairs) < 2:
                err(where, 'fewer than 2 pairs')
            for side in ('shavian', 'english'):
                vals = [resolve(p[side], where) for p in pairs]
                for v, n in Counter(vals).items():
                    if n > 1:
                        err(where, f'duplicate {side} "{v}" (matching becomes ambiguous)')
        elif t == 'buildSentence':
            # answer: list of chunks (each a list of tiles that stay together, in order);
            # chunks may be rearranged freely except those listed in `fixed`.
            chunks = q.get('answer') or []
            if not chunks or not all(isinstance(c, list) and c for c in chunks):
                err(where, 'answer must be a non-empty list of non-empty chunks')
                continue
            tiles = [resolve(x, where) for c in chunks for x in c]
            if len(tiles) < 2:
                err(where, 'answer needs at least 2 tiles')
            for f in q.get('fixed', []):
                if not isinstance(f, int) or not 0 <= f < len(chunks):
                    err(where, f'fixed index {f} out of range')
            for x in q.get('distractors', []):
                if resolve(x, where) in tiles:
                    err(where, f'distractor "{resolve(x, where)}" is also in the answer')
            for v, n in Counter(tiles).items():
                if n > 1:
                    warn(where, f'tile "{v}" appears {n} times in the answer')
            check_sentence(' '.join(tiles), where)
            if not q.get('explanation'):
                warn(where, 'no explanation')
        else:
            err(where, f'unknown question type {t}')

for qid, n in qids.items():
    if n > 1:
        err('lessons', f'question id {qid} used {n} times')
for ws, n in word_sets.items():
    if n > 2 and ws:
        users = [lid for lid, L in lessons.items() if tuple(sorted(L.get('wordIds', []))) == ws]
        warn('lessons', f'{n} lessons show the same word cards: {users}')

# ── Textbook ──────────────────────────────────

def textbook_sections(secs):
    for sec in secs:
        yield sec
        yield from textbook_sections(sec.get('subsections', []))


for ch in textbook['chapters']:
    for path, s in walk_strings(ch, ch['id']):
        resolve(s, path)
    for sec in textbook_sections(ch['sections']):
        for ex in sec.get('examples', []) or []:
            check_sentence(resolve(ex['shavian'], sec['id']), f'textbook {sec["id"]} example')
            for part in ex.get('breakdown', []):
                p = resolve(part['part'], sec['id'])
                if part['role'] == 'suffix' and p not in SUFFIXES:
                    err(f'textbook {sec["id"]}', f'breakdown suffix {p} is not a real suffix')

# ── Report ────────────────────────────────────

strict = '--strict' in sys.argv
if '--quiet' not in sys.argv:
    for line in errors + warnings:
        print(line)
failed = bool(errors) or (strict and bool(warnings))
print(f'\n{len(errors)} errors, {len(warnings)} warnings — {"FAIL" if failed else "ok"}')
sys.exit(1 if failed else 0)
