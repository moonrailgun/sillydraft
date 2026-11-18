"""Local-only checks for the quality scorecard; no real model requests."""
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

from evaluate import save
import quality as subject

GOALS = ['第一章目标', '第二章目标', '第三章目标', '第四章目标']


class MetricsTests(unittest.TestCase):
    def test_counts_markers_per_thousand_hanzi(self):
        spec = json.loads(subject.SPEC.read_text())
        text = '他不是生气而是害怕——仿佛听见什么。他竟然笑了，心里一喜。\n\n短段。'
        m = subject.chapter_metrics(text, spec, 10)
        self.assertEqual(m['hanzi'], 26)
        self.assertEqual(m['targetRatio'], 2.6)
        expected = round(1000 / 26, 2)
        self.assertEqual({k: v for k, v in m['perThousand'].items() if v},
                         {'contrast': expected, 'dash': expected, 'vague': expected,
                          'surprise': expected, 'emotion': expected})
        self.assertEqual(m['shortParagraphs'], 0.5)

    def test_repeated_sentences_span_chapters(self):
        recap = '她终于明白那笔钱从来没有回到账上'
        found = subject.repeated_sentences([f'{recap}。别的。', '无关。', f'“{recap}！”'])
        self.assertEqual(found['count'], 1)
        self.assertEqual(found['items'][0]['chapters'], [1, 3])


class ProfileTests(unittest.TestCase):
    def test_story_profile_adds_genre_checks_and_dimensions(self):
        spec = json.loads(subject.SPEC.read_text())
        ids = [c['id'] for c in subject.checks_for(spec, 'junkyard')]
        common = len(spec['chapterChecks'])
        self.assertEqual(ids[:common], [c['id'] for c in spec['chapterChecks']])
        self.assertEqual(ids[common:], ['active', 'payoff', 'no_poison', 'earned', 'system'])
        self.assertIn('payoff_feel', subject.dims_for(spec, 'junkyard'))
        self.assertNotIn('payoff_feel', subject.dims_for(spec, 'projection'))
        fixture = json.loads((subject.HERE / 'fixtures-webnovel.json').read_text())
        story = next(s for s in fixture['stories'] if s['id'] == 'junkyard')
        self.assertEqual(len(story['chapters']), len(spec['stories']['junkyard']['chapters']), 'one checklist per chapter')


class ValidationTests(unittest.TestCase):
    sources = {'C01P0001': '正文。\n', 'C01P0002': '\n'}

    def check(self, **item):
        return {'checks': [{'id': 'O1', 'verdict': 'met', 'reason': '依据', 'sources': ['C01P0001'], **item}]}

    def test_accepts_cited_verdicts_and_uncited_uncertain(self):
        self.assertEqual(subject.validate_checks(self.check(), ['O1'], self.sources), {'C01P0001': '正文。\n'})
        subject.validate_checks(self.check(verdict='uncertain', sources=[]), ['O1'], self.sources)

    def test_rejects_missing_items_unknown_blank_or_absent_sources(self):
        for result, ids in ((self.check(), ['O1', 'O2']), (self.check(sources=['C09P0001']), ['O1']),
                            (self.check(sources=['C01P0002']), ['O1']), (self.check(sources=[]), ['O1']),
                            (self.check(verdict='pass'), ['O1']), (self.check(reason=' '), ['O1'])):
            with self.subTest(result=result), self.assertRaises(AssertionError):
                subject.validate_checks(result, ids, self.sources)


