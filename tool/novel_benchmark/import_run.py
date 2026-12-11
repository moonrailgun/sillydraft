"""Import external solution runs into the standard benchmark format, and calibrate
offline scorecard metrics against user-supplied local reference novels/samples."""
import argparse
import json
from pathlib import Path
import re
import statistics

from evaluate import hanzi, save
import quality

SPEC_DEFAULT = Path(__file__).resolve().parent / 'quality-spec.json'
CHAPTER_HEADING = re.compile(
    r'^\s*(?:#{1,6}\s*)?(?:第\s*[零一二三四五六七八九十百千万两0-9]+\s*[章回节卷集部篇]|Chapter\s+\d+)\b[^\n]*$',
    re.M | re.I,
)
TEXT_EXTS = {'.txt', '.md'}


def natural_key(path):
    parts = re.split(r'(\d+)', path.stem)
    return [int(p) if p.isdigit() else p.lower() for p in parts]


def split_single_file(text):
    """Split a combined manuscript into chapters using standard Chinese/English chapter headings."""
    matches = list(CHAPTER_HEADING.finditer(text))
    if not matches:
        stripped = text.strip()
        return [stripped] if stripped else []
    chapters = []
    for i, match in enumerate(matches):
        start = match.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        chunk = text[start:end].strip()
        if chunk:
            chapters.append(chunk)
    return chapters


def strip_first_heading(text):
    lines = text.splitlines()
    if lines and CHAPTER_HEADING.match(lines[0]):
        return '\n'.join(lines[1:]).strip()
    return text.strip()


def load_chapters_from_source(source, strip_heading=False):
    """Load ordered chapters from either a directory of chapter files or a single combined file."""
    source = Path(source)
    assert source.exists(), f'Source not found: {source}'
    if source.is_file():
        chapters = split_single_file(source.read_text(encoding='utf-8'))
    else:
        files = sorted(
            [p for p in source.iterdir()
             if p.is_file() and p.suffix.lower() in TEXT_EXTS and not p.name.startswith('.')],
            key=natural_key,
        )
        assert files, f'No .txt/.md chapter files found in {source}'
        chapters = [p.read_text(encoding='utf-8').strip() for p in files]
    chapters = [strip_first_heading(c) if strip_heading else c.strip() for c in chapters if c.strip()]
    assert chapters, f'No nonempty chapters loaded from {source}'
    return chapters


