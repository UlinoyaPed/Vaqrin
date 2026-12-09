"""Executable fixtures for the pinned target spec and separately labelled proposals.

A fixture declares an observable oracle, not an implementation workaround.
The negative control differs by one marked source line wherever possible.
"""
from textwrap import dedent

CASES = []
MATRIX_IDS = {f'{p}{i:02}' for p,n in [('S',9),('G',6),('C',9),('M',6),('A',6),('D',7),('E',9),('L',5),('R',5),('SW',12)] for i in range(1,n+1)}
REQUIRED_GROUPS = {'syntax','positions','parameters','generics','ownership','cleanup','signals','callable','methods','swap','numeric','control','generator','tooling','abi','packages','result-location','replace-take','containers','protocols','errors','programs'}

# Keep core tests independent of the migrating standard library. Hosted C
# putchar is the only trace dependency; library fixtures import io explicitly.
OUT = """extern \"C\" func putchar(ch: i32) i32;
func digits(n: i32) void {
    if n >= 10 { digits(n / 10); }
    unsafe { putchar(48 + n % 10); }
}
func out(n: i32) void {
    if n < 0 { unsafe { putchar(45); } digits(-n); }
    else { digits(n); }
    unsafe { putchar(10); }
}
"""
RESOURCE = '''
class Resource {
    #copy: disabled
    pub var id: i32;
    pub init(n: i32) : id(n) {}
}
'''
TRACED = RESOURCE.replace('pub init(n: i32) : id(n) {}','pub init(n: i32) : id(n) {}\n    deinit() { out(id); }')
COUNTED = '''
class Counted {
    #copy: enable
    pub var id: i32;
    pub init(n: i32) : id(n) {}
    pub copy() Self { out(100 + id); Self(id) }
    deinit() { out(id); }
}
'''
ERROR = 'error TestError { Bad }\n'


def unit(code, imports=(), trace=False):
    pkgs = list(dict.fromkeys(imports))
    return 'package main;\n' + (f'import ({", ".join(pkgs)});\n' if pkgs else '') + (OUT if trace else '') + dedent(code).strip()+'\n'


def main(body, decl='', result='void'):
    return dedent(decl)+'\nfunc main() '+result+' {\n'+dedent(body).strip()+'\n}\n'


def add(cid, group, tags, mode, source, suite='normative', **kw):
    CASES.append(dict(id=cid, group=group, tags=tags.split(), mode=mode, suite=suite, source=source, **kw))


def run(cid, group, tags, code, output='', imports=(), trace=True, suite='normative', **kw):
    add(cid,group,tags,'run',unit(code,imports,trace),suite,stdout=output,**kw)


def reject(cid, group, tags, code, replacement, reason, imports=(), trace=False, phase='semantic', suite='normative', **kw):
    src=unit(code,imports,trace)
    lines=src.splitlines(keepends=True)
    assert sum('// BAD' in line for line in lines)==1, cid
    control=''.join((replacement+'\n') if '// BAD' in line else line for line in lines)
    add(cid,group,tags,'reject',src,suite,control=control,phase=phase,diagnostic=reason,**kw)