class Judge(BaseHTTPRequestHandler):
    requests = []
    flaky = False  # sample 3 calls the chapter ending a failure
    flaky_pair = False  # sample 3 calls every comparison a tie

    def log_message(self, *_):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        Judge.requests.append(request)
        if request['model'] == 'down':
            self.send_response(503)
            self.end_headers()
            return
        user = request['messages'][1]['content']
        shape = json.loads(user.split('输出结构：\n', 1)[1].split('\n', 1)[0])
        if 'checks' in shape:
            first = re.search(r'^\[(C\d\dP\d{4})\]', user, re.M).group(1)
            output = {'checks': [{'id': c['id'], 'reason': '做到', 'sources': [first],
                                  'verdict': 'violated' if Judge.flaky and request['seed'] == 3 and c['id'] == 'ending' else 'met'}
                                 for c in shape['checks']]}
        else:
            winner = re.search(r'^\[([AB]):C\d\dP\d{4}\] 左书', user, re.M).group(1)
            cited = re.search(rf'^\[({winner}:C\d\dP\d{{4}})\]', user, re.M).group(1)
            winner = 'tie' if Judge.flaky_pair and request['seed'] == 3 else winner
            output = {'dimensions': {d: {'winner': winner, 'reason': '左书更好', 'sources': [cited]}
                                     for d in shape['dimensions']}}
        content = '{invalid' if request['model'] == 'invalid' else json.dumps(output, ensure_ascii=False)
        body = ('data: ' + json.dumps({'choices': [{'index': 0, 'delta': {'content': content},
                                                 'finish_reason': 'stop'}]}) + '\n\ndata: [DONE]\n\n').encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        Judge.requests = []
        Judge.flaky = False
        Judge.flaky_pair = False
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        spec = json.loads(subject.SPEC.read_text())
        spec['stories'] = {'test': {'chapters': [['甲', '乙'], ['丙'], ['丁'], ['戊']], 'book': [
            {'id': 'X1', 'category': '设定', 'until': 2, 'text': '早期设定'},
            {'id': 'X2', 'category': '伏笔', 'until': 4, 'text': '第四章回收'}]}}
        self.original_spec = subject.SPEC
        subject.SPEC = self.root / 'spec.json'
        save(subject.SPEC, spec)
        self.fixture = {'writer': 'writer', 'chapterCharacters': 10, 'stories': [
            {'id': 'test', 'split': 'development', 'title': '题', 'chapters': GOALS},
            {'id': 'sealed', 'split': 'holdout', 'title': '封', 'chapters': GOALS}]}
        save(self.root / 'fixture.json', self.fixture)
        for name, text in (('left', '左书'), ('right', '右书')):
            (self.root / name).mkdir()
            save(self.root / name / 'fixture.json', self.fixture)
            for n in range(1, 4):
                (self.root / name / f'{n:02}.txt').write_text(f'{text} 第{n}章。\n\n第二段。\n')
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Judge)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()
        subject.SPEC = self.original_spec
        self.temporary.cleanup()

    def args(self, **values):
        defaults = dict(fixture=self.root / 'fixture.json', story='test', holdout=False, label=None,
                        left_label=None, right_label=None, judge=['judge'], attempt=1, workers=4,
                        samples=3, cache=self.root / 'cache',
                        base_url=f'http://127.0.0.1:{self.server.server_port}')
        return SimpleNamespace(**{**defaults, **values})

    def user(self, marker):
        found = [r['messages'][1]['content'] for r in Judge.requests
                 if marker in r['messages'][1]['content'] and r['seed'] == 1]
        self.assertEqual(len(found), 1, marker)
        return found[0]

    def quiet(self, function, *args):
        with redirect_stdout(io.StringIO()) as output:
            function(*args)
        return output.getvalue()

    def test_check_resumes_extends_and_scores_only_reached_book_items(self):
        args = self.args(run=self.root / 'left', output=self.root / 'check')
        self.quiet(subject.check, args)
        self.assertEqual(len(Judge.requests), 12, 'three chapters and one book cell, three samples each')
        self.assertTrue(all(r['temperature'] == 0 for r in Judge.requests))
        orders = {tuple(re.findall(r'"id": "(\w+)", "verdict"', r['messages'][1]['content']))
                  for r in Judge.requests if '本次只评第1章' in r['messages'][1]['content']}
        self.assertEqual(len(orders), 3, 'each sample sees the checklist in another order')
        book = json.loads(self.user('until 是该项最晚涉及的章：\n').split('until 是该项最晚涉及的章：\n')[1].split('\n')[0])
        self.assertEqual([i['id'] for i in book], ['X1'], 'items past the written chapters wait')
        chapter_one = self.user('本次只评第1章')
        self.assertIn('本章目标约 10 汉字，实际 7 汉字', chapter_one)
        self.assertIn('"O1"', chapter_one)
        self.assertIn('"progress"', chapter_one)
        self.assertNotIn('"split"', chapter_one)
        self.quiet(subject.check, args)
        self.assertEqual(len(Judge.requests), 12, 'completed cells send nothing')

        (self.root / 'left' / '04.txt').write_text('左书 第4章。\n')
        self.quiet(subject.check, args)
        self.assertEqual(len(Judge.requests), 18, 'only chapter four and the longer book cell')
        self.assertIn('"X2"', self.user('全部4章'))
        summary = subject.check_summary(args.output)
        four = summary['chapters'][3]
        self.assertEqual((four['hanzi'], four['targetRatio'], four['outline'], four['common']), (4, 0.4, [1.0], [1.0]))
        self.assertEqual(summary['categories'], {'设定': [1.0], '伏笔': [1.0]})
        self.assertEqual(summary['stability']['exact'], [1.0])
        page = subject.report([args.output])
        self.assertIn('<title>《题》评分卡</title>', page)
        self.assertIn('id="report-data"', page)

        copy = self.args(run=self.root / 'left', output=self.root / 'again')
        self.quiet(subject.check, copy)
        self.assertEqual(len(Judge.requests), 18, 'identical requests reuse cached results')
        self.assertEqual(subject.check_summary(copy.output), summary, 'same book, standard and judge score the same')
        self.assertEqual(subject.report([copy.output]), page)

        (self.root / 'left' / '01.txt').write_text('改过的第一章。\n')
        with self.assertRaises(AssertionError):
            self.quiet(subject.check, args)

    def test_compare_counterbalances_order(self):
        (self.root / 'left' / '04.txt').write_text('左书 第4章。\n')
        args = self.args(left=self.root / 'left', right=self.root / 'right', output=self.root / 'pair')
        self.quiet(subject.compare, args)
        self.assertEqual(len(Judge.requests), 18, 'shared chapters, two orders, three samples')
        firsts = [re.search(r'^\[A:C\d\dP\d{4}\] (.书)', r['messages'][1]['content'], re.M).group(1)
                  for r in Judge.requests]
        self.assertEqual(sorted(firsts), ['右书'] * 9 + ['左书'] * 9)
        summary = subject.compare_summary(args.output)
        prose = summary['dims'][0]
        self.assertEqual((prose['id'], prose['rate'], prose['spread'], prose['order']), ('prose', [1.0], [0.0], [1.0]))
        self.assertEqual(summary['chapters'][2]['rate'], [1.0])
        self.assertEqual(summary['stability']['widest'], [0.0])
        self.assertEqual(summary['stability']['order'], [1.0])
        with self.assertRaises(AssertionError):
            subject.report([args.output])  # a page needs at least one checked book

    def test_disagreeing_samples_are_reported_and_outvoted(self):
        Judge.flaky = True
        args = self.args(run=self.root / 'left', output=self.root / 'flaky')
        self.quiet(subject.check, args)
        stability = subject.check_summary(args.output)['stability']
        self.assertEqual(stability['unstable'], [('ending', 3)])
        self.assertEqual(subject.check_summary(args.output)['chapters'][0]['common'], [1.0],
                         'the median outvotes one dissenting sample')
        common = len(json.loads(subject.SPEC.read_text())['chapterChecks'])
        items = (2 + common) + (1 + common) + (1 + common) + 1  # outline items per chapter, plus one book item
        spread = (1 / (2 + common) + 2 / (1 + common)) / 3  # sample 3 fails one item in each chapter
        self.assertEqual([round(stability[k][0], 4) for k in ('exact', 'binary', 'spread')],
                         [round((items - 3) / items, 4)] * 2 + [round(spread, 4)],
                         'every item but the three dissenting endings agrees in all samples')
        self.assertFalse(subject.passes(stability['binary'], 1.0, True), 'any disagreement misses a perfect gate')

    def test_pairwise_stability_reads_aggregate_spread(self):
        Judge.flaky_pair = True
        args = self.args(left=self.root / 'left', right=self.root / 'right', output=self.root / 'pair')
        self.quiet(subject.compare, args)
        summary = subject.compare_summary(args.output)
        self.assertEqual(summary['stability']['widest'], [0.5], 'samples report 1.0, 1.0 and 0.5')
        self.assertEqual(summary['stability']['exact'], [0.0])
        self.assertEqual((summary['dims'][0]['rate'], summary['dims'][0]['spread']), ([1.0], [0.5]),
                         'the median still outvotes the tie')

    def test_two_judges_cross_score_and_report_their_agreement(self):
        judges = ['codex/judge-a', 'codex/judge-b']
        check = self.args(run=self.root / 'left', output=self.root / 'two', judge=judges)
        pair = self.args(left=self.root / 'left', right=self.root / 'right', output=self.root / 'two-pair', judge=judges)
        self.quiet(subject.check, check)
        self.quiet(subject.compare, pair)
        self.assertEqual(len(Judge.requests), 24 + 36, 'every cell is judged by both judges')
        summary = subject.check_summary(check.output)
        self.assertEqual(summary['judgeAgreement'], {'exact': 1.0, 'binary': 1.0})
        self.assertEqual(summary['outline'], [1.0, 1.0])
        self.assertEqual(subject.compare_summary(pair.output)['judgeDirection'], 1.0)
        page = subject.report([check.output, pair.output])
        self.assertIn('评审之间只看“做到 / 没做到”时一致', page)
        self.assertIn('judge-a 1.00 · judge-b 1.00', page)

    def test_combine_takes_median_and_splits_to_half(self):
        self.assertEqual(subject.combine([1.0, 1.0, 0.0]), 1.0)
        self.assertEqual(subject.combine([1.0, 0.5, 0.0]), 0.5)
        self.assertEqual(subject.combine([1.0, 0.0]), 0.5)
        self.assertEqual(subject.combine([1.0, None, None]), None)
        self.assertEqual(subject.combine([0.0, 0.0, None]), 0.0)

        one_present = subject.judged_items([({'checks': [{'id': 'O1', 'verdict': 'met', 'reason': '做到', 'sources': ['C01P0001']}]},
                                             {'C01P0001': '正文'}), None, None])
        settled_missing = subject.settle(one_present['O1'])
        self.assertIsNone(settled_missing['score'])
        self.assertEqual(settled_missing['verdict'], 'uncertain')
        self.assertEqual(settled_missing['samples'], ['met', 'missing', 'missing'])

        split_vote = subject.settle([
            {'verdict': 'met', 'reason': '甲理由', 'quote': 'A'},
            {'verdict': 'violated', 'reason': '乙理由', 'quote': 'B'},
            None,
        ])
        self.assertEqual(split_vote['score'], 0.5)
        self.assertEqual(split_vote['verdict'], 'partial')
        self.assertIn('甲理由', split_vote['reason'])
        self.assertIn('乙理由', split_vote['reason'])

    def test_holdout_sealed_and_judge_failures_retained(self):
        with self.assertRaises(AssertionError):
            subject.check(self.args(story='sealed', run=self.root / 'left', output=self.root / 'sealed'))
        self.assertEqual(Judge.requests, [])

        args = self.args(run=self.root / 'left', output=self.root / 'bad', judge=['invalid'])
        with self.assertRaises(AssertionError):
            self.quiet(subject.check, args)
        self.assertEqual(len(list(args.output.glob('*.invalid.json'))), 12)
        with self.assertRaises(AssertionError):
            self.quiet(subject.check, args)
        self.assertEqual(len(Judge.requests), 12, 'invalid attempts are never resent')
        args.attempt = 4
        with self.assertRaises(AssertionError):
            subject.check(args)

        args = self.args(run=self.root / 'left', output=self.root / 'down', judge=['down'])
        with self.assertRaises(AssertionError):
            self.quiet(subject.check, args)
        self.assertFalse(list(args.output.glob('*.invalid.json')), 'no response, nothing to retain as invalid')


if __name__ == '__main__':
    unittest.main()