def pack(args):
    fixture = json.loads(args.fixture.read_text(encoding='utf-8'))
    story = next(s for s in fixture['stories'] if s['id'] == args.story)
    chapters = load_chapters_from_source(args.source, strip_heading=args.strip_heading)
    limit = args.chapters or min(len(chapters), len(story['chapters']))
    assert 1 <= limit <= len(chapters), f'Requested {limit} chapters, source has {len(chapters)}'
    assert limit <= len(story['chapters']), f'Requested {limit} chapters, story has {len(story["chapters"])}'
    chapters = chapters[:limit]

    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    if not args.overwrite and any(output.glob('*.txt')):
        raise FileExistsError(f'Output directory already contains chapters: {output} (use --overwrite to replace)')

    (output / 'fixture.json').write_text(json.dumps(fixture, ensure_ascii=False), encoding='utf-8')
    writer = (args.writer or fixture.get('writer') or 'unknown').strip()
    meta = {
        'solution': args.solution,
        'writerModel': writer,
        'story': args.story,
        'chapterTarget': fixture['chapterCharacters'],
        'importedFrom': str(args.source.resolve()),
        **({'reviewerModel': args.reviewer} if args.reviewer else {}),
        **({'notes': args.notes} if args.notes else {}),
    }
    save(output / 'run-meta.json', meta)
    for n, text in enumerate(chapters, 1):
        (output / f'{n:02}.txt').write_text(text + '\n', encoding='utf-8')
        save(output / f'{n:02}.json', {
            'chapter': n,
            'hanzi': hanzi(text),
            'characters': len(text),
            'imported': True,
        })
    summary = {
        'output': str(output.resolve()),
        'solution': args.solution,
        'writerModel': writer,
        'story': args.story,
        'chapters': len(chapters),
        'totalHanzi': sum(hanzi(c) for c in chapters),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def discover_books(paths):
    """Expand reference paths into (label, chapters) tuples. Supports single files,
    chapter directories, or a parent directory containing multiple book files/folders."""
    books = []
    for raw in paths:
        path = Path(raw)
        assert path.exists(), f'Reference path not found: {path}'
        if path.is_file():
            books.append((path.stem, load_chapters_from_source(path, strip_heading=True)))
            continue
        direct_texts = [p for p in path.iterdir() if p.is_file() and p.suffix.lower() in TEXT_EXTS]
        subdirs = sorted(p for p in path.iterdir() if p.is_dir() and not p.name.startswith('.'))
        if direct_texts and not subdirs:
            # Heuristic: if every txt file looks like an individual chapter (numeric prefix)
            # treat the folder as one book; if files have distinct non-numeric names and contain
            # multiple chapters inside, treat each file as a book.
            numeric = sum(bool(re.match(r'^(?:\d+|第[零一二三四五六七八九十百千万0-9]+章)', p.stem))
                          for p in direct_texts)
            if numeric >= max(1, len(direct_texts) // 2):
                books.append((path.name, load_chapters_from_source(path, strip_heading=True)))
            else:
                for file_path in sorted(direct_texts, key=natural_key):
                    books.append((file_path.stem, load_chapters_from_source(file_path, strip_heading=True)))
        else:
            for file_path in sorted(direct_texts, key=natural_key):
                books.append((file_path.stem, load_chapters_from_source(file_path, strip_heading=True)))
            for subdir in subdirs:
                sub_texts = [p for p in subdir.iterdir() if p.is_file() and p.suffix.lower() in TEXT_EXTS]
                if sub_texts:
                    books.append((subdir.name, load_chapters_from_source(subdir, strip_heading=True)))
    assert books, 'No readable reference texts found'
    return books


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(float(ordered[0]), 2)
    index = (len(ordered) - 1) * p
    low = int(index)
    high = min(low + 1, len(ordered) - 1)
    weight = index - low
    return round(float(ordered[low] * (1 - weight) + ordered[high] * weight), 2)


def summarize_distribution(values):
    clean = [v for v in values if v is not None]
    if not clean:
        return {'count': 0, 'mean': None, 'median': None, 'p25': None, 'p75': None, 'min': None, 'max': None}
    return {
        'count': len(clean),
        'mean': round(float(statistics.mean(clean)), 2),
        'median': round(float(statistics.median(clean)), 2),
        'p25': percentile(clean, 0.25),
        'p75': percentile(clean, 0.75),
        'min': round(float(min(clean)), 2),
        'max': round(float(max(clean)), 2),
    }


def calibrate(args):
    spec = json.loads(args.spec.read_text(encoding='utf-8'))
    books = discover_books(args.references)
    per_book = []
    all_chapters = []
    for label, chapters in books:
        stats = quality.metrics(chapters, spec, args.target)
        per_book.append({
            'label': label,
            'chapters': len(chapters),
            'book': stats['book'],
            'repeatedSentencesCount': stats['repeatedSentences']['count'],
        })
        all_chapters.extend(stats['chapters'])

    ai_keys = list(spec['aiTone'].keys())
    distribution = {
        'chapterHanzi': summarize_distribution([c['hanzi'] for c in all_chapters]),
        'paragraphCv': summarize_distribution([c['paragraphCv'] for c in all_chapters]),
        'shortParagraphs': summarize_distribution([c['shortParagraphs'] for c in all_chapters]),
        'repeatedStarts': summarize_distribution([c['repeatedStarts'] for c in all_chapters]),
        'perThousand': {
            k: summarize_distribution([c['perThousand'][k] for c in all_chapters])
            for k in ai_keys
        },
    }

    comparisons = []
    for run_dir in args.compare or []:
        chapters = quality.read_chapters(run_dir)
        stats = quality.metrics(chapters, spec, args.target)
        meta_path = run_dir / 'run-meta.json'
        meta = json.loads(meta_path.read_text(encoding='utf-8')) if meta_path.exists() else {}
        label = meta.get('solution', quality.origin(run_dir))
        if meta.get('writerModel'):
            label = f'{label} ({meta["writerModel"]})'
        flags = {}
        for k in ai_keys:
            val = stats['book']['perThousand'][k]
            ref = distribution['perThousand'][k]
            if ref['p75'] is not None and val > ref['p75']:
                flags[k] = 'above_p75'
            elif ref['p25'] is not None and val < ref['p25']:
                flags[k] = 'below_p25'
            else:
                flags[k] = 'in_iqr'
        comparisons.append({
            'label': label,
            'run': str(run_dir.resolve()),
            'chapters': len(chapters),
            'book': stats['book'],
            'repeatedSentencesCount': stats['repeatedSentences']['count'],
            'aiToneVsRef': flags,
        })

    result = {
        'spec': str(args.spec.resolve()),
        'referenceBooks': len(books),
        'referenceChapters': len(all_chapters),
        'books': per_book,
        'distribution': distribution,
        'comparisons': comparisons,
    }
    if args.out:
        save(args.out, result)
    md = render_calibration_markdown(result)
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(md, encoding='utf-8')
    print(md)


def render_calibration_markdown(result):
    names = quality.AI_TONE_NAMES
    dist = result['distribution']
    lines = [
        f'# 本地参考样本离线指标基线（{result["referenceBooks"]} 本 / {result["referenceChapters"]} 章）',
        '',
        '| 指标 | 参考中位数 | P25 – P75 | 均值 |' + ''.join(
            f' {c["label"]} |' for c in result['comparisons']
        ),
        '| --- | ---: | ---: | ---: |' + ' ---: |' * len(result['comparisons']),
    ]

    def fmt_row(label, ref_stat, comp_values):
        iqr = f'{ref_stat["p25"]} – {ref_stat["p75"]}'
        cells = ''.join(f' {v} |' for v in comp_values)
        return f'| {label} | {ref_stat["median"]} | {iqr} | {ref_stat["mean"]} |{cells}'

    lines.append(fmt_row(
        '单章汉字数', dist['chapterHanzi'],
        [round(c['book']['hanzi'] / max(c['chapters'], 1), 1) for c in result['comparisons']],
    ))
    lines.append(fmt_row(
        '段长变异系数 (越高越富变化)', dist['paragraphCv'],
        [c['book']['paragraphCv'] for c in result['comparisons']],
    ))
    lines.append(fmt_row(
        '极短段比例 (≤10字)', dist['shortParagraphs'],
        [c['book']['shortParagraphs'] for c in result['comparisons']],
    ))
    for k, ref_stat in dist['perThousand'].items():
        vals = []
        for c in result['comparisons']:
            v = c['book']['perThousand'][k]
            flag = c['aiToneVsRef'][k]
            mark = ' ↑' if flag == 'above_p75' else (' ↓' if flag == 'below_p25' else '')
            vals.append(f'{v}{mark}')
        lines.append(fmt_row(f'{names.get(k, k)}（每千字）', ref_stat, vals))

    if result['comparisons']:
        lines += ['', '> `↑` 表示高于参考样本 P75，`↓` 表示低于 P25；若某项在参考样本中本就高频，则应视为该题材常规风格而非硬伤。']
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)

    p = sub.add_parser('pack', help='Pack external chapters into a standard benchmark run directory')
    p.add_argument('fixture', type=Path)
    p.add_argument('story')
    p.add_argument('source', type=Path, help='Directory of chapter files or a single combined txt/md file')
    p.add_argument('output', type=Path)
    p.add_argument('--solution', required=True, help='Name of the solution/workflow (e.g. CustomAgent, HumanRef)')
    p.add_argument('--writer', default='', help='Model name used to generate the text (or human)')
    p.add_argument('--reviewer', default='', help='Optional internal reviewer model')
    p.add_argument('--notes', default='', help='Optional metadata notes')
    p.add_argument('--chapters', type=int, help='Import only the first K chapters')
    p.add_argument('--strip-heading', action='store_true', help='Strip leading chapter title lines')
    p.add_argument('--overwrite', action='store_true')

    c = sub.add_parser('calibrate', help='Compute offline metric baseline from local reference novels/samples')
    c.add_argument('references', type=Path, nargs='+', help='Local .txt/.md files or directories of reference works')
    c.add_argument('--spec', type=Path, default=SPEC_DEFAULT)
    c.add_argument('--target', type=int, default=2000)
    c.add_argument('--compare', type=Path, action='append', help='Compare one or more benchmark run dirs against baseline')
    c.add_argument('--out', type=Path, help='Write JSON summary')
    c.add_argument('--markdown', type=Path, help='Write Markdown table')

    args = parser.parse_args()
    globals()[args.command](args)


if __name__ == '__main__':
    main()
