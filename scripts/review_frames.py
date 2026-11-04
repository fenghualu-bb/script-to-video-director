"""Extract review frames from a generated video and lay them out as labelled contact sheets.

Frames are taken every --every seconds plus at the start, middle and end of each beat, so each
beat of the prompt can be checked against what the model actually rendered. Needs ffmpeg and
ffprobe on PATH and Pillow. Writes frames/, sheet-*.jpg and review.md into --out.
"""
import argparse
import json
import math
from pathlib import Path
import re
import subprocess
import sys

DASH = r'\s*[–—\-~～]\s*'
BEAT_SPEC = re.compile(r'([\d.]+)' + DASH + r'([\d.]+)')
FONT_CANDIDATES = ['C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/simhei.ttf',
                   '/System/Library/Fonts/PingFang.ttc', '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc']
# 人体完整 comes first: a body fused into furniture or missing limbs makes the clip unusable
# regardless of everything else, and it is easy to miss on thumbnails.
CHECKS = ['人体完整与接地', '身份', '服装道具与归属', '动作与物理', '运镜', '光', '时间', '声音（人听）', '文字', '提示词里的验收数']


def run(args):
    return subprocess.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')


def duration_of(video):
    result = run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(video)])
    if result.returncode != 0:
        raise ValueError('ffprobe failed: ' + result.stderr.strip()[:200])
    return float(json.loads(result.stdout)['format']['duration'])


def parse_beats(spec):
    beats = []
    for part in spec.split(','):
        m = BEAT_SPEC.fullmatch(part.strip())
        if not m or float(m.group(2)) <= float(m.group(1)):
            raise ValueError(f'Bad beat "{part}"; use like 0-3,3-6')
        beats.append((float(m.group(1)), float(m.group(2))))
    return beats


def beats_from_delivery(path, shot=None):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import check_timing
    plan, _, _ = check_timing.parse_delivery(Path(path).read_text(encoding='utf-8-sig'))
    shots = [s for s in plan['shots'] if shot is None or s['id'] == shot]
    if not shots:
        raise ValueError(f'Shot {shot} not found in delivery')
    events = shots[0].get('events') or [{'start': 0.0, 'end': shots[0]['end'] - shots[0]['start']}]
    return [(e['start'], e['end']) for e in events]


def sample_times(length, every, beats):
    marks = {}
    t = 0.0
    while t < length - 1e-6:
        marks.setdefault(round(t, 2), '')
        t += every
    for i, (a, b) in enumerate(beats, 1):
        for label, value in (('起', a + 0.1), ('中', (a + b) / 2), ('末', b - 0.1)):
            value = round(min(max(value, 0.0), max(length - 0.05, 0.0)), 2)
            marks[value] = (marks.get(value, '') + f' 拍{i}{label}').strip()
    return sorted(marks.items())


def extract(video, when, target, width=None):
    scale = ['-vf', f'scale={width}:-2'] if width else []
    result = run(['ffmpeg', '-v', 'error', '-y', '-ss', f'{when:.2f}', '-i', str(video), '-frames:v', '1',
                  *scale, '-q:v', '2', str(target)])
    if result.returncode != 0 or not target.exists():
        raise ValueError(f'ffmpeg could not read a frame at {when:.2f}s: ' + result.stderr.strip()[:200])


