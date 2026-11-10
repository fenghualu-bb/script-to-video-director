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
# Shot ids start with a capital letter: S01, S04-01B, or B01 for a separately generated bridge insert.
HEADING = re.compile(r'^#{2,4}\s*([A-Z][\w-]*)\s*[｜|]\s*([\d.]+)' + DASH + r'([\d.]+)\s*秒[^\n]*$', re.M)
NEXT_HEADING = re.compile(r'^#{1,4}\s', re.M)
CODE_BLOCK = re.compile(r'```[^\n]*\n(.*?)```', re.S)
LEAD = re.compile(r'\s*([\d.]+)\s*秒')
# A beat marker: inline "0—3秒：…" or a gold-structure header "▶ 0-3秒 · 标题" / "【0—1秒｜标题】";
# the beat's text runs until the next marker.
BEAT = re.compile(r'^[ \t]*(?:▶\s*|【\s*)?([\d.]+)' + DASH + r'([\d.]+)\s*秒[ \t]*(?:[：:·｜|】]|$)', re.M)
REF_LABEL = re.compile(r'@\s*(?:Image|Video|Audio|图片|视频|音频)\s*\d+|@[A-Za-z][A-Za-z0-9_\-]*|@[㐀-鿿][㐀-鿿A-Za-z0-9_]*|\{\{\s*Mixed\s*\d+\s*\}\}', re.I)
TIME_JUMP = re.compile(r'闪回|回忆中|多年后|数年后|几年后|一年后|几天后|次日|第二天|时间跳跃|时间省略|切回现在|与此同时')
REF_BUDGET = 4
MEDIA_AV = re.compile(r'@(?:video|audio|视频|音频)\d+$')
MEDIA_KIND = {'video': re.compile(r'@(?:video|视频)\d+$'), 'audio': re.compile(r'@(?:audio|音频)\d+$')}
# Platform caps per generation on 即梦网页端 Seedance 2.5 全能参考: 30 images, 10 videos, 10 audio clips, counted
# per type. Sources: W054 即梦 2.5 manual and W056 Seed blog; the user confirmed the current UI on 2026-11-09.
# The earlier "12 in total" (H004, 2.12.0-2.14.0) came from the 即梦 Seedance 2.0 manual and is superseded.
# Named labels (@小美) and {{Mixed N}} count as images.
PLATFORM_REF_CAPS = {'image': 30, 'video': 10, 'audio': 10}
# Product ads lock a product from several views and states (F012 used 10-21). The user raised the ad image budget
# to 30 on 2026-11-09, equal to the platform image cap (it was 12 from 2.12.0, when 12 was thought to be the cap).
# It stays a separate check from the platform cap, so an ad over 30 images gets both warnings.
REF_BUDGET_AD = 30
# Only the type field of 制作简报 decides ad mode, and only its first listed type:
# "类型：电商带货" is an ad, "类型：叙事短片，含产品露出" is not.
TYPE_FIELD = re.compile(r'^[ \t]*类型[：:][ \t]*([^\s　|｜]+)', re.M)
AD_TERMS = re.compile(r'广告|电商|带货|产品展示|产品片|主图视频|TVC', re.I)
# A prompt that mixes body-relative sides ("她的左手边") with screen sides ("画面右侧") gets mirrored
# at random (feedback 2026-11-03 身体左右与画面左右混用).
SIDE_WORDS = r'(?:的)?(?:身体)?[左右](?:手边|手侧|侧|边)'
# A body side needs a person before it: a pronoun ('其他' excluded), 人物/主角/女主/男主, or a name from the brief.
PERSON_BASE = r'(?<!其)[她他]|人物|主角|女主|男主'
SCREEN_SIDE = re.compile(r'画面的?[左右]|画框[左右]|镜头[左右]侧|画[左右](?:侧|边|方)')
# Character names from a brief line such as "人物：阿岚、小陈" (single-character names allowed).
NAME_FIELD = re.compile(r'^[ \t]*(?:人物|角色|出场人物)[：:][ \t]*([^\n]+)$', re.M)
QUOTED = re.compile(r'[“"「][^”"」\n]*[”"」]')
NEG_WRITE = re.compile(r'(?:不要写|不写|禁写|别写|禁止写|避免写)[^。；;！!？?\n]*')


