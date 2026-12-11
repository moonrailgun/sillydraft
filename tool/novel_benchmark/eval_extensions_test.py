"""Local-only unit tests for model-vs-model, direct_model, import_run, and genre fixtures."""
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import re
import tempfile
import threading
from types import SimpleNamespace
import unittest

import direct_model
from evaluate import save
import import_run
import quality

HERE = Path(__file__).resolve().parent


class StubLLM(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, *_):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        StubLLM.requests.append(req)
        user = req['messages'][1]['content']
        if '输出结构：\n' in user:
            shape = json.loads(user.split('输出结构：\n', 1)[1].split('\n', 1)[0])
            if 'checks' in shape:
                first = re.search(r'^\[(C\d\dP\d{4})\]', user, re.M).group(1)
                output = {'checks': [{'id': c['id'], 'reason': '做到', 'sources': [first], 'verdict': 'met'}
                                     for c in shape['checks']]}
            else:
                winner = re.search(r'^\[([AB]):C\d\dP\d{4}\] 模型甲', user, re.M).group(1)
                cited = re.search(rf'^\[({winner}:C\d\dP\d{{4}})\]', user, re.M).group(1)
                output = {'dimensions': {d: {'winner': winner, 'reason': '甲更好', 'sources': [cited]}
                                         for d in shape['dimensions']}}
            content = json.dumps(output, ensure_ascii=False)
        else:
            chapter = re.search(r'本次只写第(\d+)章', user).group(1)
            content = f'{req["model"]} 第{chapter}章正文。这是完整场景描写。\n\n第二段继续推进剧情。'
        body = ('data: ' + json.dumps({
            'model': req['model'],
            'choices': [{'index': 0, 'delta': {'content': content}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 100, 'completion_tokens': 50},
        }) + '\n\ndata: [DONE]\n\n').encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class GenreFixturesTests(unittest.TestCase):
    def test_genre_fixtures_and_spec_align(self):
        fixtures = json.loads((HERE / 'fixtures-genres.json').read_text(encoding='utf-8'))
        spec = json.loads((HERE / 'quality-spec-genres.json').read_text(encoding='utf-8'))
        story_ids = {s['id'] for s in fixtures['stories']}
        self.assertTrue({'brocade_ledger', 'seven_day_game', 'opera_ash', 'sword_furnace', 'orbital_salvage',
                         'antique_eye', 'rule_hospital', 'salt_envoy', 'factory_1988', 'mirror_detective'}.issubset(story_ids))
        splits = {s['id']: s['split'] for s in fixtures['stories']}
        self.assertIn('development', splits.values())
        self.assertIn('holdout', splits.values())

        common_ids = [c['id'] for c in spec['chapterChecks']]
        self.assertIn('style_fit', common_ids)
        self.assertIn('style_voice', spec['pairwise'])

        for story in fixtures['stories']:
            sid = story['id']
            self.assertEqual(len(story['chapters']), 16, sid)
            self.assertIn(sid, spec['stories'], f'Missing spec story entry for {sid}')
            entry = spec['stories'][sid]
            self.assertIn(entry['profile'], spec['profiles'], f'Unknown profile for {sid}')
            self.assertEqual(len(entry['chapters']), len(story['chapters']), f'Chapter checklist count mismatch for {sid}')
            book_ids = [item['id'] for item in entry['book']]
            self.assertEqual(len(book_ids), len(set(book_ids)), f'Duplicate book check IDs in {sid}')
            for item in entry['book']:
                self.assertTrue(1 <= item['until'] <= len(story['chapters']), f'Invalid until in {sid}:{item["id"]}')
            checks = quality.checks_for(spec, sid)
            self.assertGreater(len(checks), len(spec['chapterChecks']), f'Profile did not add checks for {sid}')
            self.assertIn('style_fit', [c['id'] for c in checks])
            self.assertIn('style_voice', quality.dims_for(spec, sid))


class DirectModelTests(unittest.TestCase):
    def setUp(self):
        StubLLM.requests = []
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fixture_path = self.root / 'fixture.json'
        self.fixture = {
            'writer': 'default-model',
            'chapterCharacters': 100,
            'stories': [{
                'id': 'mini',
                'split': 'development',
                'title': '测试题',
                'genre': '测试',
                'style': '写实',
                'bible': '设定文本',
                'chapters': ['第一章目标', '第二章目标', '第三章目标'],
            }],
        }
        save(self.fixture_path, self.fixture)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), StubLLM)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def test_generate_resume_and_reject_model_switch(self):
        out = self.root / 'run-a'
        args = SimpleNamespace(
            fixture=self.fixture_path, story='mini', output=out, base_url=self.base_url,
            writer='model-a', api_key='k', chapters=2, temperature=0.7, max_tokens=2000,
            context_chars=50000, solution='DirectLLM', notes='test', timeout=30,
        )
        with redirect_stdout(io.StringIO()):
            direct_model.generate(args)
        self.assertEqual(len(StubLLM.requests), 2)
        self.assertTrue((out / '01.txt').exists() and (out / '02.txt').exists())
        self.assertFalse((out / '03.txt').exists())
        meta = json.loads((out / 'run-meta.json').read_text())
        self.assertEqual(meta['solution'], 'DirectLLM')
        self.assertEqual(meta['writerModel'], 'model-a')

        # Resume to chapter 3: only chapter 3 is generated
        args.chapters = 3
        with redirect_stdout(io.StringIO()):
            direct_model.generate(args)
        self.assertEqual(len(StubLLM.requests), 3)
        self.assertIn('model-a 第2章正文', StubLLM.requests[2]['messages'][1]['content'])

        # Changing writer model in the same output directory must be rejected
        args.writer = 'model-b'
        with self.assertRaises(AssertionError):
            direct_model.generate(args)

    def test_assemble_history_truncates_deterministically(self):
        chapters = [f'第{i}章' + '正' * 500 for i in range(1, 6)]
        text, truncated = direct_model.assemble_history(chapters, max_chars=1800)
        self.assertTrue(truncated)
        self.assertIn('前文节略', text)
        self.assertIn('<第5章>', text)


