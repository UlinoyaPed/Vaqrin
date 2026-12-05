"""Deterministic cross-product/model cases, with independent host-side oracles.

The fixture count is not the number of modeled paths. Each run must execute
all paths in the generated body at O0 and O2. Keep the inputs bounded and
reproducible; do not infer expected results from the implementation under test.
"""
from itertools import product
import random
from case_common import add, run, reject, main, unit, RESOURCE, TRACED, COUNTED, ERROR


def lines(values):
    return ''.join(f'{x}\n' for x in values)


# All 2^3 alias assignments for three parameters, over two storage slots.
# A read-only borrow is not immutable storage: it observes writes via mut.
body, expected = [], []
for a, b, c in product(range(2), repeat=3):
    body.append(f'{{ var x=2; var y=3; out(f(mut {"xy"[a]},mut {"xy"[b]},in {"xy"[c]})); out(x); out(y); }}')
    slots = [2, 3]
    slots[a] += 10
    slots[b] *= 2
    expected.extend([slots[c], *slots])
run('model.alias-three-parameter-partitions','parameters','C05 C09 MODEL.ALIAS',main('\n'.join(body),'''
func f(a:mut i32,b:mut i32,c:in i32) i32 { a+=10; b*=2; c }
'''),lines(expected))

# Alias partitions of three mutable slots also exercise overlapping borrow
# roots with different projections; each target address is evaluated once.
body, expected = [], []
for a, b, c in product(range(3), repeat=3):
    body.append(f'{{var v=[3]i32{{1,2,3}}; edit(mut v[{a}],mut v[{b}],mut v[{c}]); for n in v {{out(n);}}}}')
    slots = [1,2,3]
    slots[a] = 7
    slots[b] += slots[a]
    slots[c] -= slots[b]
    expected.extend(slots)
run('model.array-projection-alias-partitions','parameters','C05 A05 MODEL.ALIAS',main('\n'.join(body),'''
func edit(a:mut i32,b:mut i32,c:mut i32) void { a=7; b+=a; c-=b; }
'''),lines(expected))

# A source can be moved, left alive, or moved and reinitialized on each path.
# Reinitialization always uses the owner binding, never an alias. For each
# path the trace oracle is calculated from which objects actually remain.
for then, otherwise in product(('keep','move','replace','move-reinit','drop'), repeat=2):
    actions={'keep':'out(x.id+100);','move':'var y=move x; out(y.id+100);',
             'replace':'x=Resource(2); out(x.id+100);',
             'move-reinit':'{var y=move x; out(y.id+100);} x=Resource(2);',
             'drop':'drop x;'}
    traces={'keep':[101,1],'move':[101,1],'replace':[1,102,2],
            'move-reinit':[101,1,2],'drop':[1]}
    # The tested operation after merge is an ordinary scope exit, permitted
    # even when some paths have no live owner. Destruction must be conditional.
    run(f'model.flow-exit-{then}-{otherwise}','cleanup','D07 A04 MODEL.FLOW',
        main('f(true); f(false);',TRACED+f'\nfunc f(flag:bool) void {{ var x=Resource(1); if flag {{{actions[then]}}} else {{{actions[otherwise]}}} }}'),
        lines(traces[then]+traces[otherwise]))

for state,action in [('moved','var y=move x;'),('dropped','drop x;'),('uninitialized','')]:
    setup='var x:Resource;' if state=='uninitialized' else 'var x=Resource(1);'
    for op,bad,good,why in [
        ('read','var n=x.id;','var n=1;','uninitial|ended|moved|drop|alive'),
        ('borrow','ref r=x;','var n=1;','uninitial|ended|moved|drop|alive'),
        ('mut','inspect(mut x);','var n=1;','uninitial|ended|moved|drop|alive'),
        ('move','var r=move x;','var n=1;','uninitial|ended|moved|drop|alive'),
        ('raw','var p=raw x;','var n=1;','uninitial|ended|moved|drop|alive'),
        ('drop','drop x;','var n=1;','uninitial|ended|moved|drop|alive'),
    ]:
        reject(f'model.flow-{state}-{op}','ownership','S02 D07 MODEL.FLOW',RESOURCE+'''
func inspect(x:mut Resource) void {}
func f() void {
'''+setup+'\n'+action+'\n'+bad+' // BAD\n}',good,why)

# A branch join must not guess the runtime arm. The positive control
# reinitializes an owner on every path before the read. Ended is intentionally
# excluded here because it cannot be reinitialized.
for action in ('var y=move x;', 'drop x;'):
    for op in ('var n=x.id;','inspect(mut x);','ref r=x;','var y=move x;'):
        name=('move' if 'move' in action else 'drop')+'-'+op.split('=')[0].strip().replace(' ','-').replace('(','').replace(')','').replace(';','')
        reject('model.flow-join-'+name,'ownership','S02 D07 MODEL.FLOW',RESOURCE+'''
func inspect(x:mut Resource) void {}
func f(flag:bool) void {
var x=Resource(1);
if flag {'''+action+'''}
'''+op+' // BAD\n}', 'var n=1;', 'uninitial|ended|move|alive|drop|state')