def side_mix(text, body):
    """(body-side phrase, screen-side phrase) when one prompt uses both frames of reference.

    Ignored: quoted text in negated clauses, phrases after 不要写/不写/禁写, and relations between two
    people such as "阿岚在小陈右侧" (that is staging, not a body-relative direction)."""
    names = []
    for m in NAME_FIELD.finditer(text):
        value = re.sub(r'[（(][^）)]*[）)]', '', m.group(1))
        names += [n for n in re.split(r'[、，,；;/／\s]+', value) if 1 <= len(n) <= 6]
    # A single-character name counts only right before 的 ("岚的左侧"), so "树林左侧" with a name 林 stays quiet.
    alts = [re.escape(n) + ('(?=的)' if len(n) == 1 else '') for n in sorted(set(names), key=len, reverse=True)]
    person = '(?:' + PERSON_BASE + ''.join('|' + a for a in alts) + ')'
    clean = '。'.join(QUOTED.sub('', c) if NEGATION.search(c) else c for c in CLAUSE_SPLIT.split(body))
    clean = NEG_WRITE.sub('', clean)
    # Staging between two people ("阿岚在小陈右侧") is removed; "阿岚站在她的左手边" is a body-relative side
    # and stays, so only forms without 的 and without 手边/手侧 are stripped.
    clean = re.sub(person + r'(?:站|坐|蹲|躺)?在' + person + r'[左右](?:侧|边)', '', clean)
    # An explicit conversion ("她的左手边，也就是画面右侧") states one frame in terms of the other, as the
    # official Seedance 2.5 writing guide does; it is not a mixed frame of reference (2.14.0).
    clean = re.sub(person + SIDE_WORDS + r'[^。；;\n]{0,8}?(?:也就是|也即|即)[^。；;\n]{0,6}?(?:' + SCREEN_SIDE.pattern + ')', '', clean)
    # Also catch "窗在左手边" / "门在右手边" (no 她的/的 prefix). 画面左手边 is screen, not body.
    hit = re.search(person + SIDE_WORDS + r'|身体[左右]侧|(?<!画面)在[左右]手边|(?<!画面)在[左右]手侧', clean)
    screen = SCREEN_SIDE.search(clean)
    return (hit.group(), screen.group()) if hit and screen else None


def is_ad(text):
    m = TYPE_FIELD.search(text)
    if not m:
        return False
    first = re.split(r'[，,、/／+＋;；（(]', m.group(1))[0]
    return bool(AD_TERMS.search(first))
DEFAULTS = Path(__file__).resolve().parents[1] / 'defaults.md'
LIMIT_ROW = re.compile(r'^\|\s*提示词字数上限\s*\|\s*(\d+)', re.M)
SOFT_BUDGET_ROW = re.compile(r'^\|\s*提示词软字数建议\s*\|\s*代码块全文约\s*(\d+)', re.M)
SOFT_EXEMPT = re.compile(r'(?:软字数豁免|exemplar[^\S\r\n]*豁免|金标准[^\S\r\n]*exemplar)[^\S\r\n]*[：:][^\S\r\n]*\S+', re.I)
CJK = re.compile(r'[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]')
NEGATION = re.compile(r'不|无|禁止|避免|没有|勿')
CLAUSE_SPLIT = re.compile(r'[。；;！!？?\n]')
BRACE_SPEECH = re.compile(r'[{｛]([^{}｛｝\n]*[。！？][^{}｛｝\n]*)[}｝]')


def beat_spans(body):
    """(start, end, text) for each beat marker in reading order."""
    marks = list(BEAT.finditer(body))
    return [(float(m.group(1)), float(m.group(2)), body[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(body)])
            for i, m in enumerate(marks)]
TABLE_ROW = re.compile(r'^\|\s*(S[\w-]*)\s*\|\s*([\d.]+)' + DASH + r'([\d.]+)\s*秒', re.M)
# Quoted speech after a speaking verb; quoted sound effects such as “咔” are not dialogue.
SPEECH = re.compile(r'(?:说|问|答|喊|叫|念|道|低语|回答)[^“”\n]{0,12}?[：:]\s*“([^”]+)”'
                    r'|(?:says?|asks?|shouts?|whispers?)[^"\n]{0,20}?[:,]\s*"([^"]+)"', re.I)
