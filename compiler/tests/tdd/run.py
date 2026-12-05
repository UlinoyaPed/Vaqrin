#!/usr/bin/env python3
"""Data-driven target acceptance. No xfail: blocked prerequisites stay red."""
from __future__ import annotations
import argparse
import collections
import concurrent.futures
import dataclasses
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET

from cases import CASES, MATRIX_IDS, REQUIRED_GROUPS

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
OPT = ('-O0', '-O2')
MODES = {'run', 'check', 'reject', 'trap', 'format', 'ir', 'hints', 'project', 'cabi', 'callables'}


class Failure(Exception):
    pass


class Blocked(Failure):
    """A prerequisite failed; this is not a successful negative test."""


def need(condition, message):
    if not condition:
        raise Failure(message)


def path_safe(name):
    p = PurePosixPath(name)
    need(name and not p.is_absolute() and '..' not in p.parts and '\\' not in name,
         f'unsafe fixture path {name!r}')
    return p


def validate(cases, expected=MATRIX_IDS, groups=REQUIRED_GROUPS, verify_matrix=True, allow_missing_matrix=False):
    ids, covered, topics = set(), set(), set()
    for c in cases:
        cid = c['id']
        need(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]+', cid), f'invalid id {cid}')
        need(cid not in ids, f'duplicate case {cid}')
        ids.add(cid)
        need(c['suite'] in {'normative', 'proposal'}, f'{cid}: invalid suite')
        need(c['mode'] in MODES and c['source'].strip(), f'{cid}: invalid mode/source')
        need(c['tags'] and c['group'], f'{cid}: missing tags/group')
        if c['suite'] == 'normative':
            covered.update(c['tags'])
        topics.add(c['group'])
        if c['mode'] == 'reject':
            need(c['control'] and c['control'] != c['source'], f'{cid}: positive control required')
            need(c['phase'] in {'syntax', 'semantic', 'removed'}, f'{cid}: invalid phase')
            need(c['source'].count('// BAD') == 1, f'{cid}: mark exactly one bad line')
            need(c['diagnostic'], f'{cid}: diagnostic reason required')
            re.compile(c['diagnostic'], re.I)
        if c['mode'] in {'format', 'ir'}:
            need(c.get('patterns') or c.get('forbidden'), f'{cid}: missing oracle')
        if c['mode'] == 'hints':
            need(c.get('hints'), f'{cid}: missing hints')
        if c['mode'] == 'callables':
            need(c.get('contexts'), f'{cid}: missing callable context oracle')
        if c['mode'] == 'cabi':
            need(c.get('c_source'), f'{cid}: missing C consumer')
        for name in set(c.get('files', {})) | set(c.get('checks', {})):
            need(str(path_safe(name)) not in {'main.vqr', 'program', 'program.exe'}, f'{cid}: reserved path')
        for expr in c.get('patterns', []) + c.get('forbidden', []) + c.get('stdout_patterns', []):
            re.compile(expr, re.M)
        need(set(c.get('opt', OPT)) <= set(OPT) and c.get('opt', OPT), f'{cid}: invalid opt')
    need(ids and set(expected) <= covered, f'unmapped matrix IDs: {sorted(set(expected)-covered)}')
    need(set(groups) <= topics, f'unmapped groups: {sorted(set(groups)-topics)}')
    if verify_matrix:
        matrix = REPO / 'docs/v0.2.0/semantic-edge-cases.md'
        if matrix.exists():
            actual = set(re.findall(r'^\|\s+([A-Z]+\d+)\s+\|', matrix.read_text(encoding='utf-8'), re.M))
            need(actual == set(expected), f'matrix changed: add/review tests for {sorted(actual^set(expected))}')
        elif allow_missing_matrix:
            print('WARNING: source matrix absent; checked pinned ID list only', file=sys.stderr)
        else:
            raise Failure(f'missing normative matrix: {matrix}')
    return covered


