#!/usr/bin/env python3
"""Data-driven target acceptance. No xfail: blocked prerequisites stay red."""
from __future__ import annotations
import argparse
import collections
import concurrent.futures
import dataclasses
import json
import io
import os
from pathlib import Path, PurePosixPath
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from cases import CASES, MATRIX_IDS, REQUIRED_GROUPS

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
OPT = ('-O0', '-O2')
MODES = {'run', 'check', 'reject', 'trap', 'format', 'ir', 'hints', 'project', 'cabi', 'callables', 'lsp', 'cache'}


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
        if c['mode'] in {'run','trap','format','project'}:
            need('stdout' in c or c.get('stdout_patterns'), f'{cid}: explicit runtime oracle required')
        if c['mode'] == 'lsp':
            need(c.get('lsp_buffers') and all('text' in b and 'diagnostics' in b for b in c['lsp_buffers']),
                 f'{cid}: missing LSP buffers/oracles')
        if c['mode'] == 'cache':
            need(c.get('cache_source') and c.get('cache_edit') and c.get('cache_invalid') and
                 'edited_exit' in c, f'{cid}: missing cache transition oracle')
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


def invoke(argv, cwd, timeout=40, stdin='', env=None):
    argv = list(map(str, argv))
    try:
        r = subprocess.run(argv, cwd=cwd, input=stdin.encode(), capture_output=True,
                           timeout=timeout, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Failure(f'cannot complete {argv}: {e}') from e
    return r.returncode, r.stdout.decode('utf-8', 'replace'), r.stderr.decode('utf-8', 'replace')


def ok(result, what):
    code, out, err = result
    need(code == 0, f'{what}: exit {code}\n{out}\n{err}')
    return out


def assert_reject(result, path, line, pattern, expected_code=None, column_span=None):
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
    if expected_code is not None:
        need(d.get('code') == expected_code, f'expected diagnostic code {expected_code}, got {d}')
    if column_span is not None:
        where = d['range']
        actual_columns = [where.get('start', {}).get('character'), where.get('end', {}).get('character')]
        need(start == end == line-1 and actual_columns == column_span,
             f'expected exact diagnostic range on line {line} at {column_span}, got {d}')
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


def lsp_message(method, params, identifier=None):
    msg={'jsonrpc':'2.0','method':method,'params':params}
    if identifier is not None: msg['id']=identifier
    body=json.dumps(msg,ensure_ascii=False).encode('utf-8')
    return b'Content-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body


def lsp_packet(stream):
    header = stream.readline()
    if not header:
        return None
    need(header.lower().startswith(b'content-length:'), f'invalid LSP header: {header!r}')
    length = int(header.split(b':', 1)[1])
    need(length > 0, 'invalid LSP length')
    need(stream.readline() == b'\r\n', 'missing LSP header separator')
    body = stream.read(length)
    need(len(body) == length, 'truncated LSP message')
    return json.loads(body)


def lsp_parse(data):
    stream = io.BytesIO(data)
    return list(iter(lambda: lsp_packet(stream), None))


def exercise_lsp(c, compiler, root, path, timeout):
    uri = path.as_uri()
    server = REPO / 'editors/zed/src/server.py'
    need(server.is_file(), 'missing LSP server in full repository')
    requests = []
    replies = {}
    identifier = 1
    deadline = time.monotonic() + timeout
    messages = queue.Queue()

    def next_match(predicate, description):
        while True:
            try:
                item = messages.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty as err:
                raise Failure(f'LSP timed out waiting for {description}') from err
            if isinstance(item, Exception):
                raise Failure(f'LSP framing failed: {item}') from item
            need(item is not None, f'LSP ended before {description}')
            if predicate(item):
                return item

    with tempfile.TemporaryFile() as stderr, subprocess.Popen(
            [sys.executable, str(server), str(root)], cwd=root, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=stderr, env={**os.environ, 'VAQC': str(compiler)}) as proc:
        def read_messages():
            try:
                while (item := lsp_packet(proc.stdout)) is not None:
                    messages.put(item)
            except Exception as err:
                messages.put(err)
            finally:
                messages.put(None)

        def send(method, params, rid=None):
            proc.stdin.write(lsp_message(method, params, rid))
            proc.stdin.flush()

        reader = threading.Thread(target=read_messages, daemon=True)
        reader.start()
        try:
            send('initialize', {'capabilities': {'textDocument': {
                'completion': {'completionItem': {'snippetSupport': True}}}}}, 0)
            init = next_match(lambda m: m.get('id') == 0, 'initialize reply')
            need(init.get('result', {}).get('capabilities', {}).get('positionEncoding') == 'utf-16',
                 'wrong LSP position encoding')
            send('initialized', {})
            for version, buffer in enumerate(c['lsp_buffers'], 1):
                doc = {'uri': uri, 'version': version}
                if version == 1:
                    send('textDocument/didOpen', {'textDocument': {
                        **doc, 'languageId': 'vaqrin', 'text': buffer['text']}})
                else:
                    send('textDocument/didChange', {'textDocument': doc,
                         'contentChanges': [{'text': buffer['text']}]})
                # The server debounces and cancels diagnostics when another
                # edit arrives; wait for this exact version before advancing.
                publication = next_match(lambda m: m.get('method') == 'textDocument/publishDiagnostics'
                    and m.get('params', {}).get('uri') == uri
                    and m['params'].get('version') == version, f'diagnostics for version {version}')
                diag = publication['params']['diagnostics']
                if buffer['diagnostics'] == 'clean':
                    need(not diag, f'version {version} unexpectedly invalid: {diag}')
                else:
                    need(any(re.search(buffer['diagnostics'], str(d.get('message', '')), re.I) for d in diag),
                         f'version {version}: wrong diagnostic {diag}')
                for req in buffer.get('requests', []):
                    text = buffer['text']
                    marker = req['at']
                    need(text.count(marker) == 1, f'ambiguous LSP marker: {marker}')
                    before = text[:text.index(marker) + req.get('offset', 0)]
                    pos = {'line': before.count('\n'),
                           'character': len(before.rsplit('\n', 1)[-1].encode('utf-16-le')) // 2}
                    send('textDocument/' + req['method'], {'textDocument': {'uri': uri}, 'position': pos}, identifier)
                    replies[identifier] = next_match(lambda m: m.get('id') == identifier,
                                                       f'{req["method"]} reply')
                    requests.append((identifier, req))
                    identifier += 1
            send('shutdown', {}, identifier)
            next_match(lambda m: m.get('id') == identifier, 'shutdown reply')
            send('exit', {})
            proc.stdin.close()
            proc.wait(timeout=max(0.1, deadline - time.monotonic()))
            stderr.seek(0)
            need(proc.returncode == 0, f'LSP server exit {proc.returncode}: {stderr.read().decode(errors="replace")}')
        except (OSError, subprocess.TimeoutExpired) as err:
            raise Failure(f'LSP transport failed: {err}') from err
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            reader.join(timeout=1)
    for rid,req in requests:
        reply=replies.get(rid,{})
        need('result' in reply and 'error' not in reply, f'failed LSP {req["method"]}: {reply}')
        result=reply['result']
        if 'item' in req:
            items=result.get('items',[]) if isinstance(result,dict) else result
            need(isinstance(items,list),f'not completion items: {result}')
            need(any(all(re.search(pat,str(item.get(k,''))) for k,pat in req['item'].items()) for item in items),
                 f'missing completion contract {req["item"]}: {items}')
        for pat in req.get('patterns',[]):
            need(re.search(pat,json.dumps(result,ensure_ascii=False),re.I),f'missing LSP result {pat}: {result}')
    need(path.read_text(encoding='utf-8')==c['source'],'LSP changed on-disk file')


def exercise_cache(c, compiler, root, timeout):
    for opt in c.get('opt',OPT):
        work=root/opt[1:];work.mkdir()
        source=write(work,'main.vqr',c['source'])
        package=write(work,'stdlib/fixture/body.vqr',c['cache_source'])
        cache=work/'ast'
        env={**os.environ,'VAQRIN_AST_CACHE':str(cache),'VAQRIN_STDLIB_DIR':str(work/'stdlib'),
             'VAQRIN_RUNTIME_DIR':str(REPO/'compiler/runtime')}
        exe=work/'program'
        def build(expected):
            exe.unlink(missing_ok=True)
            ok(invoke([compiler,opt,source,'-o',exe],work,timeout,env=env),f'cache build {opt}')
            code,out,err=invoke([exe],work,timeout)
            need(code==expected,f'cache executable expected exit {expected}, got {code}: {out} {err}')
        build(c.get('exit',0))
        entries=list(cache.glob('*.ast'));need(len(entries)==1,f'expected one AST cache record, got {entries}')
        entry=entries[0]; signature=(entry.stat().st_ino,entry.stat().st_mtime_ns)
        build(c.get('exit',0))
        need(signature==(entry.stat().st_ino,entry.stat().st_mtime_ns),'warm AST cache not reused')
        entry.write_bytes(b'corrupt syntax record')
        build(c.get('exit',0));need(entry.stat().st_size>64,'corrupt AST record not replaced')
        package.write_text(c['cache_edit'],encoding='utf-8');build(c['edited_exit'])
        package.write_text(c['cache_invalid'],encoding='utf-8')
        result=invoke([compiler,'check','--diagnostics=json',source],work,timeout,env=env)
        # Must reject the newly edited obsolete syntax, not reuse warm code.
        badline=next(i for i,line in enumerate(c['cache_invalid'].splitlines(),1) if '// BAD' in line)
        assert_reject(result,package,badline,c['diagnostic'])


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
    if mode == 'lsp':
        exercise_lsp(c, compiler, root, path, timeout)
        return
    if mode == 'cache':
        exercise_cache(c, compiler, root, timeout)
        return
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
        assert_reject(check(c['phase'] == 'syntax'), path, line, c['diagnostic'],
                      c.get('diagnostic_code'), c.get('diagnostic_columns'))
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
    # Each optimization uses a new directory and its own pristine input
    # files. Even undeclared side effects cannot leak across runs.
    source_text = path.read_text(encoding='utf-8')
    for opt in c.get('opt', OPT):
        work=root/opt[1:];work.mkdir()
        local=write(work,'main.vqr',source_text)
        for name, contents in c.get('files', {}).items(): write(work,name,contents)
        def build(*args): return invoke([compiler,*args],work,timeout)
        if mode == 'ir':
            output = work / 'module.ll'
            ok(build(opt, '--emit=llvm-ir', local, '-o', output), f'IR {opt}')
            ir = output.read_text(encoding='utf-8')
            if c.get('ir_select'):
                ir = '\n'.join(s for s in ir.splitlines() if re.search(c['ir_select'], s))
                need(ir, 'missing target IR signature')
            patterns(c, ir)
            continue
        if mode == 'cabi':
            obj, exe = work / 'module.o', work / 'consumer'
            consumer = write(work, 'consumer.c', c['c_source'])
            ok(build(opt, '--emit=obj', local, '-o', obj), f'C ABI {opt}')
            ok(invoke([os.environ.get('CC', 'cc'), consumer, obj, '-o', exe], work, timeout), 'C link')
            ok(invoke([exe], work, timeout), 'independent C consumer')
            continue
        exe = work / ('program.exe' if os.name == 'nt' else 'program')
        args = [opt, work if mode == 'project' else local, '-o', exe]
        if c.get('entry'):
            args.extend(['--entry', c['entry']])
        ok(build(*args), f'build {opt}')
        need(exe.is_file(), 'compiler did not produce executable')
        code, out, err = invoke([exe, *c.get('args', [])], work, timeout, c.get('stdin', ''))
        if mode == 'trap':
            need(code in {-4, -5, -6, -8}, f'expected trap signal, got {code}\n{err}')
        else:
            need(code == c.get('exit', 0), f'{opt}: exit={code}\n{out}\n{err}')
        if 'stdout_patterns' in c:
            for pat in c['stdout_patterns']:
                need(re.search(pat, out, re.M), f'{opt}: missing stdout pattern {pat!r}: {out!r}')
        else:
            need(out == c.get('stdout', ''), f'{opt}: expected {c.get("stdout", "")!r}, got {out!r}')
        for name, expected in c.get('checks', {}).items():
            p = work / path_safe(name)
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


def one(c, compiler, failure_dir=None):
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
    if status != 'PASS' and failure_dir is not None:
        fixture=failure_dir/c['id'];fixture.mkdir(parents=True,exist_ok=True)
        write(fixture,'case.json',json.dumps(c,ensure_ascii=False,indent=2)+'\n')
        write(fixture,'source.vqr',c['source'])
        if 'control' in c: write(fixture,'control.vqr',c['control'])
        write(fixture,'failure.txt',detail+'\n')
    return Result(c['id'], c['suite'], c['group'], c['tags'], status, time.monotonic()-start, detail)


def traceability(results, cases=CASES):
    statuses={r.id:r.status for r in results}
    data={}
    for suite in ('normative','proposal'):
        entries=[c for c in cases if c['suite']==suite]
        tags=sorted({t for c in entries for t in c['tags']})
        def stats(items):
            counts=collections.Counter(statuses.get(c['id'],'NOT_RUN') for c in items)
            return {'planned':len(items),'executed':len(items)-counts['NOT_RUN'],
                    'counts':dict(counts),'all_passed':bool(items) and counts['PASS']==len(items),
                    'missing_or_red':[c['id'] for c in items if statuses.get(c['id'])!='PASS']}
        data[suite]={'total':stats(entries),'tags':{t:stats([c for c in entries if t in c['tags']]) for t in tags},
                     'groups':{g:stats([c for c in entries if c['group']==g]) for g in sorted({c['group'] for c in entries})}}
    return data


def report(results, output, meta):
    output.mkdir(parents=True, exist_ok=True)
    counts = dict(collections.Counter(r.status for r in results))
    (output/'results.json').write_text(json.dumps({'metadata': meta, 'counts': counts,
        'cases': [dataclasses.asdict(r) for r in results]}, ensure_ascii=False, indent=2)+'\n')
    (output/'traceability.json').write_text(json.dumps(traceability(results),ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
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


def select_cases(cases, suite, pattern):
    regex = re.compile(pattern)
    return [c for c in cases if (suite == 'all' or suite == c['suite'])
            and (regex.search(c['id']) or regex.search(' '.join([c['id'], c['group'], *c['tags']])))]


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

    def test_filter_can_replay_an_exact_case_id(self):
        first = {'id':'S03', 'group':'positions', 'tags':['ownership'], 'suite':'normative'}
        second = dict(first, id='S03-other')
        proposal = dict(first, id='P03', suite='proposal')
        cases = [first, second, proposal]
        checks = [
            ('normative', '^S03$', [first]),
            ('normative', 'positions', [first, second]),
            ('normative', 'S03 positions ownership', [first]),
            ('proposal', '^P03$', [proposal]),
            ('proposal', '^S03$', []),
        ]
        for suite, pattern, expected in checks:
            with self.subTest(suite=suite, pattern=pattern):
                self.assertEqual(select_cases(cases, suite, pattern), expected)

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

    def test_lsp_framing_and_unicode(self):
        data=lsp_message('test',{'text':'\u6c34\U0001f4da'},1)
        self.assertEqual(lsp_parse(data)[0]['params']['text'],'\u6c34\U0001f4da')
        with self.assertRaises(Failure): lsp_parse(data[:-1])

    def test_lsp_waits_for_each_debounced_document(self):
        # A later edit or shutdown cancels a pending diagnostics publication,
        # as it does in the actual server.
        server = r'''
import json
import sys
import threading
timer = None
def send(**fields):
    body = json.dumps(fields).encode()
    sys.stdout.buffer.write(f'Content-Length: {len(body)}\r\n\r\n'.encode() + body)
    sys.stdout.buffer.flush()
while header := sys.stdin.buffer.readline():
    length = int(header.split(b':', 1)[1])
    sys.stdin.buffer.readline()
    request = json.loads(sys.stdin.buffer.read(length))
    method = request['method']
    if method == 'initialize':
        send(id=request['id'], result={'capabilities': {'positionEncoding':'utf-16'}})
    elif method in ('textDocument/didOpen','textDocument/didChange'):
        if timer is not None: timer.cancel()
        doc = request['params']['textDocument']
        timer = threading.Timer(0.05, send, kwargs={
            'method':'textDocument/publishDiagnostics',
            'params':{'uri':doc['uri'],'version':doc['version'],'diagnostics':[]}})
        timer.start()
    elif method == 'shutdown':
        if timer is not None: timer.cancel()
        send(id=request['id'], result=None)
    elif method == 'exit':
        break
'''
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write(root, 'editors/zed/src/server.py', server)
            path = write(root, 'main.vqr', 'original')
            case = {'source':'original', 'lsp_buffers':[
                {'text':'first', 'diagnostics':'clean'}, {'text':'second', 'diagnostics':'clean'}]}
            with patch(__name__+'.REPO', root):
                exercise_lsp(case, Path('/fake/vaqc'), root, path, 5)

    def test_partial_selection_is_not_full_coverage(self):
        cs=[dict(id='a',suite='normative',group='test',tags=['S01']),
            dict(id='b',suite='normative',group='test',tags=['S01'])]
        result=traceability([Result('a','normative','test',['S01'],'PASS',0)],cs)['normative']['tags']['S01']
        self.assertEqual(result['counts'],{'PASS':1,'NOT_RUN':1})
        self.assertFalse(result['all_passed'])

    def test_failing_control_stays_blocked_and_replayable(self):
        c={'id':'control-test','suite':'normative','group':'test','tags':['S01'],'mode':'reject',
           'source':'func f() void {bad();} // BAD','control':'func f() void {}','phase':'semantic','diagnostic':'bad'}
        with tempfile.TemporaryDirectory() as t:
            with patch(__name__+'.invoke',return_value=(1,'','unrecognized control syntax')):
                result=one(c,Path('/fake/vaqc'),Path(t))
            self.assertEqual(result.status,'BLOCKED')
            fixture=Path(t)/c['id']
            self.assertEqual(json.loads((fixture/'case.json').read_text()),c)
            self.assertEqual((fixture/'control.vqr').read_text(),c['control'])

    def test_optimization_runs_are_isolated(self):
        dirs=[]
        compiler=Path('/fake/vaqc')
        c={'id':'isolation-test','suite':'normative','group':'test','tags':['S01'],'mode':'run',
           'source':'func main() void {}','stdout':'ok\n','files':{'input.txt':'original'}}
        def fake(argv,cwd,timeout=40,stdin='',env=None):
            if argv[0]==compiler:
                if argv[1]=='check': return 0,'',''
                Path(argv[-1]).write_text('fake executable')
                return 0,'',''
            dirs.append(cwd)
            self.assertEqual((cwd/'input.txt').read_text(),'original')
            self.assertFalse((cwd/'undeclared-output').exists())
            (cwd/'undeclared-output').write_text('generated')
            (cwd/'input.txt').write_text('changed')
            return 0,'ok\n',''
        with patch(__name__+'.invoke',side_effect=fake):
            result=one(c,compiler)
        self.assertEqual(result.status,'PASS',result.detail)
        self.assertEqual(len(set(dirs)),2)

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
        selected = select_cases(CASES, a.suite, a.filter)
        need(selected,'selection discovered zero cases')
        if a.list:
            for c in selected:
                print(c['id'],c['suite'],c['mode'],c['group'],','.join(c['tags']))
        if a.validate or a.list or (a.self_test and not a.compiler):
            return 0
        need(a.compiler and a.compiler.resolve().is_file() and a.jobs>0,'valid --compiler and positive --jobs required')
        compiler = a.compiler.resolve()
        failure_root=a.output.resolve()/'failures'
        failure_root.mkdir(parents=True,exist_ok=True)
        # Do not delete earlier reports or replay files in an existing output.
        failure_dir=Path(tempfile.mkdtemp(prefix='run-',dir=failure_root))
        version = ok(invoke([compiler,'--version'],Path.cwd(),20),'compiler version').strip()
        with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as pool:
            futures = [pool.submit(one,c,compiler,failure_dir) for c in selected]
            results = []
            for f in concurrent.futures.as_completed(futures):
                r=f.result();results.append(r)
                print(f'{r.status:7} {r.id} ({r.seconds:.2f}s)',flush=True)
                if r.detail:
                    print(r.detail[:2000],flush=True)
        results.sort(key=lambda r:r.id)
        return 0 if report(results,a.output.resolve(),{'compiler':str(compiler),'version':version,
            'git_commit':os.environ.get('GITHUB_SHA','local/unrecorded'),'suite':a.suite,'filter':a.filter,'optimizations':list(OPT),
            'replay_directory':str(failure_dir)}) else 1
    except (Failure, ValueError, OSError) as e:
        print(f'TDD infrastructure error: {e}',file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