# Script-style speech: 阿岚：“…”, 画外音：“…”, @Image 1：“…”, Leo: "...".
COLON_SPEECH = re.compile(r'(?:^|(?<=[\s，。；！？、,.;!?）)”"]))'
                          r'(@[^\s：:“”"]+(?:\s*\d+)?|[^\s：:“”"，。；！？、,.;!?（(]{1,12})\s*[：:]\s*[“"]([^”"]+)[”"]', re.M)
# Speaker slots that hold on-screen text or sound, not a voice.
NON_SPEECH = re.compile(r'字幕|文字|文案|标题|口号|标语|落版|字卡|贴字|屏幕|显示|价格|弹幕|音效|声音|环境声|底声|拟声|招牌|标签|包装|海报|横幅|通知|提示'
                        r'|caption|text|title|super|sfx|sound|ambient|noise|logo|cta', re.I)


def speech_lines(text):
    """Quoted lines that will be spoken, once each, in reading order."""
    found = {}
    for q in SPEECH.finditer(text):
        group = 1 if q.group(1) is not None else 2
        found[q.start(group)] = {'text': q.group(group)}
    for q in COLON_SPEECH.finditer(text):
        speaker = q.group(1)
        if q.start(2) not in found and (speaker.startswith('@') or not NON_SPEECH.search(speaker)):
            found[q.start(2)] = {'text': q.group(2), 'speaker': speaker}
    # A full line set off in braces, as in “完整台词……：{……。}”.
    for q in BRACE_SPEECH.finditer(text):
        if q.start(1) not in found:
            found[q.start(1)] = {'text': q.group(1)}
    return [found[k] for k in sorted(found)]


# Design checks learned from generated videos the user rejected (tests/fixtures/negative_*.md).
# Rates used to guess how fast the model will actually speak: two Seedance 2.5 samples ran
# about 5.0 and 6.0 Chinese characters per second, faster than the 4.5 used for overrun checks.
OBSERVED_RATES = {'cjk_chars_per_second': 5.0, 'words_per_second': 2.8, 'pause_seconds': 0.25}
SCENE_REF = re.compile(r'参考[^。\n]{0,30}?(?:整体视角|空场|空景|场景图|观察室|房间|全景|场景)')
FRAMING_GUARD = re.compile(r'(?:不复制|不继承|不沿用|不照搬|不要沿用|不要复制)[^。\n]{0,12}?(?:机位|取景|景别|视角|构图)')
FURNITURE = re.compile(r'控制台|台沿|台面|操作台|工作台|桌|吧台|柜台')
STAND_CONTACT = re.compile(r'站|撑|搭在|俯身|靠近|倚')
BODY_RELATION = re.compile(r'台体外|桌外|台外|腰臀|双脚(?:着地|踩)|脚踩|离台沿|离桌|不进入台|不跨台|在桌后|在台后|隔着|坐在|坐着|坐于|不站起')
# A hands-or-props close-up (F009 bridge inserts) shows no body that could merge with the furniture.
HANDS_ONLY = re.compile(r'只拍[^。\n]{0,16}?(?:手|桌面|物件|道具)|微距')
# A line carried across a cut as off-screen voice, with no anchor saying where in the sentence the cut falls.
CROSS_CUT_LINE = re.compile(r'画外[^。\n]{0,12}?(?:继续|续说)|无缝继续|连续覆盖两镜')
CUT_ANCHOR = re.compile(r'(?:说完|说到|念完)[^。\n]{0,40}?切|之后[^。\n]{0,6}切|换气[^。\n]{0,8}切')
IN_DISPLAY = re.compile(r'映射到|显示在|显示于|显示内|屏幕上显示|屏幕中显示|投影在|播放在|全息[^。\n]{0,8}中央[^。\n]{0,6}显示')
REF_TOKEN = re.compile(r'\[image\]|@|图\s*\d', re.I)
# 2026-10-27 "S11 test": "伸右手去抓……手指刚碰到袍角……袍子仍在原地" was rendered as the soldier taking the robe.
# A completion verb (or "去抓") not negated in its own clause, in a beat whose outcome is "not achieved".
COMPLETION = re.compile(r'碰到|触到|抓住|抓起|拿起|拿走|握住|扯动|扯起|拉开|夺下|抢到|去(?:抓|拿|取|夺|抢)')
UNREALIZED = re.compile(r'仍在原地|留在原地|没有(?:碰到|拿到|抓到|拿走|夺)|没能|未能|被逼退|缩回|落空|始终没有')
CLAUSE = re.compile(r'[，,。；;！!？?\n]')
NEG_IN_CLAUSE = re.compile(r'不|没|未|无|别|勿')
# Same test: a refusal (not eating) that was only narrated; the model let the horse eat.
REFUSAL = re.compile(r'拒食|拒绝进食|不肯吃|不吃|一口没动|不进食')
NEG_SECTION = re.compile(r'【负面约束[^】]*】(.*)', re.S)
# references/prompt-framework.md: which parts of the framework a prompt covers, by vocabulary rather than headings,
# so the gold prompts (which use their own section names) are measured on the same footing.
FRAMEWORK_LAYERS = {
    '摄影参数': re.compile(r'\d+\s*mm|焦段|FOV|定焦|快门|光圈|ISO|白平衡|景深|镜头'),
    '镜头运动': re.compile(r'推进|推近|拉近|拉远|后拉|跟拍|跟随|环绕|横移|摇|俯仰|上仰|手持|稳定器|机位|运镜|摄影机|镜头运动|固定镜头|镜头保持|镜头固定'),
    '色彩': re.compile(r'色调|色彩|饱和|配色|冷色|暖色|灰蓝|青|调色'),
    '光影': re.compile(r'主光|光源|光线|逆光|侧光|顶光|漫射|柔光|硬光|阴影'),
    '声音': re.compile(r'音效|声音|环境声|现场声|对白|台词|BGM|配乐|口型'),
    '负面约束': re.compile(r'禁止|不要|避免|负面|严禁|不得'),
    '人物与空间': re.compile(r'左侧|右侧|画左|画右|前景|背景|位于|站在|距离|米'),
}
# Present in all 15 gold prompts (measured 2026-11-03); the rest are "usually" parts, reported but not warned.
FRAMEWORK_CORE = ('镜头运动', '人物与空间')
BEAT_ACTION, BEAT_CAMERA = re.compile(r'人物动作[：:]'), re.compile(r'镜头运动[：:]|镜头[：:]')


