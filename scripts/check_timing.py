"""Check declared timing arithmetic, not acting quality or model execution."""
import argparse
import json
import math
from pathlib import Path
import sys

EPS = 1e-6


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('Timing values must be finite numbers')
    return float(value)


def check(data):
    issues, rows = [], []
    previous_end = None
    for shot in data['shots']:
        identity = shot['id']
        start, end = number(shot['start']), number(shot['end'])
        duration = end - start
        def issue(code, **details):
            issues.append({'shot': identity, 'code': code, **details})
        if start < 0 or duration <= 0:
            issue('invalid_window')
        if previous_end is not None and abs(start - previous_end) > EPS:
            issue('clip_gap_or_overlap', previous_end=previous_end, start=start)
        previous_end = end
        row = {'id': identity, 'duration': duration}
        if 'phases' in shot:
            values = [number(p['duration'] if isinstance(p, dict) else p) for p in shot['phases']]
            total = sum(values)
            row['phase_total'] = total
            if any(v < 0 for v in values):
                issue('negative_phase')
            if abs(total - duration) > EPS:
                issue('phase_total', available=duration, requested=total)
        if 'events' in shot:
            intervals = sorted((number(e['start']), number(e['end'])) for e in shot['events'])
            cursor = 0.0
            for a, b in intervals:
                if a < 0 or b <= a or b > duration + EPS:
                    issue('event_outside_window', start=a, end=b)
                if a > cursor + EPS:
                    issue('unallocated', start=cursor, end=a)
                if a < cursor - EPS and not shot.get('allow_overlap', False):
                    issue('undeclared_overlap', start=a, end=b)
                cursor = max(cursor, b)
            if cursor < duration - EPS:
                issue('unallocated', start=cursor, end=duration)
        rows.append(row)
    if 'total_duration' in data:
        total = number(data['total_duration'])
        shots = data['shots']
        if not shots or abs(number(shots[0]['start'])) > EPS or abs(number(shots[-1]['end']) - total) > EPS:
            issues.append({'shot': 'TOTAL', 'code': 'total_duration'})
    return {'ok': not issues, 'shots': rows, 'issues': issues}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path)
    args = parser.parse_args()
    try:
        result = check(json.loads(args.plan.read_text(encoding='utf-8-sig')))
        print(json.dumps(result, ensure_ascii=True))
        return 0 if result['ok'] else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
