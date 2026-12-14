"""Validate and query docs/state-index.md. Standard library only, no device access."""
import argparse
import ast
import collections
import json
from pathlib import Path
import re
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
HUB = 'server/main/xiaozhi-server'
BASE = {'legacy': 'client/web', 'ui': 'client/web/v2', 'client': 'client/thinksmart_client', 'system': 'system',
        'hub': HUB + '/core', 'admin': HUB + '/core/admin/static', 'tutor': HUB + '/tutor'}


def read_index():
    seen = set()
    source = {}
    for num, line in enumerate((ROOT / 'docs/state-index.md').read_text().splitlines(), 1):
        if not line.startswith('| ') or line.startswith('| ID '):
            continue
        key, owner, stages, rule = [s.strip() for s in line.strip('|').split('|')]
        area = key.split('.')[0]
        if area not in BASE or not re.fullmatch(r'[a-z]+\.[a-z0-9-]+', key) or key in seen:
            raise ValueError(f'L{num} invalid or duplicate id {key}')
        seen.add(key)
        path, symbol = owner.strip('`').split('#')
        path = BASE[area] + '/' + path
        if path not in source:
            source[path] = (ROOT / path).read_text()
        found = re.search(r'(?<![\w$])' + re.escape(symbol) + r'(?![\w$])', source[path])
        if not found or not rule or '→' not in stages:
            raise ValueError(f'L{num} check anchor or transition {key}: {owner}')
        yield dict(id=key, path=path, symbol=symbol, line=source[path].count('\n', 0, found.start()) + 1,
                   transitions=stages, invariant=rule)
    if not seen or set(BASE) != {k.split('.')[0] for k in seen}:
        raise ValueError('missing state domain')


def candidates():
    """Heuristic only. Look for repeatedly assigned flags and phases, plus timer owners."""
    for area, base in BASE.items():
        for file in sorted((ROOT / base).rglob('*')):
            rel = file.relative_to(ROOT / base)
            if area == 'legacy' and rel != Path('app.js'):
                continue
            if any(part in ('vendor', 'lunar_python', 'node_modules', '__pycache__') for part in rel.parts):
                continue
            if file.name.startswith('test_') or file.name in ('qrcode.js', 'demo.js'):
                continue
            if area == 'hub' and rel.parts[:2] == ('admin', 'static'):
                continue
            if file.suffix == '.py' or file.name in ('thinksmart-update', 'thinksmart-mic', 'thinksmart-net-ctl'):
                counts = collections.Counter()
                with warnings.catch_warnings():
                    # Upstream prompts contain escaped Markdown. Parse errors still fail the scan.
                    warnings.filterwarnings('ignore', category=SyntaxWarning, message='.*invalid escape.*')
                    tree = ast.parse(file.read_text(), filename=str(file))
                for node in ast.walk(tree):
                    if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                        continue
                    value = node.value
                    if not isinstance(value, ast.Constant) or type(value.value) not in (str, bool, type(None)):
                        continue
                    for target in node.targets if isinstance(node, ast.Assign) else (node.target,):
                        if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                            counts[target.attr] += 1
                names = sorted(k for k, v in counts.items() if v > 1)
            elif file.suffix in ('.js', '.html'):
                names = sorted(set(re.findall(r'\.(\w+)\s*=\s*(?:true\b|false\b|null\b|setInterval\(|setTimeout\()', file.read_text())))
            else:
                continue
            if names:
                yield dict(path=str(file.relative_to(ROOT)), flags=names)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--json', action='store_true')
    p.add_argument('--find', default='', help='filter by id, file, symbol or keyword')
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--flags', action='store_true', help='show candidate fields even in indexed files')
    mode.add_argument('--scan', action='store_true', help='flag candidate source files without an indexed owner')
    args = p.parse_args()
    rows = list(read_index())
    if args.scan or args.flags:
        known = {r['path'] for r in rows}
        rows = [r for r in candidates() if args.flags or r['path'] not in known]
    rows = [r for r in rows if args.find.casefold() in str(r).casefold()]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    elif args.scan or args.flags:
        if not rows:
            print('No matching candidate files')
        for r in rows:
            print(r['path'], *r['flags'])
    elif args.find:
        for r in rows:
            print('{id} {path}:{line} #{symbol}\n  {transitions}  {invariant}'.format(**r))
    else:
        print('Verified', len(rows), 'state entries', dict(collections.Counter(r['id'].split('.')[0] for r in rows)))
    return int(bool(args.find) and not rows)


if __name__ == '__main__':
    sys.exit(main())