# Empty adjectives that name a feeling instead of the light, lens or grain that would produce it (framework 3.5).
# The 15 gold prompts use at most 4 per prompt and 0.5 per thousand characters (measured 2026-11-03).
VAGUE = re.compile(r'电影感|电影级|大片感|高级感|质感拉满|震撼|唯美|绝美|极致|顶级|史诗级|超高清|8K|大师级|专业级|氛围感|美轮美奂|惊艳')


def framework_check(identity, body):
    """Missing framework parts for one prompt, plus warnings for the parts every gold prompt has."""
    missing = [name for name, pattern in FRAMEWORK_LAYERS.items() if not pattern.search(body)]
    warnings = [{'shot': identity, 'code': 'framework_core_missing', 'parts': [m for m in missing if m in FRAMEWORK_CORE]}] \
        if any(m in FRAMEWORK_CORE for m in missing) else []
    vague = VAGUE.findall(body)
    if len(vague) >= 5 and 1000 * len(vague) / max(len(body), 1) > 1.5:
        warnings.append({'shot': identity, 'code': 'vague_terms', 'count': len(vague), 'terms': sorted(set(vague))})
    if BEAT_ACTION.search(body):
        for a, b, part in beat_spans(body):
            lacking = [name for name, pattern in (('人物动作', BEAT_ACTION), ('镜头运动', BEAT_CAMERA)) if not pattern.search(part)]
            if lacking:
                warnings.append({'shot': identity, 'code': 'beat_fields_missing', 'beat': [a, b], 'fields': lacking})
    return missing, warnings
REFUSAL_GUARD = re.compile(r'不进食|不吃|嘴不碰|不碰[^。\n]{0,4}草|不嗅|不低头吃|嘴始终不碰')
TARGET_ROW = re.compile(r'^\|\s*提示词目标密度\s*\|\s*每秒约\s*(\d+)', re.M)


