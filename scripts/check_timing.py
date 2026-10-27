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


# Delivery markdown follows references/delivery-template.md.
DASH = r'\s*[–—\-~～]\s*'
HEADING = re.compile(r'^#{2,4}\s*(S[\w-]*)\s*[｜|]\s*([\d.]+)' + DASH + r'([\d.]+)\s*秒[^\n]*$', re.M)
NEXT_HEADING = re.compile(r'^#{1,4}\s', re.M)
CODE_BLOCK = re.compile(r'```[^\n]*\n(.*?)```', re.S)
LEAD = re.compile(r'\s*([\d.]+)\s*秒')
STEP = re.compile(r'^\s*([\d.]+)' + DASH + r'([\d.]+)\s*秒\s*[：:](.*)$', re.M)
TABLE_ROW = re.compile(r'^\|\s*(S[\w-]*)\s*\|\s*([\d.]+)' + DASH + r'([\d.]+)\s*秒', re.M)
# Quoted speech after a speaking verb; quoted sound effects such as “咔” are not dialogue.
SPEECH = re.compile(r'(?:说|问|答|喊|叫|念|道|低语|回答)[^“”\n]{0,12}?[：:]\s*“([^”]+)”'
                    r'|(?:says?|asks?|shouts?|whispers?)[^"\n]{0,20}?[:,]\s*"([^"]+)"', re.I)


ASSET_SECTION = re.compile(r'^##\s*素材表\s*$(.*?)(?=^##\s)', re.M | re.S)
ASSET_ROW = re.compile(r'^\|\s*(@[^|<>]+?)\s*\|', re.M)
NUMBERED_LABEL = re.compile(r'@(?:Image|Video|Audio|图片|视频|音频)\s*\d+|@\d+(?!\d)', re.I)


def check_assets(text):
    """Labels in prompt blocks must be listed in 素材表, and listed labels must be used."""
    section = ASSET_SECTION.search(text + '\n## end\n')
    listed = [label.strip() for label in ASSET_ROW.findall(section.group(1))] if section else []
    prompts = '\n'.join(CODE_BLOCK.findall(text))
    issues = []
    for label in listed:
        if label not in prompts:
            issues.append({'shot': 'ASSETS', 'code': 'asset_unused', 'label': label})
    normalized = {re.sub(r'\s+', '', label).lower() for label in listed}
    for label in sorted(set(NUMBERED_LABEL.findall(prompts))):
        if re.sub(r'\s+', '', label).lower() not in normalized:
            issues.append({'shot': 'ASSETS', 'code': 'asset_unlisted', 'label': label})
    return issues


def parse_delivery(text):
    """Turn a delivery document into a timing plan plus structural issues."""
    shots, issues, seen = [], [], set()
    headings = list(HEADING.finditer(text))
    for m in headings:
        identity, start, end = m.group(1), float(m.group(2)), float(m.group(3))
        if identity in seen:
            issues.append({'shot': identity, 'code': 'duplicate_shot'})
        seen.add(identity)
        following = NEXT_HEADING.search(text, m.end())
        span = text[m.end():following.start() if following else len(text)]
        shot = {'id': identity, 'start': start, 'end': end}
        block = CODE_BLOCK.search(span)
        if block:
            body = block.group(1)
            lead = LEAD.match(body)
            if lead and abs(float(lead.group(1)) - (end - start)) > EPS:
                issues.append({'shot': identity, 'code': 'lead_duration',
                               'heading': round(end - start, 2), 'body': float(lead.group(1))})
            steps = list(STEP.finditer(body))
            if steps:
                shot['events'] = [{'start': float(s.group(1)), 'end': float(s.group(2))} for s in steps]
            dialogue = []
            for s in steps:
                for q in SPEECH.finditer(s.group(3)):
                    dialogue.append({'text': q.group(1) or q.group(2),
                                     'start': float(s.group(1)), 'end': float(s.group(2))})
            untimed = STEP.sub('', body)
            dialogue += [{'text': q.group(1) or q.group(2)} for q in SPEECH.finditer(untimed)]
            if dialogue:
                shot['dialogue'] = dialogue
        shots.append(shot)
    if not shots:
        raise ValueError('No shot headings like "### S01｜0–4秒｜…" found')
    issues += check_assets(text)
    windows = {s['id']: (s['start'], s['end']) for s in shots}
    for row in TABLE_ROW.finditer(text):
        identity, a, b = row.group(1), float(row.group(2)), float(row.group(3))
        if identity in windows and (abs(windows[identity][0] - a) > EPS or abs(windows[identity][1] - b) > EPS):
            issues.append({'shot': identity, 'code': 'table_mismatch', 'table': [a, b],
                           'heading': list(windows[identity])})
    return {'shots': shots}, issues


def check_delivery(text, total=None):
    plan, issues = parse_delivery(text)
    if total is not None:
        plan['total_duration'] = total
    result = check(plan)
    result['issues'] = issues + result['issues']
    result['ok'] = not result['issues']
    result['total'] = plan['shots'][-1]['end']
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('plan', type=Path, nargs='?', help='timing plan JSON')
    source.add_argument('--delivery', type=Path, help='delivery markdown written with the delivery template')
    parser.add_argument('--total', type=float, help='expected total seconds (delivery mode)')
    args = parser.parse_args()
    try:
        if args.delivery:
            result = check_delivery(args.delivery.read_text(encoding='utf-8-sig'), args.total)
        else:
            result = check(json.loads(args.plan.read_text(encoding='utf-8-sig')))
        print(json.dumps(result, ensure_ascii=True))
        return 0 if result['ok'] else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
