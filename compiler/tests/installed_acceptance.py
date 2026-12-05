"""Single source of truth for required installed compiler regression suites.

The static preflight runs before LLVM is installed. Do not import the test
modules during preflight: they consume argv and depend on a built compiler.
"""
import argparse
import ast
from pathlib import Path
import subprocess
import re
import tempfile
import unittest
import sys

TESTS = Path(__file__).resolve().parent
SUITES = (
    ('acceptance.py', 'Acceptance', ('test_shipped_packages_load_together',
        'test_task_channel_single_worker', 'test_shipped_task_channel_example')),
    ('io_acceptance.py', 'IoAcceptance', ('test_task_and_io_runtimes_link_together',)),
    ('stdlib_acceptance.py', 'StandardLibraryAcceptance', ('test_https_client',)),
    ('io_v2_acceptance.py', None, ()),
    ('protocol_acceptance.py', None, ()),
)


def preflight(tests=TESTS, suites=SUITES):
    if not suites:
        raise ValueError('no installed acceptance groups')
    for filename, cls, names in suites:
        tree = ast.parse((tests / filename).read_text(encoding='utf-8'), filename=filename)
        classes = {c.name: c for c in tree.body if isinstance(c, ast.ClassDef)}
        if cls is not None and cls not in classes:
            raise ValueError(f'{filename}: missing class {cls}')
        selected = [classes[cls]] if cls is not None else classes.values()
        methods = {n.name for c in selected for n in c.body
                   if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')}
        if not methods or set(names) - methods:
            raise ValueError(f'{filename}: missing tests {sorted(set(names)-methods)}; discovered {len(methods)}')
        if cls is not None and not names:
            raise ValueError(f'{filename}: explicit class selection requires tests')
        print(f'{filename}: {len(names) if names else len(methods)} selected tests')


class PreflightTests(unittest.TestCase):
    def test_required_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'suite.py').write_text('class Cases:\n    def test_good(self): pass\n')
            preflight(root, (('suite.py', 'Cases', ('test_good',)),))
            for suite in [(('suite.py', 'Cases', ('test_missing',)),),
                          (('suite.py', 'Missing', ('test_good',)),), ()]:
                with self.assertRaises(ValueError):
                    preflight(root, suite)
            (root / 'suite.py').write_text('class Cases:\n    pass\n')
            with self.assertRaises(ValueError):
                preflight(root, (('suite.py', None, ()),))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--validate', action='store_true')
    p.add_argument('--self-test', action='store_true')
    p.add_argument('--prefix', type=Path)
    args = p.parse_args()
    if args.self_test:
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(PreflightTests))
        if not result.wasSuccessful():
            sys.exit(1)
        if not args.validate and not args.prefix:
            return
    preflight()
    if args.validate:
        return
    if args.prefix is None:
        p.error('--prefix is required for execution')
    prefix = args.prefix.resolve(strict=True)
    exe = prefix / 'bin' / ('vaqc.exe' if sys.platform == 'win32' else 'vaqc')
    if not exe.is_file() or not (prefix / 'share/vaqrin/stdlib').is_dir():
        raise ValueError(f'invalid installation prefix: {prefix}')
    for filename, cls, names in SUITES:
        result = subprocess.run([sys.executable, str(TESTS / filename), str(exe),
                                 *[f'{cls}.{n}' for n in names]], capture_output=True, text=True)
        print(result.stdout, end='')
        print(result.stderr, end='', file=sys.stderr)
        result.check_returncode()
        match = re.search(r'Ran (\d+) tests? in ', result.stderr)
        if not match or int(match.group(1)) == 0:
            raise RuntimeError(f'{filename}: no executed tests reported')
        executed = int(match.group(1))
        if names and executed != len(names):
            raise RuntimeError(f'{filename}: expected {len(names)}, got {executed}')
        skipped = re.search(r'skipped=(\d+)', result.stderr)
        if skipped and (int(skipped.group(1)) == executed or names):
            raise RuntimeError(f'{filename}: required tests skipped')
    subprocess.run([sys.executable, str(TESTS.parent / 'tools/release.py'),
                    'smoke', str(prefix)], check=True)


if __name__ == '__main__':
    main()