def design_warnings(identity, body, duration, dialogue):
    """Warnings for prompt designs that failed in real generations."""
    out = []
    # Silence alone is not a defect (most gold prompts fill long silences with visible performance);
    # the video 13 failure was a line carried across a cut with no anchor for where the cut falls,
    # so the model finished early and the rest of the shot froze.
    # Splitting the line into the beats it is spoken in (F008 CUT cards) anchors the cut as well.
    split_across_beats = len({line.get('start') for line in dialogue}) > 1
    if dialogue and CROSS_CUT_LINE.search(body) and not CUT_ANCHOR.search(body) and not split_across_beats:
        spoken = sum(speech_seconds(line['text'], OBSERVED_RATES) for line in dialogue)
        out.append({'shot': identity, 'code': 'cross_cut_line_unanchored', 'spoken': round(spoken, 1),
                    'duration': duration})
    for sentence in re.split(r'[。\n]', body):
        if SCENE_REF.search(sentence) and REF_TOKEN.search(sentence) and not FRAMING_GUARD.search(body):
            out.append({'shot': identity, 'code': 'scene_ref_framing_unbounded', 'text': sentence.strip()[:40]})
            break
    if FURNITURE.search(body) and STAND_CONTACT.search(body) and not BODY_RELATION.search(body) and not HANDS_ONLY.search(body):
        out.append({'shot': identity, 'code': 'body_object_relation_missing'})
    for sentence in re.split(r'[。\n]', body):
        if IN_DISPLAY.search(sentence) and REF_TOKEN.search(sentence):
            out.append({'shot': identity, 'code': 'in_display_reference', 'text': sentence.strip()[:40]})
            break
    for _, _, part in (beat_spans(body) or [(0, duration, body)]):
        if not UNREALIZED.search(part):
            continue
        hit = next((m for m in COMPLETION.finditer(part)
                    if not NEG_IN_CLAUSE.search(CLAUSE.split(part[:m.start()])[-1])), None)
        if hit:
            out.append({'shot': identity, 'code': 'attempt_written_as_completion', 'text': hit.group()})
            break
    if REFUSAL.search(body):
        section = NEG_SECTION.search(body)
        if not (section and REFUSAL_GUARD.search(section.group(1))):
            out.append({'shot': identity, 'code': 'refusal_not_constrained'})
    return out


def default_target():
    """Characters per second of shot a detailed prompt should reach, from defaults.md; None when unset."""
    try:
        m = TARGET_ROW.search(DEFAULTS.read_text(encoding='utf-8'))
    except OSError:
        return None
    return int(m.group(1)) if m else None


# The pacing curve (references/story-structure-pacing.md): | 段落 | 时间 | 功能 | 强度 | ... with intensity 1-5.
PACING_SECTION = re.compile(r'^##\s*节奏曲线\s*$(.*?)(?=^##\s)', re.M | re.S)
PACING_ROW = re.compile(r'^\|\s*([^|\n]+?)\s*\|\s*([\d.]+)' + DASH + r'([\d.]+)\s*秒\s*\|[^|\n]*\|\s*([1-5])\s*\|', re.M)


def check_pacing(text, total):
    """Warnings for a pacing curve whose shape will not hold attention: flat, peaking early, or trailing on."""
    section = PACING_SECTION.search(text + '\n## end\n')
    if not section:
        return []
    rows = [(m.group(1), float(m.group(2)), float(m.group(3)), int(m.group(4))) for m in PACING_ROW.finditer(section.group(1))]
    if len(rows) < 3:
        return []
    total = max(total or 0, max(end for _, _, end, _ in rows))
    levels = [level for *_, level in rows]
    out = []
    if max(levels) - min(levels) < 2:
        out.append({'code': 'pacing_flat', 'levels': levels})
    peak = max(levels)
    name, start, end, _ = [row for row in rows if row[3] == peak][-1]
    if (start + end) / 2 < 0.6 * total:
        out.append({'code': 'pacing_peak_early', 'segment': name, 'at': end, 'total': total})
    tail = total - end
    if tail > max(5.0, 0.2 * total):
        out.append({'code': 'pacing_tail_long', 'segment': name, 'tail': round(tail, 1), 'total': total})
    first_name, first_start, first_end, first_level = rows[0]
    if first_level <= 2 and first_end - first_start > max(10.0, 0.1 * total):
        out.append({'code': 'pacing_opening_slow', 'segment': first_name, 'seconds': first_end - first_start})
    return out


