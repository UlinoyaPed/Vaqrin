#!/usr/bin/env python3
"""Measure instrumented vaqc C++ source coverage, without confusing it with spec coverage.

Run with the LLVM tools from the compiler's build toolchain. Reports are
separated by test selection (target/legacy/union); red tests can contribute
coverage, but coverage can never turn a failed acceptance into a pass.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

METRICS = ('lines', 'branches', 'regions', 'functions')
HERE = Path(__file__).resolve().parent


def summarize(document, source_root):
    root = source_root.resolve()
    files = {}
    for unit in document['data']:
        for entry in unit['files']:
            p = Path(entry['filename']).resolve()
            if not p.is_relative_to(root):
                continue
            rel = p.relative_to(root).as_posix()
            if rel in files:
                raise ValueError(f'duplicate coverage mapping for {rel}; use one compiler object')
            summary = entry['summary']
            item = {}
            for kind in METRICS:
                if kind not in summary:
                    raise ValueError(f'coverage missing {kind} for {rel}')
                count, covered = summary[kind]['count'], summary[kind]['covered']
                if not isinstance(count, int) or not isinstance(covered, int) or not 0 <= covered <= count:
                    raise ValueError(f'invalid coverage counts for {rel}:{kind}')
                item[kind] = metric(covered, count)
            files[rel] = item
    if not files:
        raise ValueError(f'no coverage mapping under {root}')
    totals = {kind: metric(sum(f[kind]['covered'] for f in files.values()),
                           sum(f[kind]['count'] for f in files.values())) for kind in METRICS}
    if not totals['lines']['count'] or not totals['lines']['covered']:
        raise ValueError('no executed source lines in selected profile')
    # List source files that lack a mapping, rather than silently declaring
    # them uncovered or claiming the measured set is the entire codebase.
    expected = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.suffix in {'.cpp','.c','.h','.hpp'}}
    return {'source_root': str(root), 'totals': totals, 'files': dict(sorted(files.items())),
            'unmapped_sources': sorted(expected - files.keys())}


def metric(covered, count):
    return {'covered': covered, 'count': count, 'percent': round(covered*100/count, 3) if count else None}


def run(args):
    r = subprocess.run(list(map(str,args)), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if r.returncode:
        raise RuntimeError(f'{args[0]} exit {r.returncode}: {r.stderr.decode(errors="replace")}')
    if r.stderr:
        print(r.stderr.decode(errors='replace'), file=sys.stderr, end='')
    return r.stdout


def measure(args):
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    profiles = sorted({p.resolve() for directory in args.profiles for p in directory.rglob('*.profraw') if p.stat().st_size})
    if not profiles:
        raise ValueError('no nonempty raw profiles; instrument vaqc and run tests first')
    binary = args.binary.resolve(strict=True)
    source = args.source_root.resolve(strict=True)
    merged = output/'compiler.profdata'
    # -f profile list avoids command line length limits; profile pools keep
    # the normal workflow to a handful of files anyway.
    listing = output/'profiles.txt'
    listing.write_text(''.join(str(p)+'\n' for p in profiles), encoding='utf-8')
    run([args.profdata, 'merge', '-sparse', '-f', listing, '-o', merged])
    data = json.loads(run([args.cov, 'export', binary, f'-instr-profile={merged}', '-summary-only']))
    summary = summarize(data, source)
    summary.update({'selection': args.label, 'profile_files': len(profiles),
                    'compiler': str(binary), 'commit': args.commit,
                    'coverage_tool': run([args.cov,'--version']).decode().strip(),
                    'scope_note': 'Instrumented compiler source only. Excludes LLVM, native generated programs and Vaqrin standard-library source.'})
    (output/'summary.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False)+'\n',encoding='utf-8')
    def fmt(v):
        return 'n/a' if v['percent'] is None else f"{v['percent']:.2f}% ({v['covered']}/{v['count']})"
    text = [f"Compiler coverage: {args.label}",f"Commit: {args.commit}",summary['scope_note'],'',
            'TOTAL: '+', '.join(f'{k}={fmt(v)}' for k,v in summary['totals'].items()),'',
            'Files ordered by uncovered branches:']
    for name, counts in sorted(summary['files'].items(),key=lambda e:(-(e[1]['branches']['count']-e[1]['branches']['covered']),e[0])):
        text.append(name+': '+', '.join(f'{k}={fmt(v)}' for k,v in counts.items()))
    text += ['', 'Sources with no coverage mapping:', *summary['unmapped_sources']]
    (output/'summary.txt').write_text('\n'.join(text)+'\n',encoding='utf-8')
    print('\n'.join(text[:5]))
    if args.html:
        # llvm-cov can display exact uncovered branch/region locations. Limit
        # files to the compiler source directory; third-party code is excluded.
        files=[str(source/name) for name in summary['files']]
        run([args.cov,'show',binary,f'-instr-profile={merged}','-format=html',f'-output-dir={output/"html"}',
             '-show-branches=count','-show-line-counts-or-regions',*files])
    # Large raw/merged profiling data are not required in uploaded reports.
    merged.unlink()
    listing.unlink()


class CoverageTests(unittest.TestCase):
    def test_weighted_aggregation_and_scope(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'missing.cpp').write_text('// no mapping')
            summary=lambda a,b:{k:{'count':a,'covered':b,'percent':0} for k in METRICS}
            data={'data':[{'files':[{'filename':str(root/'a.cpp'),'summary':summary(90,45)},
                {'filename':str(root/'b.cpp'),'summary':summary(10,10)},
                {'filename':str(root.parent/'external.cpp'),'summary':summary(1000,0)}]}]}
            result=summarize(data,root)
            self.assertEqual(result['totals']['branches'],metric(55,100))
            self.assertEqual(result['unmapped_sources'],['missing.cpp'])
            self.assertEqual(set(result['files']),{'a.cpp','b.cpp'})
            self.assertIsNone(metric(0,0)['percent'])

    def test_no_silent_empty_or_invalid_counts(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            for count,covered in [(1,2),(1,0),(0,0)]:
                data={'data':[{'files':[{'filename':str(root/'a.cpp'),'summary':{k:{'count':count,'covered':covered} for k in METRICS}}]}]}
                with self.assertRaises(ValueError):
                    summarize(data,root)
            with self.assertRaises(ValueError):summarize({'data':[{'files':[]}]},root)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--binary',type=Path)
    p.add_argument('--source-root',type=Path,default=HERE.parents[1]/'src')
    p.add_argument('--profiles',type=Path,nargs='+')
    p.add_argument('--output',type=Path)
    p.add_argument('--label',default='unlabelled')
    p.add_argument('--commit',default='unrecorded')
    p.add_argument('--profdata',default='llvm-profdata')
    p.add_argument('--cov',default='llvm-cov')
    p.add_argument('--html',action='store_true')
    p.add_argument('--self-test',action='store_true')
    a=p.parse_args()
    if a.self_test:
        return int(not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(CoverageTests)).wasSuccessful())
    if not (a.binary and a.profiles and a.output):p.error('--binary, --profiles and --output required')
    try:measure(a)
    except (ValueError,KeyError,RuntimeError,OSError) as e:
        print(f'coverage collection failed: {e}',file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    sys.exit(main())
