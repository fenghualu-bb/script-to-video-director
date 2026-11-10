import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class HelperTests(unittest.TestCase):
    def invoke(self, script, *args):
        return subprocess.run([sys.executable, str(ROOT / 'scripts' / script), *map(str, args)], capture_output=True, text=True, encoding='utf-8')

    def test_archived_source_is_exact_and_identical_batch_is_not_counted_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / '素材.txt'
            source.write_bytes('来源文字：先看反应。'.encode('utf-8') + b'x' * (1024 * 1024 + 3))
            library = folder / 'library'
            args = ('add', '--library', library, '--id', 'S001', '--title', '示例', '--kind', 'text', '--date', '2026-10-26', '--file', source)
            result = self.invoke('learning_store.py', *args)
            self.assertEqual(result.returncode, 0, result.stderr)
            registered = json.loads(result.stdout)
            self.assertEqual(registered['status'], 'registered')
            result = self.invoke('learning_store.py', *args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['status'], 'duplicate')
            registry = json.loads((library / 'sources.json').read_text(encoding='utf-8'))
            self.assertEqual(len(registry['sources']), 1)
            record = registry['sources'][0]
            self.assertEqual(record['reading_status'], 'registered-unread')
            archived = library / record['files'][0]['path']
            self.assertEqual(archived.read_bytes(), source.read_bytes())
            self.assertEqual(record['files'][0]['sha256'], hashlib.sha256(source.read_bytes()).hexdigest())
            archived.write_bytes(b'changed')
            verify = self.invoke('learning_store.py', 'verify', '--library', library)
            self.assertEqual(verify.returncode, 1)
            self.assertFalse(json.loads(verify.stdout)['ok'])

    def test_existing_id_does_not_overwrite_new_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / 'source.txt'
            source.write_bytes(b'original')
            args = ('add', '--library', folder / 'library', '--id', 'S001', '--title', 'x', '--kind', 'text', '--date', '2026-10-26', '--file', source)
            self.assertEqual(self.invoke('learning_store.py', *args).returncode, 0)
            registry = (folder / 'library' / 'sources.json').read_bytes()
            source.write_bytes(b'new')
            result = self.invoke('learning_store.py', *args)
            self.assertEqual(result.returncode, 2)
            self.assertEqual((folder / 'library' / 'sources.json').read_bytes(), registry)

    def test_sequential_source_timing_catches_both_overloads(self):
        shots = [
            {'id': 'S03', 'start': 6, 'end': 9, 'phases': [1, .8, .7, .8, .7]},
            {'id': 'S04', 'start': 9, 'end': 14, 'phases': [2, 1.5, 1.5, 1]},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'timing.json'
            path.write_text(json.dumps({'shots': shots}), encoding='utf-8')
            result = self.invoke('check_timing.py', path)
            self.assertEqual(result.returncode, 1, result.stderr)
            issues = json.loads(result.stdout)['issues']
            self.assertEqual({x['shot'] for x in issues if x['code'] == 'phase_total'}, {'S03', 'S04'})

    def test_declared_parallel_events_share_time_without_double_counting(self):
        plan = {'total_duration': 4, 'shots': [{'id': 'S01', 'start': 0, 'end': 4, 'allow_overlap': True, 'events': [
            {'start': 0, 'end': 4, 'label': 'camera'},
            {'start': 1, 'end': 3, 'label': 'dialogue'},
        ]}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'timing.json'
            path.write_text(json.dumps(plan), encoding='utf-8')
            result = self.invoke('check_timing.py', path)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)['ok'])

    def test_unallocated_tail_is_reported(self):
        plan = {'shots': [{'id': 'S01', 'start': 0, 'end': 4, 'events': [{'start': 0, 'end': 3}]}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'timing.json'
            path.write_text(json.dumps(plan), encoding='utf-8')
            result = self.invoke('check_timing.py', path)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn('unallocated', [x['code'] for x in json.loads(result.stdout)['issues']])

    def run_plan(self, plan):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'timing.json'
            path.write_text(json.dumps(plan, ensure_ascii=False), encoding='utf-8')
            result = self.invoke('check_timing.py', path)
            self.assertIn(result.returncode, (0, 1), result.stderr)
            return result.returncode, json.loads(result.stdout)

    def test_dialogue_that_fits_its_window_passes(self):
        plan = {'shots': [{'id': 'S01', 'start': 0, 'end': 12, 'dialogue': [
            {'speaker': '小陈', 'text': '他已经走了。', 'start': 0, 'end': 3},
            {'speaker': '阿岚', 'text': '那就先放着。', 'start': 7, 'end': 9},
        ]}]}
        code, result = self.run_plan(plan)
        self.assertEqual(code, 0, result)
        self.assertAlmostEqual(result['shots'][0]['dialogue_estimate'], 2.22, places=2)

    def test_long_line_in_short_window_is_reported(self):
        line = '你根本不知道这些年我一个人是怎么熬过来的，每天晚上都在等你回来。'
        plan = {'shots': [{'id': 'S02', 'start': 0, 'end': 4, 'dialogue': [
            {'speaker': '母亲', 'text': line, 'start': 0, 'end': 3},
        ]}]}
        code, result = self.run_plan(plan)
        self.assertEqual(code, 1)
        codes = {x['code'] for x in result['issues']}
        self.assertEqual(codes, {'dialogue_overrun', 'dialogue_total'})

    def test_english_words_and_measured_seconds(self):
        plan = {'speech_rates': {'words_per_second': 2}, 'shots': [{'id': 'S03', 'start': 0, 'end': 3, 'dialogue': [
            {'text': 'Wait, what did you just say?', 'start': 0, 'end': 3.2},
            {'text': 'MAMMY', 'seconds': 1.5},
        ]}]}
        code, result = self.run_plan(plan)
        self.assertEqual(code, 1)
        self.assertEqual(result['shots'][0]['dialogue_estimate'], 4.75)
        self.assertEqual({x['code'] for x in result['issues']}, {'dialogue_outside_window', 'dialogue_total'})

    def run_delivery(self, text, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'delivery.md'
            path.write_text(text, encoding='utf-8')
            result = self.invoke('check_timing.py', '--delivery', path, *extra)
            self.assertIn(result.returncode, (0, 1), result.stderr)
            return result.returncode, json.loads(result.stdout)

    def test_template_example_reads_as_delivery(self):
        template = (ROOT / 'references' / 'delivery-template.md').read_text(encoding='utf-8')
        example = template[template.index('## 完整示例'):]
        code, result = self.run_delivery(example, '--total', '12')
        self.assertEqual(code, 0, result)
        self.assertEqual(result['total'], 12)
        self.assertAlmostEqual(result['shots'][0]['dialogue_estimate'], 2.22, places=2)

    def test_delivery_structure_errors_are_reported(self):
        text = '\n'.join([
            '| 镜号 | 时间 |', '| --- | --- |', '| S01 | 0–3秒 |', '| S02 | 3–5秒 |', '',
            '### S01｜0–3秒｜通用底稿', '```text', '4秒，夜。', '0—1秒：他推门。',
            '1—3秒：他说：“走吧。”门“咔”一声合上。', '```',
            '### S02｜3–6秒｜通用底稿', '```text', '3秒，走廊。', '0—2秒：脚步声。', '```',
            '### S03｜6–8秒｜后期制作', 'Logo 淡入，后期制作。',
        ])
        code, result = self.run_delivery(text)
        self.assertEqual(code, 1)
        found = {(x['shot'], x['code']) for x in result['issues']}
        self.assertEqual(found, {('S01', 'lead_duration'), ('S02', 'table_mismatch'), ('S02', 'unallocated')})
        self.assertEqual(result['total'], 8)
        s01 = result['shots'][0]
        self.assertAlmostEqual(s01['dialogue_estimate'], round(2 / 4.5, 2), places=2)

    def test_asset_table_and_prompt_labels_must_match(self):
        text = '\n'.join([
            '## 素材表', '| 标签 | 素材 |', '| --- | --- |', '| @Image 1 | 定妆照 |', '| @Image 2 | 空景 |', '',
            '## 提示词', '### S01｜0–4秒｜Seedance 2.5', '```text',
            '4秒，@Image 1 的女主站在 @Image 3 的门口。', '```',
        ])
        code, result = self.run_delivery(text)
        self.assertEqual(code, 1)
        found = {(x['code'], x['label']) for x in result['issues']}
        self.assertEqual(found, {('asset_unused', '@Image 2'), ('asset_unlisted', '@Image 3')})

    def asset_issues(self, rows, prompt):
        text = '\n'.join(['## 素材表', '| 标签 | 素材 |', '| --- | --- |', *rows, '',
                          '## 提示词', '### S01｜0–4秒｜Seedance 2.5', '```text', '4秒，' + prompt, '```'])
        code, result = self.run_delivery(text)
        return code, {(x['code'], x['label']) for x in result['issues'] if x['shot'] == 'ASSETS'}

    def test_numbered_label_is_not_satisfied_by_a_longer_number(self):
        code, found = self.asset_issues(['| @Image 1 | 定妆照 |', '| @Image 10 | 空景 |'], '@Image 10 的门口。')
        self.assertEqual(code, 1)
        self.assertEqual(found, {('asset_unused', '@Image 1')})
        code, found = self.asset_issues(['| @Image 1 | 定妆照 |'], '@Image 10 的门口。')
        self.assertEqual(found, {('asset_unused', '@Image 1'), ('asset_unlisted', '@Image 10')})

    def test_label_spacing_and_case_still_match(self):
        code, found = self.asset_issues(['| @Image 1 | 定妆照 |', '| @图片2 | 空景 |'], '@image1 的女主在 @图片 2 的门口。')
        self.assertEqual((code, found), (0, set()))

    def test_unlisted_named_subjects_are_reported(self):
        code, found = self.asset_issues(['| @Grace | 主体 |'], '@Grace的右手边是 @Leo，@Gracey 在门口。联系 a@b.com 不算素材。')
        self.assertEqual(found, {('asset_unlisted', '@Leo'), ('asset_unlisted', '@Gracey')})

    def test_cjk_subject_label_matches_without_trailing_space(self):
        code, found = self.asset_issues(['| @小美 | 主体 |', '| @小美妈妈 | 主体 |'], '@小美妈妈看着@小美走向门口。')
        self.assertEqual((code, found), (0, set()))

    def test_duplicate_asset_rows_are_reported(self):
        code, found = self.asset_issues(['| @Image 1 | 定妆照 |', '| @Image1 | 空景 |'], '@Image 1 的女主。')
        self.assertEqual(found, {('asset_duplicate', '@Image1')})

    def delivery_shot(self, *body, assets=()):
        table = ['## 素材表', '| 标签 | 素材 |', '| --- | --- |', *assets, ''] if assets else []
        text = '\n'.join([*table, '### S01｜0–6秒｜通用底稿', '```text', '6秒，夜。', *body, '```'])
        return self.run_delivery(text)

    def test_name_colon_dialogue_is_timed_but_screen_text_is_not(self):
        code, result = self.delivery_shot(
            '0—3秒：小陈放下信封。阿岚：“那就先放着。”屏幕文字：“96小时持久控油”',
            '3—6秒：字幕：“第二天”。画外音：“走吧。”@Image 1：“好。”',
            assets=['| @Image 1 | 定妆照 |'])
        self.assertEqual(code, 0, result)
        expected = round(5 / 4.5, 2) + round(2 / 4.5, 2) + round(1 / 4.5, 2)
        self.assertAlmostEqual(result['shots'][0]['dialogue_estimate'], expected, places=2)

    def test_verb_and_name_colon_do_not_double_count(self):
        code, result = self.delivery_shot('0—6秒：小陈说：“走吧。”')
        self.assertAlmostEqual(result['shots'][0]['dialogue_estimate'], round(2 / 4.5, 2), places=2)

    def test_name_colon_overrun_is_reported(self):
        line = '你根本不知道这些年我一个人是怎么熬过来的。'
        code, result = self.delivery_shot(f'0—1秒：母亲：“{line}”', '1—6秒：她转身。')
        self.assertEqual(code, 1)
        self.assertIn('dialogue_overrun', {x['code'] for x in result['issues']})

    def test_repeated_line_in_one_block_warns(self):
        code, result = self.delivery_shot('0—3秒：阿岚：“那就先放着。”', '3—6秒：她低声说：“那就先放着。”')
        self.assertIn('dialogue_repeated', {x['code'] for x in result['warnings']})

    def test_global_text_ban_conflicting_with_product_reference_warns(self):
        text = '\n'.join([
            '## 素材表', '| 标签 | 素材 | 职责 |', '| --- | --- | --- |', '| @Image 1 | 洗发水瓶 | 产品外形与标签 |', '',
            '### S01｜0–4秒｜Seedance 2.5', '```text', '4秒，@Image 1 的瓶子立在洗手台上。画面中不出现任何文字、字幕或标志，瓶身标签留白。', '```',
            '### S02｜4–8秒｜Seedance 2.5', '```text', '4秒，@Image 1 的瓶子特写。瓶身标签和logo按 @Image 1 保持原样，不新增任何文字或字幕。', '```',
        ])
        code, result = self.run_delivery(text)
        self.assertEqual(code, 0, result)
        self.assertEqual([x['shot'] for x in result['warnings'] if x['code'] == 'text_ban_vs_product_label'], ['S01'])

    def write_feedback(self, folder, name, body):
        path = folder / 'feedback' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding='utf-8')

    def test_pending_feedback_lists_only_unmerged_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp)
            self.write_feedback(library, 'README.md', '# 轻量反馈记录\n已合并至 Mxx（日期）\n')
            self.write_feedback(library, '2026-10-27-手持遮手.md', '\n'.join([
                '# 2026-10-27 手持遮手', '- 模型与输入：Seedance 2.5，文生', '- 适用范围：叙事短片，手部关键动作',
                '- 相关方法：M08', '- 证据状态：仅转述']))
            self.write_feedback(library, '2026-10-26-字幕.md', '\n'.join([
                '# 2026-10-26 字幕', '- 相关方法：M06', '- 证据状态：observed', '', '已合并至 M06（2026-10-27）']))
            result = self.invoke('learning_store.py', 'feedback', '--library', library)
            self.assertEqual(result.returncode, 0, result.stderr)
            entries = json.loads(result.stdout)['pending']
            self.assertEqual([e['file'] for e in entries], ['feedback/2026-10-27-手持遮手.md'])
            self.assertEqual(entries[0]['model'], 'Seedance 2.5，文生')
            self.assertEqual(entries[0]['scope'], '叙事短片，手部关键动作')
            self.assertEqual(entries[0]['methods'], 'M08')
            every = json.loads(self.invoke('learning_store.py', 'feedback', '--all', '--library', library).stdout)
            self.assertEqual(len(every['pending']) + len(every['merged']), 2)

    def test_gold_structure_beats_and_budget_warnings(self):
        text = '\n'.join([
            '### S01｜0–6秒｜Seedance 2.5', '```text', '【人物与基础设定】', '面部特征：严格依据上传图片。',
            '【分镜脚本与时间线】', '▶ 0-3秒 · 开门', '叙事描述：她抬眼。', '对白/音效：画外他说：“Hey.”',
            '▶ 3-6秒 · 终结的宣告', '叙事描述：她开口。', '她低声说：“We are done.”',
            '@Image 1 @Image 2 @Image 3 @Image 4 @Image 5 多年后。', '不加字幕、闪回。', '```'])
        code, result = self.run_delivery(text)
        self.assertEqual(code, 1)
        self.assertEqual(result['shots'][0]['duration'], 6)
        self.assertGreater(result['shots'][0]['dialogue_estimate'], 0)
        codes = {x['code'] for x in result['warnings']}
        self.assertIn('refs_over_budget', codes)
        self.assertIn('time_jump_in_generation', codes)
        jumps = [x['text'] for x in result['warnings'] if x['code'] == 'time_jump_in_generation']
        self.assertEqual(jumps, ['多年后'])
        self.assertNotIn('unallocated', {x['code'] for x in result['issues']})

    def test_prompt_over_character_limit_is_an_issue(self):
        body = '▶ 0-6秒 · 静\n' + '她站在门口。' * 40
        text = '\n'.join(['### S01｜0–6秒｜x', '```text', body, '```'])
        code, result = self.run_delivery(text, '--limit', '200')
        self.assertEqual(code, 1)
        over = [x for x in result['issues'] if x['code'] == 'prompt_over_limit']
        self.assertEqual(over, [{'shot': 'S01', 'code': 'prompt_over_limit', 'chars': len(body), 'limit': 200}])
        code, result = self.run_delivery(text, '--limit', '0')
        self.assertEqual(code, 0, result)
        self.assertEqual(result['prompt_chars'], {'S01': len(body)})

    def test_prompt_over_soft_budget_is_a_warning(self):
        body = '▶ 0-6秒 · 静\n' + '她站在门口看向窗外。' * 40
        text = '\n'.join(['### S01｜0–6秒｜x', '```text', body, '```'])
        code, result = self.run_delivery(text, '--limit', '0', '--soft-budget', '50', '--target', '0')
        self.assertEqual(code, 0, result)
        soft = [x for x in result['warnings'] if x['code'] == 'prompt_over_soft_budget']
        self.assertEqual(len(soft), 1)
        self.assertEqual(soft[0]['soft_budget'], 50)
        self.assertGreater(soft[0]['han'], 50)
        code, result = self.run_delivery(text, '--limit', '0', '--soft-budget', '0', '--target', '0')
        self.assertEqual(code, 0, result)
        self.assertNotIn('prompt_over_soft_budget', {x['code'] for x in result['warnings']})

    def test_soft_budget_suppresses_density_floor(self):
        # 10s × 80 = 800 density floor; ~450 han is under soft 500 but would be "too thin".
        body = '▶ 0-10秒 · 试\n' + '她站在画面左侧窗边看门外。' * 35
        text = '\n'.join(['### S01｜0–10秒｜x', '```text', body, '```'])
        code, result = self.run_delivery(text, '--limit', '0', '--soft-budget', '500', '--target', '80')
        self.assertEqual(code, 0, result)
        codes = {x['code'] for x in result['warnings']}
        self.assertNotIn('prompt_below_target', codes)
        self.assertNotIn('prompt_over_soft_budget', codes)
        # Without soft budget, density floor still warns.
        code, result = self.run_delivery(text, '--limit', '0', '--soft-budget', '0', '--target', '80')
        self.assertIn('prompt_below_target', {x['code'] for x in result['warnings']})

    def test_soft_budget_exempt_marker(self):
        body = '▶ 0-6秒 · 静\n' + '她站在门口看向窗外。' * 40
        text = '\n'.join(['### S01｜0–6秒｜x', '软字数豁免：金标准 exemplar', '```text', body, '```'])
        code, result = self.run_delivery(text, '--limit', '0', '--soft-budget', '50', '--target', '0')
        self.assertEqual(code, 0, result)
        self.assertNotIn('prompt_over_soft_budget', {x['code'] for x in result['warnings']})

    def test_delivery_gates_and_acceptance_inside_prompt(self):
        brief = ['## 制作简报', '类型：叙事短片', '门槛状态：达标', '']
        # Single-shot: 设定台账 may be omitted (2.15.2)
        body = ['### S01｜0–4秒｜x', '```text', '▶ 0-4秒 · a', '她站着。', '【负面约束与验收】验收：出镜不少于 3 秒。', '```']
        code, result = self.run_delivery('\n'.join(brief + body), '--limit', '0', '--soft-budget', '0', '--target', '0')
        self.assertEqual(code, 0, result)
        codes = {x['code'] for x in result['warnings']}
        self.assertIn('acceptance_inside_prompt', codes)
        missing = {x.get('section') for x in result['warnings'] if x['code'] == 'delivery_section_missing'}
        self.assertNotIn('设定台账', missing)
        for sec in ('可行性评估', '验收清单', '交付一致性'):
            self.assertIn(sec, missing)
        # Multi-shot still requires 设定台账
        multi = brief + [
            '### S01｜0–4秒｜x', '```text', '▶ 0-4秒 · a', '她站着。', '```',
            '### S02｜4–8秒｜b', '```text', '▶ 0-4秒 · b', '他坐下。', '```',
        ]
        code, result = self.run_delivery('\n'.join(multi), '--limit', '0', '--soft-budget', '0', '--target', '0')
        missing = {x.get('section') for x in result['warnings'] if x['code'] == 'delivery_section_missing'}
        self.assertIn('设定台账', missing)

    def test_acceptance_inside_prompt_reports_all_and_broad_match(self):
        brief = ['## 制作简报', '类型：叙事短片', '门槛状态：达标',
                 '## 设定台账', 'x', '## 可行性评估', 'x', '## 验收清单', 'x', '## 交付一致性', 'x', '']
        body = [
            '### S01｜0–4秒｜a', '```text', '▶ 0-4秒 · a', '她站着。',
            '验收：镜头1第一帧已亮屏，可数。', '```',
            '### S02｜4–8秒｜b', '```text', '▶ 0-4秒 · b', '他坐下。',
            '验收项：出镜不少于 2 秒。', '```',
        ]
        code, result = self.run_delivery('\n'.join(brief + body), '--limit', '0', '--soft-budget', '0', '--target', '0')
        self.assertEqual(code, 0, result)
        hits = [x for x in result['warnings'] if x['code'] == 'acceptance_inside_prompt']
        self.assertEqual({x['shot'] for x in hits}, {'S01', 'S02'})

    def test_soft_budget_far_below_warns(self):
        body = '▶ 0-6秒 · 静\n她站着。'
        text = '\n'.join(['### S01｜0–6秒｜x', '```text', body, '```'])
        code, result = self.run_delivery(text, '--limit', '0', '--soft-budget', '500', '--target', '80')
        self.assertEqual(code, 0, result)
        codes = {x['code'] for x in result['warnings']}
        self.assertIn('prompt_far_below_soft_budget', codes)
        self.assertNotIn('prompt_below_target', codes)

    def test_soft_exempt_requires_reason(self):
        body = '▶ 0-6秒 · 静\n' + '她站在门口看向窗外。' * 40
        # Keyword alone, or colon with no non-empty reason, must still warn
        # even when the marker sits in the shot section.
        for marker in ('金标准 exemplar', '软字数豁免', '软字数豁免：', '软字数豁免：   ', 'exemplar 豁免'):
            text = '\n'.join(['### S01｜0–6秒｜x', marker, '```text', body, '```'])
            code, result = self.run_delivery(text, '--limit', '0', '--soft-budget', '50', '--target', '0')
            self.assertEqual(code, 0, result)
            self.assertIn('prompt_over_soft_budget', {x['code'] for x in result['warnings']}, marker)

    def test_soft_exempt_is_per_shot(self):
        body = '▶ 0-6秒 · 静\n' + '她站在门口看向窗外。' * 40
        # A has a reason and is exempt; B has none and must still warn.
        text = '\n'.join([
            '### S01｜0–6秒｜a', '软字数豁免：金标准 exemplar', '```text', body, '```',
            '### S02｜6–12秒｜b', '```text', body, '```',
        ])
        code, result = self.run_delivery(text, '--limit', '0', '--soft-budget', '50', '--target', '0')
        self.assertEqual(code, 0, result)
        soft = [x for x in result['warnings'] if x['code'] == 'prompt_over_soft_budget']
        self.assertEqual({x['shot'] for x in soft}, {'S02'})
        # A marker anywhere else in the document (brief, another section) does not
        # exempt every shot.
        text = '\n'.join([
            '软字数豁免：金标准 exemplar',
            '### S01｜0–6秒｜a', '```text', body, '```',
            '### S02｜6–12秒｜b', '金标准 exemplar', '```text', body, '```',
        ])
        code, result = self.run_delivery(text, '--limit', '0', '--soft-budget', '50', '--target', '0')
        soft = [x for x in result['warnings'] if x['code'] == 'prompt_over_soft_budget']
        self.assertEqual({x['shot'] for x in soft}, {'S01', 'S02'})

    def test_soft_budget_row_reads_full_fence_wording(self):
        from scripts import check_timing as ct
        self.assertEqual(ct.default_soft_budget(), 500)
        self.assertIsNotNone(ct.SOFT_BUDGET_ROW.search(
            '| 提示词软字数建议 | 代码块全文约 500 汉字（官方建议，非硬上限） | 2026-11-09 |'))
        self.assertIsNone(ct.SOFT_BUDGET_ROW.search(
            '| 提示词软字数建议 | 核心正文约 500 汉字（官方建议，非硬上限） | 2026-11-09 |'))



    def test_negated_time_jump_is_not_flagged(self):
        text = '\n'.join(['### S01｜0–6秒｜x', '```text', '▶ 0-6秒 · 静', '她站着。不加“多年以后”字幕、闪回或回忆中的画面。', '```'])
        code, result = self.run_delivery(text)
        self.assertEqual(code, 0, result)
        self.assertNotIn('time_jump_in_generation', {x['code'] for x in result['warnings']})

    DESIGN_CODES = {'cross_cut_line_unanchored', 'scene_ref_framing_unbounded', 'body_object_relation_missing', 'in_display_reference',
                    'attempt_written_as_completion', 'refusal_not_constrained'}

    def design_codes(self, text):
        _, result = self.run_delivery(text)
        return {x['code'] for x in result['warnings']} & self.DESIGN_CODES

    def test_rejected_videos_trigger_design_warnings(self):
        fixtures = ROOT / 'tests' / 'fixtures'
        self.assertEqual(self.design_codes((fixtures / 'negative_video13.md').read_text(encoding='utf-8')),
                         {'cross_cut_line_unanchored'})
        self.assertEqual(self.design_codes((fixtures / 'negative_video7.md').read_text(encoding='utf-8')),
                         {'scene_ref_framing_unbounded', 'body_object_relation_missing', 'in_display_reference'})

    def test_fixed_designs_pass_design_checks(self):
        cut = '\n'.join(['### S01-S02｜0–15秒｜x', '```text', '▶ 0-7秒 · 镜头一', '她开口说明。',
                         '她说完“充分的好奇”、换气的那一刻，硬切到镜头二。', '▶ 7-15秒 · 镜头二',
                         '后半句作为她的画外女声无缝继续，在本镜说完。', '{这个原始人仰望星空，符合报警条件。}', '```'])
        self.assertEqual(self.design_codes(cut), set())
        room = '\n'.join(['### S01｜0–8秒｜x', '```text', '▶ 0-8秒 · 报告',
                          '[image]只借观察室的控制台形制与光色，不沿用它的取景和景别。',
                          '他站在控制台左端之外，双脚着地，腰臀和腿都在台体外，右手搭在台沿。', '```'])
        self.assertEqual(self.design_codes(room), set())
        seated = '\n'.join(['### S01｜0–8秒｜x', '```text', '▶ 0-8秒 · 争执', '他手掌撑住桌沿，不站起、不逼近她。', '```'])
        self.assertEqual(self.design_codes(seated), set())

    def test_line_split_across_cut_cards_counts_as_anchored(self):
        text = '\n'.join(['### S01｜0–12秒｜x', '```text', '▶ 0-6秒 · CUT 1 · 说明', '对白：她说：“这个原始人仰望星空，”',
                          '▶ 6-12秒 · CUT 2 · 听完', '对白：她的画外女声继续说：“符合报警条件。”', '```'])
        self.assertNotIn('cross_cut_line_unanchored', self.design_codes(text))
        one_beat = '\n'.join(['### S01｜0–12秒｜x', '```text', '▶ 0-12秒 · 两镜', '切镜后她的画外女声无缝继续。',
                               '她说：“这个原始人仰望星空，符合报警条件。”', '```'])
        self.assertIn('cross_cut_line_unanchored', self.design_codes(one_beat))

    def test_bridge_insert_heading_and_hands_only_close_up(self):
        text = '\n'.join(['### B01｜0–4秒｜补镜头', '```text', '▶ 0-4秒 · B01 · 扣下手机',
                          '18° 视角微距特写，只拍阿岚的右手、手机和桌面。指尖还搭在手机边缘。', '```'])
        code, result = self.run_delivery(text, '--target', '0')
        self.assertEqual(result['shots'][0]['id'], 'B01')
        self.assertNotIn('body_object_relation_missing', {x['code'] for x in result['warnings']})
        whole = '\n'.join(['### S01｜0–4秒｜x', '```text', '▶ 0-4秒 · 等', '他俯身撑在桌沿。', '```'])
        self.assertIn('body_object_relation_missing', self.design_codes(whole))

    def pacing_codes(self, rows):
        table = ['## 节奏曲线', '| 段落 | 时间 | 功能 | 强度 | 镜长 | 备注 |', '| --- | --- | --- | --- | --- | --- |']
        table += [f'| {n} | {a}–{b}秒 | x | {lv} | 2 秒 | |' for n, a, b, lv in rows]
        text = '\n'.join(table + ['', '### S01｜0–60秒｜x', '```text', '▶ 0-60秒 · 全片', '她走。', '```'])
        _, result = self.run_delivery(text, '--target', '0')
        return {x['code'] for x in result['warnings'] if x['code'].startswith('pacing_')}

    def test_pacing_curve_shape(self):
        good = [('钩子', 0, 4, 3), ('铺垫', 4, 15, 2), ('中点', 15, 30, 4), ('最低点', 30, 42, 2), ('高潮', 42, 55, 5), ('结局', 55, 60, 2)]
        self.assertEqual(self.pacing_codes(good), set())
        flat = [('一', 0, 20, 3), ('二', 20, 40, 3), ('三', 40, 60, 4)]
        self.assertIn('pacing_flat', self.pacing_codes(flat))
        early = [('开场', 0, 15, 2), ('高潮', 15, 25, 5), ('余下', 25, 60, 2)]
        self.assertEqual(self.pacing_codes(early), {'pacing_peak_early', 'pacing_tail_long', 'pacing_opening_slow'})

    def test_framework_coverage_and_beat_fields(self):
        thin = '\n'.join(['### S01｜0–6秒｜x', '```text', '▶ 0-6秒 · 静', '她低头。', '```'])
        code, result = self.run_delivery(thin, '--target', '0')
        core = [x for x in result['warnings'] if x['code'] == 'framework_core_missing']
        self.assertEqual(core[0]['parts'], ['镜头运动', '人物与空间'])
        self.assertIn('光影', result['framework_missing']['S01'])
        framed = '\n'.join(['### S01｜0–6秒｜x', '```text', '【人物与空间】她站在门口右侧，离桌约两米。',
                            '【分镜时间轴】', '▶ 0-3秒 · 抬眼', '人物动作：她抬眼。', '镜头运动：镜头 C 缓慢推进。',
                            '▶ 3-6秒 · 转身', '人物动作：她转身。', '【负面约束与验收】不要字幕。', '```'])
        code, result = self.run_delivery(framed, '--target', '0')
        fields = [x for x in result['warnings'] if x['code'] == 'beat_fields_missing']
        self.assertEqual(fields, [{'shot': 'S01', 'code': 'beat_fields_missing', 'beat': [3.0, 6.0], 'fields': ['镜头运动']}])
        self.assertNotIn('framework_core_missing', {x['code'] for x in result['warnings']})

    def test_reference_budget_counts_mixed_labels_and_relaxes_for_ads(self):
        refs = ' '.join(f'{{{{Mixed {i}}}}} 职责{i}。' for i in range(1, 9))
        body = ['### S01｜0–6秒｜x', '```text', refs, '▶ 0-6秒 · 静', '她站在左侧。镜头缓慢推进。', '```']
        _, result = self.run_delivery('\n'.join(body), '--target', '0')
        over = [x for x in result['warnings'] if x['code'] == 'refs_over_budget']
        self.assertEqual((over[0]['count'], over[0]['budget']), (8, 4))
        _, result = self.run_delivery('\n'.join(['## 制作简报', '类型：电商带货　时长：6秒', ''] + body), '--target', '0')
        self.assertNotIn('refs_over_budget', {x['code'] for x in result['warnings']})

    def test_ad_budget_is_30_images_and_product_mention_is_not_an_ad(self):
        def run(n, kind):
            refs = ' '.join(f'@Image {i} 职责{i}。' for i in range(1, n + 1))
            body = ['## 制作简报', f'类型：{kind}　时长：6秒', '', '### S01｜0–6秒｜x', '```text', refs,
                    '▶ 0-6秒 · 静', '她站在左侧。镜头缓慢推进。', '```']
            _, result = self.run_delivery('\n'.join(body), '--target', '0')
            return {x['code']: x for x in result['warnings']}
        codes = run(30, '电商带货')
        self.assertNotIn('refs_over_budget', codes)
        self.assertNotIn('refs_over_platform_cap', codes)
        codes = run(31, '品牌广告')
        self.assertEqual((codes['refs_over_budget']['budget'], codes['refs_over_platform_cap']['cap']), (30, 30))
        codes = run(13, '叙事短片')
        self.assertEqual(codes['refs_over_budget']['budget'], 4)
        self.assertNotIn('refs_over_platform_cap', codes)
        self.assertEqual(run(13, '叙事短片，含产品露出')['refs_over_budget']['budget'], 4)

    def test_platform_cap_is_30_images_10_videos_10_audio_counted_per_type(self):
        def run(images, videos, audio, kind='电商带货'):
            refs = ' '.join([f'@Image {i} 职责{i}。' for i in range(1, images + 1)]
                            + [f'@Video {i} 动作{i}。' for i in range(1, videos + 1)]
                            + [f'@Audio {i} 音色{i}。' for i in range(1, audio + 1)])
            body = ['## 制作简报', f'类型：{kind}　时长：6秒', '', '### S01｜0–6秒｜x', '```text', refs,
                    '▶ 0-6秒 · 静', '她站在左侧。镜头缓慢推进。', '```']
            _, result = self.run_delivery('\n'.join(body), '--target', '0')
            return result['warnings']
        # 4 + 5 + 4 = 13 items was over the old "12 in total"; per type it is within the caps.
        warnings = run(4, 5, 4, '叙事短片')
        self.assertNotIn('refs_over_platform_cap', {x['code'] for x in warnings})
        self.assertNotIn('refs_over_budget', {x['code'] for x in warnings})
        self.assertNotIn('refs_over_platform_cap', {x['code'] for x in run(30, 10, 10)})
        cap = [(x['kind'], x['count'], x['cap']) for x in run(31, 11, 11) if x['code'] == 'refs_over_platform_cap']
        self.assertEqual(cap, [('image', 31, 30), ('video', 11, 10), ('audio', 11, 10)])

    def test_mixing_body_sides_with_screen_sides_warns(self):
        mixed = '\n'.join(['### S01｜0–6秒｜x', '```text', '▶ 0-6秒 · 静',
                            '窗在她的左手边，窗在画面右侧边缘。镜头缓慢推进。', '```'])
        _, result = self.run_delivery(mixed, '--target', '0')
        self.assertIn('side_reference_mixed', {x['code'] for x in result['warnings']})
        screen_only = mixed.replace('窗在她的左手边，', '')
        _, result = self.run_delivery(screen_only, '--target', '0')
        self.assertNotIn('side_reference_mixed', {x['code'] for x in result['warnings']})

    def test_side_check_reads_names_skips_quoted_bans_and_qita(self):
        def codes(line, brief=()):
            text = '\n'.join(list(brief) + ['### S01｜0–6秒｜x', '```text', '4 0-6秒 · 静', line + '镜头缓慢推进。', '```'])
            return {x['code'] for x in self.run_delivery(text, '--target', '0')[1]['warnings']}
        named = '窗在阿岚左侧，台灯在画面右侧。'
        self.assertIn('side_reference_mixed', codes(named, ['## 制作简报', '人物：阿岚、小陈', '']))
        self.assertNotIn('side_reference_mixed', codes(named))
        self.assertNotIn('side_reference_mixed', codes('其他左侧的座位空着，窗在画面右侧。'))
        self.assertNotIn('side_reference_mixed', codes('窗在画面右侧。负面约束：不写“她的左手边”这类说法。'))
        self.assertIn('side_reference_mixed', codes('窗在她身体左侧，门在画框右侧。'))
        self.assertIn('side_reference_mixed', codes('窗在小陈的右手边，门在镜头左侧。', ['## 制作简报', '人物：阿岚、小陈', '']))
        self.assertNotIn('side_reference_mixed', codes('窗在小陈的右手边，门在镜头左侧。'))
        two = ['## 制作简报', '人物：阿岚、小陈', '']
        self.assertNotIn('side_reference_mixed', codes('阿岚在小陈右侧，窗在画面左侧。', two))
        self.assertNotIn('side_reference_mixed', codes('她在他右侧，门在画面左侧。'))
        self.assertNotIn('side_reference_mixed', codes('台灯在桌子的左手边，门在画面右侧。'))
        self.assertNotIn('side_reference_mixed', codes('门在画面右侧。不要写她的左手边。'))
        self.assertIn('side_reference_mixed', codes('窗在画面的右手边，门在她身体左侧。'))
        self.assertIn('side_reference_mixed', codes('窗在岚的左侧，门在画面右侧。', ['## 制作简报', '人物：岚、陈', '']))

    def test_side_check_keeps_body_side_after_zhan_zai(self):
        def codes(line, brief=()):
            text = '\n'.join(list(brief) + ['### S01｜0–6秒｜x', '```text', '4 0-6秒 · 静', line + '镜头缓慢推进。', '```'])
            return {x['code'] for x in self.run_delivery(text, '--target', '0')[1]['warnings']}
        two = ['## 制作简报', '人物：阿岚、小陈', '']
        self.assertIn('side_reference_mixed', codes('小陈站在她的左手边，窗在画面右侧。', two))
        self.assertIn('side_reference_mixed', codes('窗在左手边，门在画面右侧。'))
        self.assertNotIn('side_reference_mixed', codes('窗在画面左侧，门在画面右侧。'))
        self.assertIn('side_reference_mixed', codes('他站在她的右手边，门在画面左侧。'))
        self.assertNotIn('side_reference_mixed', codes('小陈站在阿岚右侧，窗在画面左侧。', two))

    def test_side_check_allows_explicit_conversion(self):
        def codes(line):
            text = '\n'.join(['### S01｜0–6秒｜x', '```text', '4 0-6秒 · 静', line + '镜头缓慢推进。', '```'])
            return {x['code'] for x in self.run_delivery(text, '--target', '0')[1]['warnings']}
        self.assertNotIn('side_reference_mixed', codes('样本盒在她的右手边，也就是画面左侧。'))
        self.assertIn('side_reference_mixed', codes('样本盒在她的右手边，门在画面左侧。'))
        self.assertIn('side_reference_mixed', codes('样本盒在她的右手边，也就是画面左侧；窗在她的左手边，门在画面右侧。'))

    def test_clarify_gate_exists_and_is_referenced(self):
        root = Path(__file__).resolve().parents[1]
        gate = (root / 'references' / 'clarify-gate.md').read_text(encoding='utf-8')
        for word in ['复述', '别问了', '未达标', '你定', '预测关']:
            self.assertIn(word, gate)
        for page in ['SKILL.md', 'references/intake.md', 'defaults.md']:
            self.assertIn('clarify-gate.md', (root / page).read_text(encoding='utf-8'))

    def test_clarify_status_line_is_checked(self):
        body = ['### S01｜0–6秒｜x', '```text', '▶ 0-6秒 · 静', '她坐着。镜头缓慢推进。', '```']
        def codes(brief):
            return {x['code'] for x in self.run_delivery('\n'.join(brief + body), '--target', '0')[1]['warnings']}
        self.assertIn('clarify_status_missing', codes([]))
        self.assertIn('clarify_unresolved_missing', codes(['门槛状态：未达标', '']))
        ok = codes(['门槛状态：未达标　未问清：受众、看完留下什么', ''])
        self.assertFalse({'clarify_status_missing', 'clarify_unresolved_missing'} & ok)
        self.assertFalse({'clarify_status_missing', 'clarify_unresolved_missing'} & codes(['门槛状态：达标', '']))

    def test_single_character_name_needs_de(self):
        def codes(line, brief=()):
            text = '\n'.join(list(brief) + ['### S01｜0–6秒｜x', '```text', '4 0-6秒 · 静', line + '镜头缓慢推进。', '```'])
            return {x['code'] for x in self.run_delivery(text, '--target', '0')[1]['warnings']}
        brief = ['## 制作简报', '人物：林、陈', '']
        self.assertNotIn('side_reference_mixed', codes('树林左侧有雾，门在画面右侧。', brief))
        self.assertNotIn('side_reference_mixed', codes('窗在岚左侧，门在画面右侧。', ['## 制作简报', '人物：岚、陈', '']))
        self.assertIn('side_reference_mixed', codes('雾在林的左侧，门在画面右侧。', brief))

    def test_vague_terms_warn_only_when_dense(self):
        vague = '\n'.join(['### S01｜0–6秒｜x', '```text', '▶ 0-6秒 · 静',
                           '电影感，高级感，震撼，唯美，顶级大片感。她站在左侧，镜头缓慢推进。', '```'])
        _, result = self.run_delivery(vague, '--target', '0')
        hit = [x for x in result['warnings'] if x['code'] == 'vague_terms']
        self.assertEqual(hit[0]['count'], 6)
        plain = vague.replace('电影感，高级感，震撼，唯美，顶级大片感。', '台灯从左侧照来，浅景深。')
        _, result = self.run_delivery(plain, '--target', '0')
        self.assertNotIn('vague_terms', {x['code'] for x in result['warnings']})

    def test_refusal_guard_reads_framework_heading(self):
        text = '\n'.join(['### S01｜0–4秒｜x', '```text', '▶ 0-4秒 · 拒食', '马一口没动。', '【负面约束与验收】马不进食、嘴不碰草。', '```'])
        self.assertNotIn('refusal_not_constrained', self.design_codes(text))

    def test_attempt_and_refusal_failures_warn_and_fixes_pass(self):
        fixtures = ROOT / 'tests' / 'fixtures'
        self.assertEqual(self.design_codes((fixtures / 'negative_s11test.md').read_text(encoding='utf-8')),
                         {'attempt_written_as_completion', 'refusal_not_constrained'})
        fixed = '\n'.join(['### S01｜0–8秒｜x', '```text', '▶ 0-4秒 · 护袍',
                            '吴兵弯腰把右手伸向袍子，手离袍子还有一掌远时，马头猛地压下来，他把手缩回。手指始终没有碰到袍子，袍子仍在原地。',
                            '▶ 4-8秒 · 拒食', '槽里满是新草，马忠说：“三天了，草料一口没动。”',
                            '【负面约束】', '动作：马不进食、嘴不碰草；袍子不被拿起。', '```'])
        self.assertEqual(self.design_codes(fixed), set())

    def test_prompt_below_target_density_warns(self):
        text = '\n'.join(['### S01｜0–10秒｜x', '```text', '▶ 0-10秒 · 静', '她站着。', '```'])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'd.md'
            path.write_text(text, encoding='utf-8')
            # Soft budget off so density floor is the length policy under test (2.15.1).
            result = self.invoke('check_timing.py', '--delivery', path, '--target', '100', '--soft-budget', '0')
            codes = {x['code'] for x in json.loads(result.stdout)['warnings']}
            self.assertIn('prompt_below_target', codes)
            result = self.invoke('check_timing.py', '--delivery', path, '--target', '0', '--soft-budget', '0')
            codes = {x['code'] for x in json.loads(result.stdout)['warnings']}
            self.assertNotIn('prompt_below_target', codes)

    def test_review_frames_builds_sheet_and_review(self):
        import shutil
        if not (shutil.which('ffmpeg') and shutil.which('ffprobe')):
            self.skipTest('ffmpeg not installed')
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / 'clip.mp4'
            made = subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                                   'testsrc=duration=4:size=320x180:rate=24', '-pix_fmt', 'yuv420p', str(video)])
            self.assertEqual(made.returncode, 0)
            out = Path(tmp) / 'review'
            result = self.invoke('review_frames.py', video, '--beats', '0-2,2-4', '--out', out)
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = json.loads(result.stdout)
            # 0,1,2,3 every second, plus beat 1 at 0.1/1.0/1.9 and beat 2 at 2.1/3.0/3.9 (1.0 and 3.0 shared).
            self.assertEqual(summary['frames'], 8)
            # Native-resolution keyframes at each beat start, middle and end: 0.1, 1.0, 1.9, 2.1, 3.0, 3.9.
            self.assertEqual(summary['keyframes'], 6)
            self.assertEqual(len(list((out / 'keyframes').glob('*.jpg'))), 6)
            self.assertTrue((out / 'sheet-1.jpg').exists())
            review = (out / 'review.md').read_text(encoding='utf-8')
            self.assertIn('拍2 2–4秒', review)
            self.assertIn('| 拍 | 人体完整与接地 |', review)
            self.assertIn('提示词里的验收数 | 结论 |', review)


if __name__ == '__main__':
    unittest.main()