class ImportAndCalibrateTests(unittest.TestCase):
    def test_pack_single_file_and_calibrate_against_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture_path = root / 'fixture.json'
            fixture = {
                'writer': 'default',
                'chapterCharacters': 50,
                'stories': [{
                    'id': 'sample',
                    'split': 'development',
                    'title': '样题',
                    'genre': '网文',
                    'style': '快节奏',
                    'bible': '设定',
                    'chapters': ['目标1', '目标2'],
                }],
            }
            save(fixture_path, fixture)

            # Single combined manuscript with headings
            manuscript = root / 'external.md'
            manuscript.write_text(
                '# 第1章 开局\n\n他推开门走进旧货站，桌上摆着一只生锈怀表。\n\n'
                '# 第2章 转折\n\n雨点砸在铁皮棚上，他心里一紧，竟然看见红绳铜铃。\n',
                encoding='utf-8',
            )
            packed = root / 'packed-run'
            with redirect_stdout(io.StringIO()):
                import_run.pack(SimpleNamespace(
                    fixture=fixture_path, story='sample', source=manuscript, output=packed,
                    solution='CustomAgent', writer='vendor/model-x', reviewer='', notes='v1',
                    chapters=None, strip_heading=True, overwrite=False,
                ))
            self.assertEqual((packed / '01.txt').read_text().strip(), '他推开门走进旧货站，桌上摆着一只生锈怀表。')
            meta = json.loads((packed / 'run-meta.json').read_text())
            self.assertEqual((meta['solution'], meta['writerModel']), ('CustomAgent', 'vendor/model-x'))

            # Reference folder with local samples for calibration
            ref_dir = root / 'refs'
            ref_dir.mkdir()
            (ref_dir / 'ref1.txt').write_text(
                '第一章 起始\n\n巷口灯亮了，他拎着水壶往前走，鞋底沾了泥。街角烧烤摊冒着白烟。\n\n'
                '第二章 推进\n\n老板抬头看他一眼，把账本推过去，纸页边角卷起一截。\n',
                encoding='utf-8',
            )
            out_json = root / 'cal.json'
            out_md = root / 'cal.md'
            with redirect_stdout(io.StringIO()) as buf:
                import_run.calibrate(SimpleNamespace(
                    references=[ref_dir], spec=HERE / 'quality-spec-genres.json',
                    target=50, compare=[packed], out=out_json, markdown=out_md,
                ))
            cal = json.loads(out_json.read_text())
            self.assertEqual(cal['referenceBooks'], 1)
            self.assertEqual(cal['referenceChapters'], 2)
            self.assertEqual(len(cal['comparisons']), 1)
            self.assertIn('CustomAgent (vendor/model-x)', buf.getvalue())
            self.assertTrue(out_md.exists())