def load_font(size):
    from PIL import ImageFont
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def build_sheets(items, out, columns, per_sheet):
    from PIL import Image, ImageDraw
    font = load_font(18)
    sheets = []
    for n in range(math.ceil(len(items) / per_sheet)):
        chunk = items[n * per_sheet:(n + 1) * per_sheet]
        first = Image.open(chunk[0][2])
        w, h = first.size
        label_h = 30
        rows = math.ceil(len(chunk) / columns)
        sheet = Image.new('RGB', (columns * w, rows * (h + label_h)), 'white')
        draw = ImageDraw.Draw(sheet)
        for i, (when, label, path) in enumerate(chunk):
            x, y = (i % columns) * w, (i // columns) * (h + label_h)
            sheet.paste(Image.open(path).convert('RGB').resize((w, h)), (x, y + label_h))
            draw.text((x + 6, y + 4), f'{when:.2f}s {label}', fill='black', font=font)
        target = out / f'sheet-{n + 1}.jpg'
        sheet.save(target, quality=88)
        sheets.append(target)
    return sheets


def write_review(out, video, length, beats, items, sheets, keyframes):
    lines = [f'# 回看记录：{Path(video).name}', '',
             f'- 视频时长：{length:.2f} 秒', f'- 拍：{", ".join(f"{a:g}-{b:g}" for a, b in beats)}',
             f'- 联系表：{", ".join(s.name for s in sheets)}',
             f'- 原分辨率关键帧：keyframes/（{len(keyframes)} 张，每拍起、中、末）', '',
             '## 先做人体检查（不过就判不可用）', '',
             '打开 keyframes/ 的原分辨率帧，逐个人物从头到脚看：头、躯干、双臂双手、胯、双腿双脚都在；',
             '脚踩在地面上，或被前景物体合理遮挡（遮挡物后面的空隙里应能看到该看到的身体部位）；',
             '没有和桌台、椅子、墙、其他人融合或穿插；手指数量与关节正常。不要只看缩略图。', '',
             '## 验收表（每格写“过”或具体问题）', '',
             '| 拍 | ' + ' | '.join(CHECKS) + ' | 结论 |',
             '| --- |' + ' --- |' * (len(CHECKS) + 1)]
    for i, (a, b) in enumerate(beats, 1):
        lines.append(f'| 拍{i} {a:g}–{b:g}秒 |' + ' |' * (len(CHECKS) + 1))
    lines += ['', '## 抽帧', ''] + [f'- {when:.2f}s {label}：frames/{Path(path).name}' for when, label, path in items]
    (out / 'review.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('video', type=Path)
    parser.add_argument('--out', type=Path, help='output folder (default: <video>-review)')
    parser.add_argument('--every', type=float, default=1.0, help='seconds between regular frames')
    beats = parser.add_mutually_exclusive_group()
    beats.add_argument('--beats', help='beat windows in seconds, like 0-3,3-6,6-9')
    beats.add_argument('--delivery', type=Path, help='delivery markdown; beats come from its prompt timeline')
    parser.add_argument('--shot', help='shot heading id in the delivery, like S01 or S01-S04')
    parser.add_argument('--width', type=int, default=480)
    parser.add_argument('--columns', type=int, default=4)
    parser.add_argument('--per-sheet', type=int, default=16)
    args = parser.parse_args()
    try:
        if args.every <= 0:
            raise ValueError('--every must be positive')
        length = duration_of(args.video)
        if args.beats:
            beat_list = parse_beats(args.beats)
        elif args.delivery:
            beat_list = beats_from_delivery(args.delivery, args.shot)
        else:
            beat_list = [(0.0, length)]
        out = args.out or args.video.with_name(args.video.stem + '-review')
        frames = out / 'frames'
        frames.mkdir(parents=True, exist_ok=True)
        keydir = out / 'keyframes'
        keydir.mkdir(exist_ok=True)
        items, keyframes = [], []
        for when, label in sample_times(length, args.every, beat_list):
            target = frames / f't{when:07.2f}.jpg'
            extract(args.video, when, target, args.width)
            items.append((when, label, target))
            if label:
                key = keydir / f't{when:07.2f}.jpg'
                extract(args.video, when, key)
                keyframes.append(key)
        sheets = build_sheets(items, out, args.columns, args.per_sheet)
        write_review(out, args.video, length, beat_list, items, sheets, keyframes)
        print(json.dumps({'ok': True, 'duration': round(length, 2), 'frames': len(items), 'keyframes': len(keyframes),
                          'sheets': [str(s) for s in sheets], 'review': str(out / 'review.md')}, ensure_ascii=True))
        return 0
    except (OSError, ValueError, KeyError, ImportError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