# Exhaust wrapper combinations up to depth four; each state has a success
# prefix, one failure (or all success), and a unique typed route. Inner error
# and inner null remain normal values until explicitly unwrapped. Use named
# aliases, respecting the rule against adjacent wrappers in signatures.
for depth in range(1,5):
    for kinds in product('?!', repeat=depth):
        name=''.join('m' if k=='?' else 'e' for k in kinds)
        aliases=['type T0=i32;']
        for j,k in enumerate(reversed(kinds),1):
            aliases.append(f'type T{j}={k}T{j-1};')
        handler=(' orelse -1' if '?' in kinds else '')+(' catch -2' if '!' in kinds else '')
        decl=ERROR+'\n'.join(aliases)+f'\nfunc read(x: in T{depth}) i32 {{x{"".join(kinds)}{handler}}}'
        # Produce each possible first-failure layer and a successful leaf.
        def wrap(prefix, value):
            for k in reversed(prefix):
                value=('some(' if k=='?' else 'ok(')+value+')'
            return value
        inputs=[(wrap(kinds,'42'),42)]
        inputs.extend((wrap(kinds[:i],'null' if k=='?' else 'TestError.Bad'),-1 if k=='?' else -2) for i,k in enumerate(kinds))
        body='\n'.join(f'{{var v:T{depth}={v}; out(read(in v));}}' for v,_ in inputs)
        run('model.wrapper-'+name,'signals','E06 E09 MODEL.WRAPPERS',main(body,decl),lines(v for _,v in inputs))

# Evaluation short-circuit plus error/missing routing. Each operand prints a
# visit marker so an eager fallback or duplicated operand is observable.
for op in ('&&','||'):
    body, expected = [], []
    def fmt(v): return 'null' if v is None else 'some('+str(v).lower()+')'
    for a,b in product((None,False,True),repeat=2):
        body.append(f'out(if f({fmt(a)},{fmt(b)}) {{1}} else {{0}});')
        expected.append(10)
        if a is None:
            expected.extend([30,1])
        elif (op=='&&' and not a) or (op=='||' and a):
            expected.append(int(a))
        else:
            expected.append(20)
            if b is None: expected.extend([30,1])
            else: expected.append(int(b))
    run('model.short-circuit-'+('and' if op=='&&' else 'or'),'signals','E01 E02 E04 MODEL.WRAPPERS',main('\n'.join(body),f'''
func visit(n:i32,x:?bool) ?bool {{out(n);x}}
func fallback() bool {{out(30);true}}
func f(a:?bool,b:?bool) bool {{visit(10,a)? {op} visit(20,b)? orelse fallback()}}
'''),lines(expected))

# Reproducible, model-driven scalar swaps, including repeated swaps and
# self-swaps; verify all elements, not just a checksum. No random UB inputs.
rng=random.Random(20261205)
for seed in range(3):
    values=list(range(8)); body=['var a=[8]i32{0,1,2,3,4,5,6,7};']; expected=[]
    for _ in range(24):
        a,b=rng.randrange(8),rng.randrange(8)
        body.append(f'core.swap(mut a[{a}],mut a[{b}]);')
        values[a],values[b]=values[b],values[a]
        body.append('for n in a {out(n);}')
        expected.extend(values)
    run(f'model.swap-sequence-{seed}','swap','SW01 SW05 SW06 SW12 MODEL.SWAP',main('\n'.join(body)),lines(expected),imports=('core',))

# Checked arithmetic at both optimizations. Operands come from parameters;
# trap cases cannot be passed merely by a failed constant-folding diagnostic.
# Use no signed minimum printing (the trace helper negates negatives).
for typ, bits, signed in [('i8',8,True),('u8',8,False),('i16',16,True),('u16',16,False),
                         ('i32',32,True),('u32',32,False),('i64',64,True),('u64',64,False),
                         ('i128',128,True),('u128',128,False)]:
    hi=(1<<(bits-int(signed)))-1
    lo=-(1<<(bits-1)) if signed else 0
    for op,a,b in [('+',hi,1),('-',lo,1),('*',hi,2)]:
        label={'+':'add','-':'sub','*':'mul'}[op]
        # Explicitly type both operands so the test does not depend on integer
        # literal contextual narrowing or promotion. Signed minima are written
        # as -max-1 to avoid an out-of-range positive literal.
        literal=lambda n: f'(-{hi}{typ}-1{typ})' if signed and n==lo else f'{n}{typ}'
        code=main(f'var r=f({literal(a)},{literal(b)}); if r==0 {{return;}}',f'func f(a:{typ},b:{typ}) {typ} {{a{op}b}}')
        add(f'model.checked-{typ}-{label}','numeric','NUMERIC MODEL.ARITHMETIC','trap',unit(code),stdout='')
        # Wrapping counterparts have a mathematically exact oracle.
        val={'+':a+b,'-':a-b,'*':a*b}[op]%(1<<bits)
        if signed and val>hi: val-=1<<bits
        run(f'model.wrap-{typ}-{label}','numeric','NUMERIC MODEL.ARITHMETIC',main(
            f'out(if f({literal(a)},{literal(b)})=={literal(val)} {{1}}else{{0}});',f'func f(a:{typ},b:{typ}) {typ} {{a{op}%b}}'),'1\n')