ASSET_SECTION = re.compile(r'^##\s*素材表\s*$(.*?)(?=^##\s)', re.M | re.S)
ASSET_ROW = re.compile(r'^\|\s*(@[^|<>]+?)\s*\|(.*)$', re.M)
# An @ that starts a label, not one inside an e-mail address.
LABEL_START = re.compile(r'(?<![A-Za-z0-9._%+\-])@')
NUMBERED_LABEL = re.compile(r'@\s*(?:Image|Video|Audio|图片|视频|音频)\s*\d+|@\d+', re.I)
NAMED_LABEL = re.compile(r'@[A-Za-z][A-Za-z0-9_\-]*|@[㐀-鿿][㐀-鿿A-Za-z0-9_]*')
PRODUCT_ROW = re.compile(r'产品|商品|包装|瓶|罐|盒|标签|logo|product|packag', re.I)
TEXT_BAN = re.compile(r'标签留白|不(?:要)?(?:出现|显示|带|有)(?:任何)?[^。；;\n]{0,12}?(?:文字|标志|标识|商标|logo)', re.I)


def compact(label):
    return re.sub(r'\s+', '', label)


def label_pattern(label):
    """Match a listed label as a whole label: @Image 1 matches @image1 but not @Image 10 or @Image 1a."""
    body = compact(label)
    tail = r'(?![A-Za-z0-9_])' if re.match(r'[A-Za-z0-9_]', body[-1]) else ''
    return re.compile(r'\s*'.join(map(re.escape, body)) + tail, re.I)


def check_assets(text):
    """Labels in prompt blocks must be listed in 素材表, and listed labels must be used.

    Returns issues plus the patterns of listed labels that carry a product.
    """
    section = ASSET_SECTION.search(text + '\n## end\n')
    issues, seen, listed, products = [], set(), [], []
    for label, rest in (ASSET_ROW.findall(section.group(1)) if section else []):
        label = label.strip()
        if compact(label).lower() in seen:
            issues.append({'shot': 'ASSETS', 'code': 'asset_duplicate', 'label': label})
            continue
        seen.add(compact(label).lower())
        listed.append((label, label_pattern(label)))
        if PRODUCT_ROW.search(rest):
            products.append(listed[-1][1])
    # Longest first, so @Image 10 is tried before @Image 1 and @小美妈妈 before @小美.
    listed.sort(key=lambda item: -len(compact(item[0])))
    prompts = '\n'.join(CODE_BLOCK.findall(text))
    used, unlisted = set(), set()
    for at in LABEL_START.finditer(prompts):
        label = next((name for name, pattern in listed if pattern.match(prompts, at.start())), None)
        if label:
            used.add(label)
            continue
        token = NUMBERED_LABEL.match(prompts, at.start()) or NAMED_LABEL.match(prompts, at.start())
        if token:
            unlisted.add(re.sub(r'\s+', ' ', token.group()))
    for label, _ in sorted(listed):
        if label not in used:
            issues.append({'shot': 'ASSETS', 'code': 'asset_unused', 'label': label})
    for label in sorted(unlisted):
        issues.append({'shot': 'ASSETS', 'code': 'asset_unlisted', 'label': label})
    return issues, products


def default_limit():
    """Prompt character cap from defaults.md, or None when unset."""
    try:
        m = LIMIT_ROW.search(DEFAULTS.read_text(encoding='utf-8'))
    except OSError:
        return None
    return int(m.group(1)) if m else None


def default_soft_budget():
    """Soft Chinese-character budget from defaults.md (official suggestion), or None."""
    try:
        m = SOFT_BUDGET_ROW.search(DEFAULTS.read_text(encoding='utf-8'))
    except OSError:
        return None
    return int(m.group(1)) if m else None


def cjk_chars(text):
    """Count CJK ideographs (approx. 汉字) for the official soft budget."""
    return len(CJK.findall(text))