def invoke(argv, cwd, timeout=40, stdin=''):
    argv = list(map(str, argv))
    try:
        r = subprocess.run(argv, cwd=cwd, input=stdin.encode(), capture_output=True,
                           timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Failure(f'cannot complete {argv}: {e}') from e
    return r.returncode, r.stdout.decode('utf-8', 'replace'), r.stderr.decode('utf-8', 'replace')


def ok(result, what):
    code, out, err = result
    need(code == 0, f'{what}: exit {code}\n{out}\n{err}')
    return out


def assert_reject(result, path, line, pattern):
    code, out, err = result
    need(code > 0, f'expected diagnosed rejection, exit={code}\n{out}\n{err}')
    for text in err.splitlines():
        try:
            d = json.loads(text)
        except ValueError:
            continue
        if isinstance(d, dict) and str(d.get('code', '')).startswith('E'):
            break
    else:
        raise Failure(f'no structured diagnostic (crash/link error is not a pass):\n{err}')
    need(Path(d.get('path', '')).resolve() == path.resolve(), f'wrong diagnostic file: {d}')
    start = d.get('range', {}).get('start', {}).get('line', -1)
    end = d.get('range', {}).get('end', {}).get('line', start)
    need(start <= line-1 <= end, f'expected diagnostic on line {line}, got {d}')
    need(re.search(pattern, str(d.get('message', ''))+' '+str(d.get('code', '')), re.I),
         f'wrong diagnostic reason: expected {pattern!r}, got {d}')


def write(root, name, contents):
    p = root / path_safe(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(contents, dict):
        need(set(contents)=={'hex'}, f'invalid binary fixture {name}')
        p.write_bytes(bytes.fromhex(contents['hex']))
    else:
        p.write_text(contents, encoding='utf-8')
    return p


def patterns(c, text):
    for pat in c.get('patterns', []):
        need(re.search(pat, text, re.M), f'missing pattern {pat!r}\n{text[:4000]}')
    for pat in c.get('forbidden', []):
        need(not re.search(pat, text, re.M), f'forbidden pattern {pat!r}\n{text[:4000]}')


def exercise(c, compiler, root):
    path = write(root, 'main.vqr', c['source'])
    for name, content in c.get('files', {}).items():
        write(root, name, content)
    timeout = c.get('timeout', 40)
    def call(*args):
        return invoke([compiler, *args], root, timeout)
    def check(syntax=False):
        return call('check', *(['--syntax-only'] if syntax else []), '--diagnostics=json', path)
    mode = c['mode']
    if mode == 'reject':
        # Same file for both variants; sibling controls must not join package.
        path.write_text(c['control'], encoding='utf-8')
        try:
            ok(check(), 'positive control')
        except Failure as e:
            raise Blocked(str(e)) from e
        path.write_text(c['source'], encoding='utf-8')
        if c['phase'] == 'semantic':
            try:
                ok(check(True), 'negative syntax prerequisite')
            except Failure as e:
                raise Blocked(str(e)) from e
        line = next(i for i, s in enumerate(c['source'].splitlines(), 1) if '// BAD' in s)
        assert_reject(check(c['phase'] == 'syntax'), path, line, c['diagnostic'])
        return
    if mode != 'project':
        ok(check(), 'type check')
    if mode == 'check':
        return
    if mode == 'hints':
        hints = json.loads(ok(call('check', '--editor-hints', path), 'editor hints'))
        if 'hint_types' in c:
            need([e.get('type') for e in hints] == c['hint_types'], f'unexpected hint types: {hints}')
        for hint in c['hints']:
            need(any(all(e.get(k) == v for k, v in hint.items()) for e in hints), f'missing hint {hint}: {hints}')
        return
    if mode == 'callables':
        contexts = json.loads(ok(call('check', '--editor-callables', path), 'callable contexts'))
        for expected in c['contexts']:
            need(any(e.get('selected') and all(e.get(k)==v for k,v in expected.items()) for e in contexts),
                 f'missing selected callable contract {expected}: {contexts}')
        return
    if mode == 'format':
        formatted = ok(call('fmt', path), 'format')
        patterns(c, formatted)
        path.write_text(formatted, encoding='utf-8')
        ok(call('fmt', '--check', path), 'format check')
        need(ok(call('fmt', path), 'second format') == formatted, 'not idempotent')
        ok(check(), 'formatted source type check')
    for opt in c.get('opt', OPT):
        if mode == 'ir':
            output = root / 'module.ll'
            ok(call(opt, '--emit=llvm-ir', path, '-o', output), f'IR {opt}')
            ir = output.read_text(encoding='utf-8')
            if c.get('ir_select'):
                ir = '\n'.join(s for s in ir.splitlines() if re.search(c['ir_select'], s))
                need(ir, 'missing target IR signature')
            patterns(c, ir)
            continue
        if mode == 'cabi':
            obj, exe = root / 'module.o', root / 'consumer'
            consumer = write(root, 'consumer.c', c['c_source'])
            ok(call(opt, '--emit=obj', path, '-o', obj), f'C ABI {opt}')
            ok(invoke([os.environ.get('CC', 'cc'), consumer, obj, '-o', exe], root, timeout), 'C link')
            ok(invoke([exe], root, timeout), 'independent C consumer')
            continue
        # Re-create input and discard output before the second optimization level.
        for name, content in c.get('files', {}).items():
            write(root, name, content)
        for name in c.get('checks', {}):
            if name not in c.get('files', {}):
                (root / path_safe(name)).unlink(missing_ok=True)
        exe = root / ('program.exe' if os.name == 'nt' else 'program')
        exe.unlink(missing_ok=True)
        args = [opt, root if mode == 'project' else path, '-o', exe]
        if c.get('entry'):
            args.extend(['--entry', c['entry']])
        ok(call(*args), f'build {opt}')
        need(exe.is_file(), 'compiler did not produce executable')
        code, out, err = invoke([exe, *c.get('args', [])], root, timeout, c.get('stdin', ''))
        if mode == 'trap':
            # POSIX: distinguish an actual compiled program trap from compile failure.
            need(code in {-4, -5, -6, -8}, f'expected trap signal, got {code}\n{err}')
        else:
            need(code == c.get('exit', 0), f'{opt}: exit={code}\n{out}\n{err}')
        if 'stdout_patterns' in c:
            for pat in c['stdout_patterns']:
                need(re.search(pat, out, re.M), f'{opt}: missing stdout pattern {pat!r}: {out!r}')
        else:
            need(out == c.get('stdout', ''), f'{opt}: expected {c.get("stdout", "")!r}, got {out!r}')
        for name, expected in c.get('checks', {}).items():
            p = root / path_safe(name)
            need(p.is_file() and p.read_text(encoding='utf-8') == expected, f'file oracle failed: {name}')


@dataclasses.dataclass
class Result:
    id: str
    suite: str
    group: str
    tags: list
    status: str
    seconds: float
    detail: str = ''


def one(c, compiler):
    start = time.monotonic()
    status, detail = 'PASS', ''
    try:
        with tempfile.TemporaryDirectory(prefix='vqr-tdd-') as temp:
            exercise(c, compiler, Path(temp))
    except Blocked as e:
        status, detail = 'BLOCKED', str(e)
    except Failure as e:
        status, detail = 'FAIL', str(e)
    except Exception as e:
        status, detail = 'ERROR', f'{type(e).__name__}: {e}'
    return Result(c['id'], c['suite'], c['group'], c['tags'], status, time.monotonic()-start, detail)


def report(results, output, meta):
    output.mkdir(parents=True, exist_ok=True)
    counts = dict(collections.Counter(r.status for r in results))
    (output/'results.json').write_text(json.dumps({'metadata': meta, 'counts': counts,
        'cases': [dataclasses.asdict(r) for r in results]}, ensure_ascii=False, indent=2)+'\n')
    xml = ET.Element('testsuite', name='vaqrin-v020-tdd', tests=str(len(results)),
        failures=str(counts.get('FAIL', 0)), errors=str(counts.get('ERROR', 0)+counts.get('BLOCKED', 0)), skipped='0')
    for r in results:
        case = ET.SubElement(xml, 'testcase', classname=r.suite+'.'+r.group, name=r.id, time=f'{r.seconds:.3f}')
        if r.status != 'PASS':
            ET.SubElement(case, 'failure' if r.status=='FAIL' else 'error', type=r.status,
                          message=(r.detail.splitlines() or [r.status])[0][:500]).text = r.detail
    ET.ElementTree(xml).write(output/'junit.xml', encoding='utf-8', xml_declaration=True)
    print(f'Totals: {counts}; report: {output}')
    return all(r.status == 'PASS' for r in results)


class HarnessTests(unittest.TestCase):
    def test_negative_oracle(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t)/'main.vqr'
            d = {'code':'E230','message':'owner moved','path':str(path),'range':{'start':{'line':2},'end':{'line':2}}}
            r = (1, '', json.dumps(d))
            assert_reject(r, path, 3, 'moved')
            for result, file, line, pat in [(r,path,2,'moved'),(r,path,3,'copy'),(r,path.parent/'wrong',3,'moved'),
                                            ((-11,'',r[2]),path,3,'moved'),((1,'','link error'),path,3,'moved')]:
                with self.assertRaises(Failure):
                    assert_reject(result,file,line,pat)

    def test_discovery(self):
        c = {'id':'x-1','suite':'normative','group':'test','tags':['S01'],'mode':'check','source':'func f() void {}'}
        validate([c], {'S01'}, {'test'}, False)
        for cases, ids in [([c,c],{'S01'}),([c],{'S02'}),([],set())]:
            with self.assertRaises(Failure):
                validate(cases, ids, set(), False)
        with self.assertRaises(Failure):
            validate([dict(c,mode='reject',control='',phase='semantic',diagnostic='move')], set(),set(),False)

    def test_blocked_is_red(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t)
            self.assertFalse(report([Result('case','normative','test',['S01'],'BLOCKED',0,'bad control')],out,{}))
            root = ET.parse(out/'junit.xml').getroot()
            self.assertEqual(root.attrib['errors'],'1')
            self.assertEqual(root.attrib['skipped'],'0')

    def test_paths(self):
        for p in ['../escape','/absolute','a/../../escape','a\\b']:
            with self.assertRaises(Failure):
                path_safe(p)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--compiler', type=Path)
    p.add_argument('--suite', choices=['all','normative','proposal'], default='normative')
    p.add_argument('--filter', default='.')
    p.add_argument('--jobs', type=int, default=1)
    p.add_argument('--output', type=Path, default=Path('tdd-results'))
    p.add_argument('--validate', action='store_true')
    p.add_argument('--self-test', action='store_true')
    p.add_argument('--allow-missing-matrix', action='store_true', help='only for metadata-only local snapshots')
    p.add_argument('--list', action='store_true')
    a = p.parse_args()
    try:
        validate(CASES, allow_missing_matrix=a.allow_missing_matrix)
        print(f'Manifest: {len(CASES)} cases; {len(MATRIX_IDS)} pinned semantic IDs mapped')
        if a.self_test and not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(HarnessTests)).wasSuccessful():
            return 1
        selected = [c for c in CASES if (a.suite=='all' or a.suite==c['suite']) and re.search(a.filter,c['id']+' '+c['group']+' '+' '.join(c['tags']))]
        need(selected,'selection discovered zero cases')
        if a.list:
            for c in selected:
                print(c['id'],c['suite'],c['mode'],c['group'],','.join(c['tags']))
        if a.validate or a.list or (a.self_test and not a.compiler):
            return 0
        need(a.compiler and a.compiler.resolve().is_file() and a.jobs>0,'valid --compiler and positive --jobs required')
        compiler = a.compiler.resolve()
        version = ok(invoke([compiler,'--version'],Path.cwd(),20),'compiler version').strip()
        with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as pool:
            futures = [pool.submit(one,c,compiler) for c in selected]
            results = []
            for f in concurrent.futures.as_completed(futures):
                r=f.result();results.append(r)
                print(f'{r.status:7} {r.id} ({r.seconds:.2f}s)',flush=True)
                if r.detail:
                    print(r.detail[:2000],flush=True)
        results.sort(key=lambda r:r.id)
        return 0 if report(results,a.output.resolve(),{'compiler':str(compiler),'version':version,
            'git_commit':os.environ.get('GITHUB_SHA','local/unrecorded'),'suite':a.suite,'filter':a.filter,'optimizations':list(OPT)}) else 1
    except (Failure, ValueError, OSError) as e:
        print(f'TDD infrastructure error: {e}',file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
