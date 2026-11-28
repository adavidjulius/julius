#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
FILES = [
    ROOT / 'README.md',
    ROOT / 'CONTRIBUTING.md',
    ROOT / 'SECURITY.md',
    ROOT / 'CODE_OF_CONDUCT.md',
    ROOT / '.github' / 'FUNDING.yml',
]
FILES.extend(sorted((ROOT / 'docs').rglob('*.md')) if (ROOT / 'docs').exists() else [])

FORBIDDEN = {
    r'february-code': 'remove stale upstream february-code references in Julius docs',
    r'ultraworkers/february': 'remove stale upstream repository links in Julius docs',
    r'ultraworkers': 'remove stale upstream sponsor/owner references in Julius docs',
    r'Yeachan-Heo': 'remove stale upstream sponsor references in Julius docs',
    r'discord\.gg/6ztZB9jvWq': 'remove stale upstream Discord invite links',
    r'assets/february-hero\.jpeg': 'replace stale hero image reference with Julius brand asset',
    r'assets/instructkr\.png': 'remove stale instructkr image reference',
}

errors: list[str] = []
for path in FILES:
    if not path.exists():
        continue
    text = path.read_text(encoding='utf-8')
    for pattern, message in FORBIDDEN.items():
        for match in re.finditer(pattern, text, re.IGNORECASE):
            line = text.count('\n', 0, match.start()) + 1
            errors.append(f'{path.relative_to(ROOT)}:{line}: {message}')

if errors:
    print('doc source-of-truth check failed:', file=sys.stderr)
    for error in errors:
        print(f'  - {error}', file=sys.stderr)
    sys.exit(1)

print('doc source-of-truth check passed')
