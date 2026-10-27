"""Register immutable source snapshots and list unmerged feedback; this does not read or learn their meaning."""
import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

DEFAULT_LIBRARY = Path(__file__).resolve().parents[1] / 'library'


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def load(library):
    path = library / 'sources.json'
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {'schema_version': 1, 'sources': []}


def register(args):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', args.id):
        raise ValueError('Invalid source id')
    date.fromisoformat(args.date)
    files = [Path(p).resolve(strict=True) for p in args.file]
    if not all(p.is_file() for p in files):
        raise ValueError('Each source must be a file')
    hashes = [digest(p) for p in files]
    library = args.library.resolve()
    library.mkdir(parents=True, exist_ok=True)
    lock = library / '.source-write.lock'
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise ValueError('Another source update is running; retry after it completes') from exc
    os.close(descriptor)
    try:
        registry = load(library)
        for item in registry['sources']:
            if item['id'] == args.id and [f['sha256'] for f in item['files']] != hashes:
                raise ValueError('Source id already exists with different bytes; use a new id')
        for item in registry['sources']:
            if [f['sha256'] for f in item['files']] == hashes:
                return {'status': 'duplicate', 'source_id': item['id']}
        parent = library / 'sources'
        parent.mkdir(exist_ok=True)
        target = parent / args.id
        if target.exists():
            raise ValueError('Unregistered source directory exists; inspect before retrying')
        # Staging and its automatic cleanup are confined to the resolved library.
        with tempfile.TemporaryDirectory(prefix='.staging-', dir=parent) as temporary:
            staging = Path(temporary).resolve()
            if not staging.is_relative_to(library):
                raise ValueError('Staging escaped library')
            records = []
            for number, (source, expected) in enumerate(zip(files, hashes), 1):
                name = f'{number:02d}-{source.name}'
                copied = staging / name
                shutil.copyfile(source, copied)
                if digest(copied) != expected:
                    raise ValueError('Source changed during copy; retry with stable input')
                records.append({'path': f'sources/{args.id}/{name}', 'original_name': source.name,
                                'sha256': expected, 'bytes': copied.stat().st_size})
            target.mkdir()
            for copied in staging.iterdir():
                copied.rename(target / copied.name)
        item = {'id': args.id, 'title': args.title, 'kind': args.kind, 'date': args.date,
                'reading_status': 'registered-unread', 'files': records}
        registry['sources'].append(item)
        descriptor, temporary = tempfile.mkstemp(prefix='.registry-', dir=library)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(registry, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(temporary, library / 'sources.json')
        return {'status': 'registered', 'source_id': args.id, 'files': len(records)}
    finally:
        lock.unlink()


def verify(library):
    library = library.resolve()
    issues = []
    registry = load(library)
    count = 0
    ids = set()
    for item in registry['sources']:
        if item['id'] in ids:
            issues.append({'source': item['id'], 'error': 'duplicate_id'})
        ids.add(item['id'])
        for record in item['files']:
            path = (library / record['path']).resolve()
            if not path.is_relative_to(library) or not path.is_file():
                issues.append({'source': item['id'], 'file': record['path'], 'error': 'missing_or_outside_library'})
            elif digest(path) != record['sha256']:
                issues.append({'source': item['id'], 'file': record['path'], 'error': 'hash_mismatch'})
            count += 1
    return {'ok': not issues, 'sources': len(ids), 'files': count, 'issues': issues}


FEEDBACK_FIELDS = {'scene': '场面', 'model': '模型与输入', 'scope': '适用范围', 'methods': '相关方法',
                   'change': '改法', 'evidence': '证据状态'}
MERGED = re.compile(r'^\s*[-*]?\s*已合并至\s*(.+)$', re.M)


def feedback(library, include_merged=False):
    """List light-path feedback records; a record is merged once it has a 已合并至 line."""
    library = library.resolve()
    pending, merged = [], []
    for path in sorted((library / 'feedback').glob('*.md')):
        if path.name.lower() == 'readme.md':
            continue
        text = path.read_text(encoding='utf-8-sig')
        title = re.search(r'^#\s+(.+)$', text, re.M)
        entry = {'file': path.relative_to(library).as_posix(), 'title': title.group(1).strip() if title else path.stem}
        for key, name in FEEDBACK_FIELDS.items():
            field = re.search(r'^\s*-\s*' + name + r'\s*[：:]\s*(.*)$', text, re.M)
            entry[key] = field.group(1).strip() if field else ''
        mark = MERGED.search(text)
        if mark:
            merged.append({**entry, 'merged_into': mark.group(1).strip()})
        else:
            pending.append(entry)
    result = {'pending': pending}
    if include_merged:
        result['merged'] = merged
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    add = commands.add_parser('add')
    add.add_argument('--library', type=Path, default=DEFAULT_LIBRARY)
    for field in ['id', 'title', 'kind', 'date']:
        add.add_argument('--' + field, required=True)
    add.add_argument('--file', action='append', required=True)
    for command in ['verify', 'list']:
        sub = commands.add_parser(command)
        sub.add_argument('--library', type=Path, default=DEFAULT_LIBRARY)
    pending = commands.add_parser('feedback', help='list feedback records not yet merged into method cards')
    pending.add_argument('--library', type=Path, default=DEFAULT_LIBRARY)
    pending.add_argument('--all', action='store_true', help='also list merged records')
    args = parser.parse_args()
    try:
        if args.command == 'add':
            result = register(args)
        elif args.command == 'verify':
            result = verify(args.library)
        elif args.command == 'feedback':
            result = feedback(args.library, args.all)
        else:
            result = load(args.library)
        print(json.dumps(result, ensure_ascii=True))
        return 1 if result.get('ok') is False else 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