def parse_delivery(text, limit=None, target=None, soft_budget=None):
    """Turn a delivery document into a timing plan plus structural issues and warnings.

    limit caps the characters of each prompt block (everything inside the fence, newlines included).
    soft_budget warns when CJK ideograph count in the block exceeds the official soft suggestion.
    """
    shots, issues, warnings, seen = [], [], [], set()
    asset_issues, products = check_assets(text)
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
            shot['chars'] = len(body.rstrip('\n'))
            if limit and shot['chars'] > limit:
                issues.append({'shot': identity, 'code': 'prompt_over_limit', 'chars': shot['chars'], 'limit': limit})
            if soft_budget:
                han = cjk_chars(body)
                # Soft budget = CJK count of the whole fence body (submitted to the model).
                # 2.15.3: exemption is per shot. Only keyword + colon + non-empty
                # reason in this shot's section (heading through next heading) counts;
                # a bare「金标准 exemplar」or one hit elsewhere in the document does not.
                section = text[m.start():following.start() if following else len(text)]
                exempt = bool(SOFT_EXEMPT.search(section))
                if han > soft_budget and not exempt:
                    warnings.append({'shot': identity, 'code': 'prompt_over_soft_budget',
                                     'han': han, 'soft_budget': soft_budget})
                # Soft budget replaces density floor, but still nudge when far below soft budget
                # (default <40% of soft budget; 2.15.2). Not the same as prompt_below_target.
                elif not exempt and han < max(1, int(soft_budget * 0.4)):
                    warnings.append({'shot': identity, 'code': 'prompt_far_below_soft_budget',
                                     'han': han, 'soft_budget': soft_budget,
                                     'floor': max(1, int(soft_budget * 0.4))})
            if target and not soft_budget:
                want = min(round(target * (end - start)), limit or 10 ** 9)
                if shot['chars'] < want:
                    warnings.append({'shot': identity, 'code': 'prompt_below_target', 'chars': shot['chars'], 'target': want})
            lead = LEAD.match(body)
            if lead and abs(float(lead.group(1)) - (end - start)) > EPS:
                issues.append({'shot': identity, 'code': 'lead_duration',
                               'heading': round(end - start, 2), 'body': float(lead.group(1))})
            spans = beat_spans(body)
            if spans:
                shot['events'] = [{'start': a, 'end': b} for a, b, _ in spans]
            dialogue = []
            for a, b, part in spans:
                for line in speech_lines(part):
                    dialogue.append({**line, 'start': a, 'end': b})
            first = BEAT.search(body)
            dialogue += speech_lines(body[:first.start()] if first else body)
            refs = {re.sub(r'\s+', '', r).lower() for r in REF_LABEL.findall(body)}
            budget = REF_BUDGET_AD if is_ad(text) else REF_BUDGET
            # The quality budget counts images (and unlabelled/Mixed refs); videos and audio count only toward the cap.
            images = {r for r in refs if not MEDIA_AV.match(r)}
            kinds = {'image': len(images)}
            kinds.update({k: sum(1 for r in refs if p.match(r)) for k, p in MEDIA_KIND.items()})
            for kind, count in kinds.items():
                if count > PLATFORM_REF_CAPS[kind]:
                    warnings.append({'shot': identity, 'code': 'refs_over_platform_cap', 'kind': kind,
                                     'count': count, 'cap': PLATFORM_REF_CAPS[kind]})
            if len(images) > budget:
                warnings.append({'shot': identity, 'code': 'refs_over_budget', 'count': len(images), 'budget': budget})
            sides = side_mix(text, body)
            if sides:
                warnings.append({'shot': identity, 'code': 'side_reference_mixed', 'body': sides[0], 'screen': sides[1]})
            # "不加闪回" is a constraint, not a jump: skip matches negated earlier in the same clause.
            jump = next((j for j in TIME_JUMP.finditer(body)
                         if not NEGATION.search(CLAUSE_SPLIT.split(body[:j.start()])[-1])), None)
            if jump:
                warnings.append({'shot': identity, 'code': 'time_jump_in_generation', 'text': jump.group()})
            warnings += design_warnings(identity, body, end - start, dialogue)
            shot['framework_missing'], framework_warnings = framework_check(identity, body)
            warnings += framework_warnings
            if dialogue:
                shot['dialogue'] = dialogue
            texts = [line['text'] for line in dialogue]
            for repeated in sorted({t for t in texts if texts.count(t) > 1}):
                warnings.append({'shot': identity, 'code': 'dialogue_repeated', 'text': repeated})
            if TEXT_BAN.search(body) and any(p.search(body) for p in products):
                warnings.append({'shot': identity, 'code': 'text_ban_vs_product_label'})
        shots.append(shot)
    if not shots:
        raise ValueError('No shot headings like "### S01｜0–4秒｜…" found')
    issues += asset_issues
    windows = {s['id']: (s['start'], s['end']) for s in shots}
    for row in TABLE_ROW.finditer(text):
        identity, a, b = row.group(1), float(row.group(2)), float(row.group(3))
        if identity in windows and (abs(windows[identity][0] - a) > EPS or abs(windows[identity][1] - b) > EPS):
            issues.append({'shot': identity, 'code': 'table_mismatch', 'table': [a, b],
                           'heading': list(windows[identity])})
    return {'shots': shots}, issues, warnings