class CrossModelQualityTests(unittest.TestCase):
    def setUp(self):
        StubLLM.requests = []
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), StubLLM)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def test_compare_and_report_across_different_writer_models_and_custom_spec(self):
        spec_path = HERE / 'quality-spec-genres.json'
        fixtures_path = HERE / 'fixtures-genres.json'
        fixtures = json.loads(fixtures_path.read_text(encoding='utf-8'))

        # Two runs using DIFFERENT writer models in fixture.json & run-meta.json, same solution
        run_a = self.root / 'direct-model-a'
        run_b = self.root / 'direct-model-b'
        for run, writer, text in ((run_a, 'model-alpha', '模型甲'), (run_b, 'model-beta', '模型乙')):
            run.mkdir()
            f_copy = dict(fixtures)
            f_copy['writer'] = writer
            save(run / 'fixture.json', f_copy)
            save(run / 'run-meta.json', {'solution': 'DirectLLM', 'writerModel': writer, 'story': 'rule_hospital'})
            (run / '01.txt').write_text(f'{text} 22:00急诊楼反锁，他递温水发现对方左手端杯。\n\n22:58白大褂现身。\n')

        common = dict(
            fixture=fixtures_path, story='rule_hospital', spec=spec_path, holdout=False,
            judge=['model-alpha', 'judge-independent'], api_key='k', samples=1, attempt=1,
            workers=2, cache=self.root / 'cache', base_url=self.base_url,
        )
        out_a = self.root / 'check-a'
        out_b = self.root / 'check-b'
        out_pair = self.root / 'pair-ab'
        with redirect_stdout(io.StringIO()) as log:
            quality.check(SimpleNamespace(run=run_a, output=out_a, label='Alpha', **common))
            quality.check(SimpleNamespace(run=run_b, output=out_b, label='Beta', **common))
            quality.compare(SimpleNamespace(left=run_a, right=run_b, output=out_pair,
                                            left_label='Alpha', right_label='Beta', **common))
        self.assertIn('WARNING judge model-alpha is also a writer', log.getvalue())

        html = quality.report([out_a, out_b, out_pair])
        self.assertIn('模型对比', html)
        self.assertIn('DirectLLM', html)
        self.assertIn('model-alpha', html)
        self.assertIn('model-beta', html)
        self.assertIn('Alpha（model-alpha）', html)
        self.assertIn('规则严密', html)
        self.assertIn('文风与语感', html)

        pair_summary = quality.compare_summary(out_pair)
        self.assertIn('style_voice', [d['id'] for d in pair_summary['dims']])
        check_summary = quality.check_summary(out_a)
        self.assertIn('style_fit', check_summary['generic'])

        # Backward compatibility: historical compare directories predating style_voice still summarize & render cleanly.
        for path in out_pair.glob('*.result.json'):
            data = json.loads(path.read_text(encoding='utf-8'))
            data['dimensions'].pop('style_voice', None)
            save(path, data)
        legacy_summary = quality.compare_summary(out_pair)
        self.assertNotIn('style_voice', [d['id'] for d in legacy_summary['dims']])
        self.assertEqual(legacy_summary['rate'], [1.0, 1.0])
        legacy_html = quality.report([out_a, out_b, out_pair])
        self.assertIn('成对比较', legacy_html)


if __name__ == '__main__':
    unittest.main()
