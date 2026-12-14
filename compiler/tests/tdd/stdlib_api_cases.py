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

run('proposal.api.binary-generic-legacy-control','programs','API', main('''
    var b=[5]u8{9,9,9,9,9};
    binary.writeU32(b[:],0x12345678u32,binary.Endian.Big)!;
    out(i32(b[0])); out(i32(b[3])); out(i32(b[4]));
    out(if binary.readU32(b[:],binary.Endian.Big)! == 0x12345678u32 {1} else {0});
    ''', result='!void'), '18\n120\n9\n1\n', imports=('binary',),suite=P)

run('proposal.api.binary-generic-wide-and-signed','programs','API', main('''
    var signedBytes:[3]u8=binary.toBytes(i24(-65537),meta.Endian.Big)!;
    for byte in signedBytes {out(i32(byte));}
    out(i32(binary.read<i24>(signedBytes[:],meta.Endian.Big)!));
    var wide=0x112233445566778899aabbccddeeff00u128;
    var bytes:[16]u8=binary.toBytes(wide,meta.Endian.Little)!;
    out(i32(bytes[0])); out(i32(bytes[15]));
    out(if binary.read<u128>(bytes[:],meta.Endian.Little)! == wide {1} else {0});
    var min=bitCast<i128>(1u128 << 127);
    var signedWide:[16]u8=binary.toBytes(min,meta.Endian.Big)!;
    out(i32(signedWide[0])); out(i32(signedWide[15]));
    out(if binary.read<i128>(signedWide[:],meta.Endian.Big)! == min {1} else {0});
    ''', result='!void'), '254\n255\n255\n-65537\n0\n17\n1\n128\n0\n1\n',
    imports=('binary','meta'),suite=P)

run('proposal.api.binary-generic-cursor-float-bits','programs','API', main('''
    var bytes=mem.zeroedBytes<13>();
    var w=binary.Writer(bytes[:],meta.Endian.Big);
    var nan32=bitCast<f32>(0x7fc01234u32);
    var negativeZero=bitCast<f64>(0x8000000000000000u64);
    w.write#(nan32)!;
    w.write#(negativeZero)!;
    w.write#(0xffu8)!;
    out(i32(w.position())!);
    out(i32(w.written()[0])); out(i32(w.written()[4]));
    var r=binary.Reader(w.written(),meta.Endian.Big);
    out(if bitCast<u32>(r.read#<f32>()!)==0x7fc01234u32 {1} else {0});
    out(if bitCast<u64>(r.read#<f64>()!)==0x8000000000000000u64 {1} else {0});
    out(i32(r.read#<u8>()!)); out(i32(r.position())!);
    ''', result='!void'), '13\n127\n128\n1\n1\n255\n13\n',
    imports=('binary','meta','mem'),suite=P)

run('proposal.api.binary-generic-cursor-failure-is-atomic','programs','API', main('''
    var bytes=[4]u8{7,8,9,10};
    var w=binary.Writer(bytes[:],meta.Endian.Little);
    w.write#(0x55u8)!;
    var tooBig=w.write#(0x12345678u32);
    out(if result.errorOf(tooBig).unwrap()==binary.BinaryError.EndOfBuffer {1} else {0});
    out(i32(w.position())!);
    out(i32(bytes[1])); out(i32(bytes[3]));
    var odd=w.write#(1u7);
    out(if result.errorOf(odd).unwrap()==binary.BinaryError.UnsupportedWidth {1} else {0});
    out(i32(w.position())!); out(i32(bytes[1]));
    var r=binary.Reader(bytes[:],meta.Endian.Little);
    out(i32(r.read#<u8>()!));
    var short=r.read#<u32>();
    out(if result.errorOf(short).unwrap()==binary.BinaryError.EndOfBuffer {1} else {0});
    var unsupported=r.read#<u7>();
    out(if result.errorOf(unsupported).unwrap()==binary.BinaryError.UnsupportedWidth {1} else {0});
    out(i32(r.position())!); out(i32(r.read#<u8>()!));
    ''', result='!void'), '1\n1\n8\n10\n1\n1\n8\n85\n1\n1\n1\n8\n',
    imports=('binary','meta','result'),suite=P)

run('proposal.api.binary-generic-native-order-all-consumers','programs','API', main('''
    var marker:u16=0x0102;
    var first=unsafe { *ptrCast<*const u8>(raw marker) };
    var local=if first==2 {meta.Endian.Little} else {meta.Endian.Big};
    var native=binary.u16ToBytes(marker,binary.Endian.Native);
    out(if native[0]==first {1} else {0});
    out(if binary.read<u16>(native[:],meta.Endian.Native)! == marker {1} else {0});
    var utf=encoding.utf16Encode("水😊",meta.Endian.Native)!;
    var explicit=encoding.utf16Encode("水😊",local)!;
    var decoded=encoding.utf16Decode(utf.asConstSlice(),meta.Endian.Native)!;
    out(if bytes.equal(utf.asConstSlice(),explicit.asConstSlice()) && decoded=="水😊" {1} else {0});
    var stream=encoding.Utf16Decoder(meta.Endian.Native);
    stream.feed#(explicit.asConstSlice()[0..1])!;
    stream.feed#(explicit.asConstSlice()[1..explicit.len()])!;
    var text=stream.finish#()!;
    out(if text=="水😊" {1} else {0});
    var integer=num.BigInt.from<i32>(-65537)!;
    var encoded=integer.toTwosComplementBytes#(meta.Endian.Native)!;
    var decodedInt=num.BigInt.fromTwosComplementBytes(encoded.asConstSlice(),local)!;
    out(decodedInt.to<i32>()!);
    var magnitude=num.BigUint.from<u32>(0x123456)!;
    var rawBytes=magnitude.toBytes#(meta.Endian.Native)!;
    var mag=num.BigUint.fromBytes(rawBytes.asConstSlice(),local)!;
    out(i32(mag.to<u32>()!)!);
    ''', result='!void'), '1\n1\n1\n1\n-65537\n1193046\n',
    imports=('binary','bytes','encoding','meta','num'),suite=P)