CLARIFY_STATUS = re.compile(r'^[ \t]*门槛状态[：:][ \t]*(.*)$', re.M)
CLARIFY_UNRESOLVED = re.compile(r'未问清[：:][ \t]*([^\s（(]\S*)')


def check_clarify(text):
    """Delivery must state the clarify-gate result (references/clarify-gate.md)."""
    m = CLARIFY_STATUS.search(text)
    if not m:
        return [{'code': 'clarify_status_missing'}]
    value = m.group(1)
    if '未达标' in value and not CLARIFY_UNRESOLVED.search(value):
        return [{'code': 'clarify_unresolved_missing', 'status': value.strip()}]
    return []


def check_delivery_gates(text):
    """Warn when 2.15 delivery gates are missing or acceptance is still inside a fence (hypothesis)."""
    out = []
    if not re.search(r'^##\s*制作简报', text, re.M):
        return out
    # Single-shot: only one ### Sxx heading → 设定台账 may be omitted (merged into 人物与空间).
    shot_heads = list(HEADING.finditer(text))
    single_shot = len(shot_heads) <= 1
    for name, pat in (
        ('设定台账', r'^##\s*设定台账'),
        ('可行性评估', r'^##\s*可行性评估'),
        ('验收清单', r'^##\s*验收清单'),
        ('交付一致性', r'^##\s*交付一致性'),
    ):
        if name == '设定台账' and single_shot:
            continue
        if not re.search(pat, text, re.M):
            out.append({'code': 'delivery_section_missing', 'section': name})
    # Acceptance still inside a prompt fence — report every fence that matches (2.15.2).
    # Broaden: 验收：镜头N… / 第一帧已… / 验收项 / 【负面约束与验收】
    accept_pat = re.compile(
        r'【负面约束与验收】|【验收[^】]*】|'
        r'验收[：:].{0,80}?(?:出镜|互动|结尾|秒|镜头\s*\d|第一帧|亮屏|入画|可数)|'
        r'可数的?验收|验收项[：:]'
    )
    for m in CODE_BLOCK.finditer(text):
        body = m.group(1)
        if accept_pat.search(body):
            before = text[:m.start()]
            heads = list(HEADING.finditer(before))
            identity = heads[-1].group(1) if heads else 'PROMPT'
            out.append({'shot': identity, 'code': 'acceptance_inside_prompt'})
    return out


def check_delivery(text, total=None, limit=None, target=None, soft_budget=None):
    plan, issues, warnings = parse_delivery(text, limit, target, soft_budget)
    if total is not None:
        plan['total_duration'] = total
    result = check(plan)
    result['issues'] = issues + result['issues']
    result['warnings'] = warnings + result['warnings']
    result['ok'] = not result['issues']
    result['total'] = plan['shots'][-1]['end']
    result['warnings'] += check_pacing(text, result['total'])
    result['warnings'] += check_clarify(text)
    result['warnings'] += check_delivery_gates(text)
    result['prompt_chars'] = {s['id']: s['chars'] for s in plan['shots'] if 'chars' in s}
    result['framework_missing'] = {s['id']: s['framework_missing'] for s in plan['shots'] if 'framework_missing' in s}
    result['limit'] = limit
    result['target_per_second'] = target
    result['soft_budget'] = soft_budget
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('plan', type=Path, nargs='?', help='timing plan JSON')
    source.add_argument('--delivery', type=Path, help='delivery markdown written with the delivery template')
    parser.add_argument('--total', type=float, help='expected total seconds (delivery mode)')
    parser.add_argument('--limit', type=int, help='max characters per prompt block; default from defaults.md, 0 turns it off')
    parser.add_argument('--target', type=int, help='characters per second a detailed prompt should reach; default from defaults.md, 0 turns it off')
    parser.add_argument('--soft-budget', type=int, help='soft CJK-char budget per prompt; default from defaults.md, 0 turns it off')
    args = parser.parse_args()
    try:
        if args.delivery:
            limit = default_limit() if args.limit is None else (args.limit or None)
            target = default_target() if args.target is None else (args.target or None)
            soft = default_soft_budget() if args.soft_budget is None else (args.soft_budget or None)
            result = check_delivery(args.delivery.read_text(encoding='utf-8-sig'), args.total, limit, target, soft)
        else:
            result = check(json.loads(args.plan.read_text(encoding='utf-8-sig')))
        print(json.dumps(result, ensure_ascii=True))
        return 0 if result['ok'] else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
