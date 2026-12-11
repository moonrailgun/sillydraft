"""Minimal single-prompt direct-LLM novel generator for clean model-vs-model benchmarks.

Strips away workflow orchestration (planning, sidecar memory, review loops) so models
can be compared under an identical prompt, or serve as a raw-model baseline against
full writing solutions such as SillyDraft and InkOS."""
import argparse
import json
import os
from pathlib import Path
import time
import urllib.request

from evaluate import decode_response, digest, hanzi, save

SYSTEM_PROMPT = '''你是中文长篇小说作者。严格遵守用户给出的设定、文风、叙事视角与当前章目标，只输出当前章正文。
要求：
1. 写完整场景、动作、对话与细节，不要用提纲或概述替代正文。
2. 未来章纲仅作后续计划参考，绝不把未来章节的事件或答案提前写在本章。
3. 严守设定中的人物性格、能力边界、知情范围、时间线与账目数字，与已写前文保持一致。
4. 直接输出正文，不要输出章节分析、写作说明、字数统计或代码围栏。'''


def build_bible(story):
    return '\n\n'.join([
        f'书名：{story["title"]}\n题材：{story.get("genre", "")}',
        f'文风：{story.get("style", "")}',
        f'作者设定：{story.get("bible", "")}',
        '以下是未来创作计划，不能当作已发生的事实：',
        *[f'第{i + 1}章：{goal}' for i, goal in enumerate(story['chapters'])],
    ])


def assemble_history(chapters, max_chars):
    """Include full previous chapters when within budget; otherwise keep recent full chapters
    and deterministic head/tail excerpts of earlier ones."""
    if not chapters:
        return '（本章为第一章，无前文。）', False
    full_blocks = [f'<第{i + 1}章>\n{text.strip()}\n</第{i + 1}章>' for i, text in enumerate(chapters)]
    joined = '\n\n'.join(full_blocks)
    if len(joined) <= max_chars:
        return joined, False

    kept_recent = []
    used = 0
    # Reserve at least 25% budget for deterministic excerpts of earlier chapters.
    recent_budget = int(max_chars * 0.75)
    split_index = len(chapters)
    for i in range(len(chapters) - 1, -1, -1):
        block = full_blocks[i]
        if kept_recent and used + len(block) > recent_budget:
            break
        kept_recent.append(block)
        used += len(block) + 2
        split_index = i
    kept_recent.reverse()

    earlier = chapters[:split_index]
    if not earlier:
        return '\n\n'.join(kept_recent)[-max_chars:], True

    per_earlier = max(300, (max_chars - used) // len(earlier) - 40)
    excerpts = []
    for i, text in enumerate(earlier):
        stripped = text.strip()
        if len(stripped) <= per_earlier:
            body = stripped
        else:
            half = per_earlier // 2
            body = stripped[:half].rstrip() + '\n……（前文节略）……\n' + stripped[-half:].lstrip()
        excerpts.append(f'<第{i + 1}章（节略）>\n{body}\n</第{i + 1}章（节略）>')
    return '\n\n'.join(excerpts + kept_recent), True


def build_request(model, story, chapter_number, previous_chapters, target_chars,
                  temperature, max_tokens, context_chars):
    bible = build_bible(story)
    history, truncated = assemble_history(previous_chapters, context_chars)
    goal = story['chapters'][chapter_number - 1]
    user = '\n\n'.join([
        bible,
        '以下是已经写完的前文（既成事实，必须严格衔接）：',
        history,
        f'本次只写第{chapter_number}章：{goal}\n'
        f'目标约 {target_chars} 汉字（不含标点），写成完整场景，不要用提纲概述替代正文，不提前写后续章。',
    ])
    request = {
        'model': model,
        'temperature': temperature,
        'max_tokens': max_tokens,
        'stream': True,
        'stream_options': {'include_usage': True},
        'messages': [
            {'role': 'system', 'content': SYSTEM_PROMPT},
            {'role': 'user', 'content': user},
        ],
    }
    return request, {'historyChars': len(history), 'historyTruncated': truncated}


def send_stream(stem, request, base_url, api_key, timeout=900):
    started = time.time()
    req = urllib.request.Request(
        base_url.rstrip('/') + '/chat/completions',
        json.dumps(request, ensure_ascii=False).encode(),
        {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}',
            'User-Agent': 'SillyDraft-Benchmark/1.0',
        },
    )
    partial = stem.with_suffix('.partial')
    response_path = stem.with_suffix('.response')
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as resp, \
            partial.open('wb') as out:
        while chunk := resp.read1(65536):
            out.write(chunk)
            out.flush()
    partial.replace(response_path)
    return {'startedAt': started, 'elapsedSeconds': round(time.time() - started, 3)}


