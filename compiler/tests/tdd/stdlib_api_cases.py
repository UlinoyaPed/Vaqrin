"""ADR-013 API bridge regressions and pending final API probes."""
from case_common import run, reject, main, RESOURCE

P = 'proposal'
# These bridge tests are requirements once the implementation has been verified.
# Keep them in the separately runnable proposal suite during the unverified
# migration; do not weaken any previously normative test.
run('proposal.api.vec-filled','containers','API',main(
    'var v=coll.Vec<i32>.filled(3,7)!; v[0]=2; out(i32(v.len())!); out(v[1]);',
    result='!void'),'3\n7\n',imports=('coll',),suite=P)
run('proposal.api.vec-generate','containers','API',main(
    'var v=coll.Vec<i32>.generate(3,[](i:usize) !i32 => i32(i)!+1)!; out(v[2]);',
    result='!void'),'3\n',imports=('coll',),suite=P)
run('proposal.api.vec-pointer-bridge','containers','API',main(
    'var v=coll.Vec<i32>.filled(2,8)!; *v.getPtr#(1).unwrap()=9; out(*v.getPtr(1).unwrap());',
    result='!void'),'9\n',imports=('coll',),suite=P)
run('proposal.api.bigint-conversion','numeric','API',main(
    'var a=num.BigInt.from<i64>(-123)!; out(a.to<i32>()!); '
    'var b=num.BigUint.from<u32>(123)!; out(b.to<i32>()!);',
    result='!void'),'-123\n123\n',imports=('num',),suite=P)
run('proposal.api.bigint-min','numeric','API',main(
    'var a=num.BigInt.from<i8>(-128)!; out(i32(a.to<i8>()!));',
    result='!void'),'-128\n',imports=('num',),suite=P)
run('proposal.api.bigint-overflow','numeric','API',main(
    'var a=num.BigUint.from<u32>(256)!; var r=a.to<u8>(); '
    'out(if result.isErr(r) {1} else {0});',
    result='!void'),'1\n',imports=('num','result'),suite=P)
run('proposal.api.text-utf8','programs','API',main(
    'var s="  你好😊  "; var t=text.trim(s); '
    'out(i32(text.scalarCount(t))!); out(i32(t.byteLen())!); '
    'out(if text.sliceScalars(t,1,2)! == "好" {1} else {0}); '
    'out(if result.isErr(text.sliceBytes(t,1,2)) {1} else {0});',
    result='!void'),'3\n10\n1\n1\n',imports=('text','result'),suite=P)
run('proposal.api.text-split','programs','API',main(
    'var s=text.split("a,,b,",","); for let some(x)=s.next#() {out(i32(x.byteLen())!);}',
    result='!void'),'1\n0\n1\n0\n',imports=('text',),suite=P)
run('proposal.api.text-empty-delimiter','programs','API',main(
    'var s=text.split("中😊",""); for let some(x)=s.next#() {out(i32(x.byteLen())!);}',
    result='!void'),'3\n4\n',imports=('text',),suite=P)
run('proposal.api.text-replace','programs','API',main(
    'var x=text.replace("a中","",":")!; var y=text.replaceFirst("a中","",":")!; '
    'out(if text.equal(x,":a:中:") {1} else {0}); out(if text.equal(y,":a中") {1} else {0});',
    result='!void'),'1\n1\n',imports=('text',),suite=P)
run('proposal.api.text-builder','programs','API',main(
    'var b=text.StringBuilder.withCapacity(16)!; b.appendChar#(\'中\')!; b.appendLine#("a")!; '
    'out(if text.equal(b.asStr(),"中a\\n") {1} else {0});',
    result='!void'),'1\n',imports=('text',),suite=P)
# Target-only: intentionally distinct from bridge regression cases.
run('proposal.api.vec-inferred-constructor','containers','API',main(
    'var v=coll.Vec(1,2,3)!; out(v[2]);',result='!void'),
    '3\n',imports=('coll',),suite=P)
run('proposal.api.vec-value-get','containers','API',main(
    'var v=coll.Vec<i32>.filled(2,7)!; var x:i32=v.get(0).unwrap(); out(x);',
    result='!void'),'7\n',imports=('coll',),suite=P)
reject('proposal.api.vec-no-implicit-copy','containers','API',
       RESOURCE+'\nfunc f() !void { var r=Resource(1); var v=coll.Vec(r)!; } // BAD',
       RESOURCE+'\nfunc f() !void { var r=Resource(1); var v=coll.Vec(move r)!; }',
       r'copy|movable|move|ownership',imports=('coll',),suite=P)
run('proposal.api.binary-generic','programs','API',main(
    'var b=[4]u8{0,0,0,0}; binary.write(b[:],42u32,meta.Endian.Big)!; '
    'out(i32(binary.read<u32>(b[:],meta.Endian.Big)!)!);',result='!void'),
    '42\n',imports=('binary','meta'),suite=P)
