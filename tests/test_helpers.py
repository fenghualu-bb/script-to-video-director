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


if __name__ == '__main__':
    unittest.main()
