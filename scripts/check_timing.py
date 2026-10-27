"""Check declared timing arithmetic and estimated dialogue length, not acting quality or model execution."""
import argparse
import json
import math
from pathlib import Path
import re
import sys

EPS = 1e-6
# Text-based speaking-rate estimates; real recordings should replace them.
DEFAULT_RATES = {'cjk_chars_per_second': 4.5, 'words_per_second': 2.5, 'pause_seconds': 0.25}
DEFAULT_MARGIN = 0.5
TIGHT_RATIO = 0.85
CJK = re.compile(r'[㐀-䶿一-鿿぀-ヿ가-힯]')
WORD = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
# Internal breaks only; the final punctuation of a line is not a pause.
BREAK = re.compile(r'[，,。.！!？?；;：:…—]+(?=.*[\w㐀-鿿])')


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('Timing values must be finite numbers')
    return float(value)


def speech_seconds(text, rates):
    cjk = len(CJK.findall(text))
    words = len(WORD.findall(CJK.sub(' ', text)))
    pauses = len(BREAK.findall(text))
    return round(cjk / rates['cjk_chars_per_second'] + words / rates['words_per_second']
                 + pauses * rates['pause_seconds'], 2)


def check(data):
    issues, warnings, rows = [], [], []
    rates = {**DEFAULT_RATES, **{k: number(v) for k, v in data.get('speech_rates', {}).items()}}
    margin = number(data.get('dialogue_margin', DEFAULT_MARGIN))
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
        if 'dialogue' in shot:
            spoken = 0.0
            for line in shot['dialogue']:
                estimate = number(line['seconds']) if 'seconds' in line else speech_seconds(line['text'], rates)
                spoken += estimate
                label = line.get('speaker', '')
                if 'start' in line and 'end' in line:
                    a, b = number(line['start']), number(line['end'])
                    if a < 0 or b <= a or b > duration + EPS:
                        issue('dialogue_outside_window', speaker=label, start=a, end=b)
                    elif estimate > b - a + EPS:
                        issue('dialogue_overrun', speaker=label, text=line.get('text', ''),
                              estimated=estimate, available=round(b - a, 2))
                    elif estimate > (b - a) * TIGHT_RATIO:
                        warnings.append({'shot': identity, 'code': 'dialogue_tight', 'speaker': label,
                                         'estimated': estimate, 'available': round(b - a, 2)})
            row['dialogue_estimate'] = round(spoken, 2)
            if spoken + margin > duration + EPS:
                issue('dialogue_total', estimated=round(spoken, 2), margin=margin, available=duration)
        rows.append(row)
    if 'total_duration' in data:
        total = number(data['total_duration'])
        shots = data['shots']
        if not shots or abs(number(shots[0]['start'])) > EPS or abs(number(shots[-1]['end']) - total) > EPS:
            issues.append({'shot': 'TOTAL', 'code': 'total_duration'})
    return {'ok': not issues, 'shots': rows, 'issues': issues, 'warnings': warnings}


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