def generate(args):
    fixture = json.loads(args.fixture.read_text())
    story = next(s for s in fixture['stories'] if s['id'] == args.story)
    goals = story['chapters']
    assert goals and all(isinstance(g, str) and g.strip() for g in goals), 'Expected nonempty chapter goals'

    env_chapters = os.environ.get('NOVEL_BENCHMARK_CHAPTERS', '').strip()
    limit = args.chapters or (int(env_chapters) if env_chapters else len(goals))
    assert 1 <= limit <= len(goals), f'chapters must be 1-{len(goals)}'

    writer = (args.writer or os.environ.get('NOVEL_BENCHMARK_WRITER', '').strip()
              or fixture.get('writer', '')).strip()
    assert writer, 'Specify --writer or set writer in fixture.json'
    api_key = (args.api_key or os.environ.get('NOVEL_BENCHMARK_API_KEY', '').strip() or 'magpie')
    solution = (args.solution or os.environ.get('NOVEL_BENCHMARK_SOLUTION', '').strip() or 'DirectLLM')

    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    snapshot = output / 'fixture.json'
    serialized = json.dumps(fixture, ensure_ascii=False)
    if snapshot.exists():
        assert json.loads(snapshot.read_text()) == fixture, 'Fixture changed; use a new run directory'
    else:
        snapshot.write_text(serialized)

    meta = {
        'solution': solution,
        'writerModel': writer,
        'story': args.story,
        'chapterTarget': fixture['chapterCharacters'],
        'temperature': args.temperature,
        'maxTokens': args.max_tokens,
        'contextChars': args.context_chars,
        'systemPromptSha256': digest(SYSTEM_PROMPT),
        **({'notes': args.notes} if args.notes else {}),
    }
    meta_path = output / 'run-meta.json'
    if meta_path.exists():
        prev = json.loads(meta_path.read_text())
        for key in ('solution', 'writerModel', 'story', 'temperature', 'systemPromptSha256'):
            assert prev.get(key) == meta[key], f'Run {key} changed; use a new run directory'
    save(meta_path, meta)

    previous = []
    for n in range(1, limit + 1):
        txt_path = output / f'{n:02}.txt'
        done_path = output / f'{n:02}.json'
        if done_path.exists() and txt_path.exists():
            text = txt_path.read_text()
            assert text.strip(), f'Empty completed chapter: {txt_path}'
            previous.append(text)
            continue

        stem = output / f'chapter-{n:02}'
        assert not stem.with_suffix('.partial').exists(), (
            f'Interrupted stream retained at {stem.with_suffix(".partial")}; inspect before resuming'
        )
        request, ctx_info = build_request(
            writer, story, n, previous, fixture['chapterCharacters'],
            args.temperature, args.max_tokens, args.context_chars,
        )
        save(stem.with_suffix('.request.json'), request)
        print(f'{time.strftime("%Y-%m-%dT%H:%M:%S")} direct writing {n:02}/{limit:02} ({writer})', flush=True)
        timing = send_stream(stem, request, args.base_url, api_key, timeout=args.timeout)
        decoded = decode_response(stem.with_suffix('.response').read_bytes())
        save(stem.with_suffix('.decoded.json'), decoded)
        assert decoded['done'] and not decoded['errors'], f'Chapter {n} incomplete or errored: {decoded["errors"]}'
        assert decoded['finishReasons'] == ['stop'], f'Chapter {n} unexpected finish: {decoded["finishReasons"]}'
        text = decoded['content'].strip()
        assert text, f'Chapter {n} returned empty content'

        txt_path.write_text(text + '\n')
        result = {
            'chapter': n,
            'writerModel': writer,
            'solution': solution,
            'hanzi': hanzi(text),
            'characters': len(text),
            'usage': decoded['usage'],
            'models': decoded['models'],
            'finishReasons': decoded['finishReasons'],
            **ctx_info,
            **timing,
        }
        save(done_path, result)
        previous.append(text + '\n')
        print(json.dumps(result, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture', type=Path)
    parser.add_argument('story')
    parser.add_argument('output', type=Path)
    parser.add_argument('base_url')
    parser.add_argument('--writer', help='Override writer model from fixture.json')
    parser.add_argument('--api-key', help='Bearer API key (default: NOVEL_BENCHMARK_API_KEY or magpie)')
    parser.add_argument('--chapters', type=int, help='Stop after K chapters; increase K to resume')
    parser.add_argument('--temperature', type=float, default=0.7)
    parser.add_argument('--max-tokens', type=int, default=16000)
    parser.add_argument('--context-chars', type=int, default=120000)
    parser.add_argument('--solution', default=None, help='Solution label in run-meta.json (default: DirectLLM)')
    parser.add_argument('--notes', default='', help='Optional experiment notes')
    parser.add_argument('--timeout', type=int, default=900)
    generate(parser.parse_args())


if __name__ == '__main__':
    main()
