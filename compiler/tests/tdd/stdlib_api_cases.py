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

run('proposal.api.parse-canonical-legacy-control','numeric','API',main('''
    var p=parse.parseIntPrefix<i32>("+Z0𐐷",36)!;
    out(p.value); out(i32(p.consumed)!);
    out(i32(parse.parseOctal<i16>("-0o17")!));
    out(if bitCast<u32>(parse.parseFloat<f32>("1.0000000596046448")!) == 1065353217u32 {1} else {0});
    ''',result='!void'),'1260\n3\n-15\n1\n',imports=('parse',),suite=P)

run('proposal.api.parse-canonical-integer','numeric','API',main('''
    out(i32(parse.int<i1>("-1")!));
    out(i32(parse.int<i8>("+7f",16)!));
    out(i32(parse.int<u16>("Z0",36)!));
    var prefix=parse.intPrefix<i32>("+Z0𐐷",36)!;
    var decimal=parse.intPrefix<i32>("-42℃")!;
    out(prefix.value); out(i32(prefix.consumed)!);
    out(decimal.value); out(i32(decimal.consumed)!);
    out(if parse.int<u128>("340282366920938463463374607431768211455")! == ~u128(0) {1} else {0});
    out(if bitCast<u128>(parse.int<i128>("-170141183460469231731687303715884105728")!) == (1u128 << 127) {1} else {0});
    var trailing=parse.int<i8>("12中");
    var overflow=parse.int<i8>("-129");
    var badBase=parse.int<u8>("9",37);
    var negative=parse.int<u1>("-0");
    out(if result.errorOf(trailing).unwrap()==parse.ParseError.TrailingInput {1} else {0});
    out(if result.errorOf(overflow).unwrap()==parse.ParseError.OutOfRange {1} else {0});
    out(if result.errorOf(badBase).unwrap()==parse.ParseError.InvalidRadix {1} else {0});
    out(if result.errorOf(negative).unwrap()==parse.ParseError.InvalidSyntax {1} else {0});
    ''',result='!void'),'-1\n127\n1260\n1260\n3\n-42\n3\n1\n1\n1\n1\n1\n1\n',
    imports=('parse','result'),suite=P)

run('proposal.api.parse-canonical-float','numeric','API',main('''
    var prefix=parse.floatPrefix<f64>("+1.25e2制")!;
    out(if prefix.value==125.0 && prefix.consumed==7 {1} else {0});
    var exponent=parse.floatPrefix<f64>("1e+")!;
    out(if exponent.value==1.0 && exponent.consumed==1 {1} else {0});
    out(if bitCast<u32>(parse.float<f32>("1.0000000596046448")!)==1065353217u32 {1} else {0});
    out(if bitCast<u64>(parse.float<f64>("-0")!)==0x8000000000000000u64 {1} else {0});
    out(if bitCast<u64>(parse.float<f64>("5e-324")!)==1u64 {1} else {0});
    var overflow=parse.float<f32>("1e39");
    var trailing=parse.float<f32>("1e+");
    var empty=parse.float<f32>("");
    out(if result.errorOf(overflow).unwrap()==parse.ParseError.OutOfRange {1} else {0});
    out(if result.errorOf(trailing).unwrap()==parse.ParseError.TrailingInput {1} else {0});
    out(if result.errorOf(empty).unwrap()==parse.ParseError.InvalidSyntax {1} else {0});
    ''',result='!void'),'1\n'*8,imports=('parse','result'),suite=P)

run('proposal.api.parse-canonical-generic-value','numeric','API',main('''
    out(i32(decode<u16>("0017")!));
    out(if bitCast<u32>(decode<f32>("-0")!) == 0x80000000u32 {1} else {0});
    var pref=parse.valuePrefix<i8>("-12x")!;
    out(i32(pref.value)); out(i32(pref.consumed)!);
    var real=parse.valuePrefix<f64>("12.5x")!;
    out(if real.value==12.5 && real.consumed==4 {1} else {0});
    var bad=decode<i32>("7x");
    out(if result.errorOf(bad).unwrap()==parse.ParseError.TrailingInput {1} else {0});
    ''','''
    func decode<T: Numeric>(text: in str) !T { parse.value<T>(text) }
    ''',result='!void'),'17\n1\n-12\n3\n1\n1\n',imports=('parse','result'),suite=P)

for name, bad, good, input_ in [
    ('integer','f64','i32','"12"'), ('float','i32','f64','"1.2"'),
    ('value','bool','i32','"12"'),
]:
    public={'integer':'int','float':'float','value':'value'}[name]
    reject('proposal.api.parse-canonical-reject-'+name,'numeric','API',
           f'func f() !void {{\n parse.{public}<{bad}>({input_})!; // BAD\n}}',
           f' parse.{public}<{good}>({input_})!;',
           'no accessible overload matches the argument types',
           imports=('parse',),suite=P,diagnostic_code='E202',
           diagnostic_columns=[len(f' parse.{public}<{bad}>'),len(f' parse.{public}<{bad}>')+1])

run('proposal.api.parse-canonical-typed-input-and-scan','programs','API',main("""
    a,b,c,d,e := io.read<i8,f32,bool,char,string>()!;
    out(i32(a));
    out(if bitCast<u32>(b)==0x80000000u32 {1} else {0});
    out(if c && d=='中' && e=="文本" {1} else {0});
    num,real := fmt.parse<i32,f32>("ff:-2.5","{:x}:{}")!;
    out(num);
    out(if real==-2.5f32 {1} else {0});
    """,result='!void'),'-128\n1\n1\n255\n1\n',imports=('io','fmt'),suite=P,
    stdin='-128 -0 true 中 文本\n')

# ADR-013: implicit codec selection is only an overload convenience; wire
# formats, finalization and explicit codecs still go through the same paths.
SERDE_ENTRY = '''
class Entry {
    #derive: serde
    #serde_name: "item-id"
    pub var id: i32;
    pub var name: string;
}
'''
SERDE_BOX = '''
class Envelope<T> {
    #derive: serde
    pub var item: T;
    pub var quantity: ?i8;
}
'''
run('proposal.api.serde-default-json','programs','API',main(r'''
    var original = Envelope<Entry>{item: Entry{id:42, name:"雪"}, quantity:null};
    var encoded = json.marshal(raw original)!;
    io.println(encoded)!;
    var decoded = json.unmarshal<Envelope<Entry>>(encoded)!;
    out(decoded.item.id);
    out(if decoded.item.name == "雪" && decoded.quantity == null {1} else {0});
    var missing = json.unmarshal<Envelope<Entry>>("{}");
    var unknown = json.unmarshal<Envelope<Entry>>("{\"unexpected\":1}");
    out(if result.errorOf(missing).unwrap()==serde.SerdeError.MissingField {1} else {0});
    out(if result.errorOf(unknown).unwrap()==serde.SerdeError.UnknownField {1} else {0});
    ''',SERDE_ENTRY+SERDE_BOX,result='!void'),
    '{"item":{"item-id":42,"name":"雪"},"quantity":null}\n42\n1\n1\n1\n',
    imports=('io','json','serde','result'),suite=P)

run('proposal.api.serde-default-toml','programs','API',main('''
    var original = Entry{id:7,name:"sky"};
    var encoded = toml.encode(raw original)!;
    var decoded = toml.decode<Entry>(encoded)!;
    out(decoded.id);
    out(if decoded.name=="sky" {1} else {0});
    var number:i32=2;
    var notTable=toml.encode(raw number);
    out(if result.errorOf(notTable).unwrap()==toml.TomlError.TypeMismatch {1} else {0});
    ''',SERDE_ENTRY,result='!void'),'7\n1\n1\n',imports=('serde','toml','result'),suite=P)

run('proposal.api.serde-default-cbor-bytes','programs','API',main('''
    const number:i16=-42;
    var serializer=cbor.Encoder();
    var binary=serde.encodeToBytes(raw number,raw serializer)!;
    var exact=[2]u8{56,41};
    out(if bytes.equal(binary.asConstSlice(),exact[:]) {1} else {0});
    var deserializer=cbor.Decoder();
    out(i32(serde.decodeFromBytes<i16>(exact[:],raw deserializer)!));
    var truncated=[1]u8{56};
    var trailing=[3]u8{56,41,0};
    var tooShort=serde.decodeFromBytes<i16>(truncated[:],raw deserializer);
    var tooLong=serde.decodeFromBytes<i16>(trailing[:],raw deserializer);
    out(if result.errorOf(tooShort).unwrap()==serde.SerdeError.UnexpectedEnd {1} else {0});
    out(if result.errorOf(tooLong).unwrap()==serde.SerdeError.TrailingInput {1} else {0});
    var limited=cbor.Decoder(serde.DecodeLimits.withLimits(8,8,1));
    var tooLarge=serde.decodeFromBytes<i16>(exact[:],raw limited);
    out(if result.errorOf(tooLarge).unwrap()==serde.SerdeError.ByteLimit {1} else {0});
    out(i32(serde.decodeFromBytes<i16>(exact[:],raw deserializer)!));
    ''',result='!void'),'1\n-42\n1\n1\n1\n-42\n',
    imports=('bytes','cbor','serde','result'),suite=P)

run('proposal.api.serde-default-cbor-record','programs','API',main('''
    var original=Entry{id:42,name:"snow"};
    var written=cbor.marshal(raw original)!;
    var codec=serde.DerivedCodec<Entry>();
    var explicit=cbor.marshal(raw original,raw codec)!;
    out(if bytes.equal(written.asConstSlice(),explicit.asConstSlice()) {1} else {0});
    var decoded=cbor.unmarshal<Entry>(written.asConstSlice())!;
    out(decoded.id);
    out(if decoded.name=="snow" {1} else {0});
    ''',SERDE_ENTRY,result='!void'),'1\n42\n1\n',
    imports=('bytes','cbor','serde'),suite=P)

run('proposal.api.serde-default-adapters','programs','API',main('''
    var serializer=json.JsonDomSerializer();
    const b=true;
    serde.encode(raw b,raw serializer)!;
    var node=serializer.takeValue#()!;
    var deserializer=json.JsonDomDeserializer(move node);
    out(if serde.decode<bool>(raw deserializer)! {1} else {0});
    deserializer.finish#()!;
    ''',result='!void'),'1\n',imports=('json','serde'),suite=P)

run('proposal.api.serde-default-explicit-control','programs','API',main('''
    var codec=ShiftCodec();
    const x=7i32;
    var encoded=json.marshal(raw x,raw codec)!;
    out(if encoded=="17" {1} else {0});
    out(json.unmarshal<i32>("21",raw codec)!);
    var serializer=cbor.Encoder();
    var wire=serde.encodeToBytes(raw x,raw serializer,raw codec)!;
    out(i32(wire[0]));
    var reader=cbor.Decoder();
    out(serde.decodeFromBytes<i32>(wire.asConstSlice(),raw reader,raw codec)!);
    ''','''
    class ShiftCodec {
        #implements: serde.Codec<i32>
        pub method# encode(value:*const i32, serializer:*serde.Serializer) !void {
            serializer.writeI64#(i64(*value)+10)
        }
        pub method# decode(deserializer:*serde.Deserializer) !i32 {
            i32(deserializer.readI64#()!-10)
        }
    }
    ''',result='!void'),'1\n11\n17\n7\n',imports=('json','cbor','serde'),suite=P)

run('proposal.api.serde-default-character','programs','API',main('''
    const value='𐐷';
    var encoded=json.marshal(raw value)!;
    io.println(encoded)!;
    out(if json.unmarshal<char>(encoded)! == value {1} else {0});
    ''',result='!void'),'"𐐷"\n1\n',imports=('io','json','serde'),suite=P)

run('proposal.api.serde-default-explicit-composition','programs','API',main('''
    var base=serde.SignedIntegerCodec<i16>();
    var opt=serde.OptionalCodec<i16>(raw base);
    var seq=serde.SequenceCodec<?i16>(raw opt);
    var data=coll.Vec<?i16>();
    data.push#(some(i16(-12)))!;
    data.push#(null)!;
    var encoded=json.marshal(raw data,raw seq)!;
    io.println(encoded)!;
    var decoded=json.unmarshal<coll.Vec<?i16>>(encoded,raw seq)!;
    out(i32(decoded[0].unwrap()));
    out(if decoded.len()==2 && decoded[1]==null {1} else {0});

    var baseMap=serde.UnsignedIntegerCodec<u32>();
    var map=serde.StringMapCodec<u32>(raw baseMap);
    var values=coll.Vec<(string,u32)>();
    values.push#(("a",41u32))!;
    var wire=cbor.marshal(raw values,raw map)!;
    var ret=cbor.unmarshal<coll.Vec<(string,u32)>>(wire.asConstSlice(),raw map)!;
    out(if ret[0].0=="a" && ret[0].1==41u32 {1} else {0});
    ''',result='!void'),'[-12,null]\n-12\n1\n1\n',
    imports=('io','json','serde','coll','cbor'),suite=P)

RANDOM_WORD = '''
class WordRng {
    #implements: random.Rng
    pub var word:u64;
    pub var calls:usize;
    pub init(value:u64):word(value),calls(0){}
    pub method# nextU64() u64 { calls++; word }
    pub method# fill(dst:[]u8) void {
        for i in usize(0)..dst.len() { dst[i]=77; }
    }
}
'''
run('proposal.api.random-canonical-next','numeric','API',main('''
    var r=WordRng(0x8000000000000001u64);
    out(i32(random.next<u8>(mut r)));
    out(i32(random.next<i8>(mut r)));
    out(i32(random.next<i1>(mut r)));
    out(if random.next<u64>(mut r)==0x8000000000000001u64 {1} else {0});
    out(if random.next<u128>(mut r)==0x80000000000000018000000000000001u128 {1} else {0});
    out(if random.next<f32>(mut r)==0.5f32 && random.next<f64>(mut r)==0.5 {1} else {0});
    out(i32(r.calls)!);
    ''',RANDOM_WORD,result='!void'),'128\n-128\n-1\n1\n1\n1\n8\n',imports=('random',),suite=P)

run('proposal.api.random-canonical-legacy','numeric','API',main('''
    var r=WordRng(0x8000000100000001u64);
    out(if random.randomU64(raw r)==r.word {1} else {0});
    out(if random.rangeFloat(raw r,-2.0f64,2.0f64)! == 0.000000000931322574615478515625 {1} else {0});
    out(i32(r.calls)!);
    ''',RANDOM_WORD,result='!void'),'1\n1\n2\n',imports=('random',),suite=P)

run('proposal.api.random-canonical-ranges','numeric','API',main('''
    var r=WordRng(~u64(0));
    out(i32(random.rangeInt<i8>(mut r,-5,5)!));
    out(i32(random.rangeInt(mut r,3u16,4u16)!));
    out(if random.rangeInt<u128>(mut r,3,4)! == 3 {1} else {0});
    var minimum=bitCast<i128>(1u128 << 127);
    out(if random.rangeInt<i128>(mut r,minimum,minimum+1)! == minimum {1} else {0});
    out(if random.rangeFloat<f32>(mut r,1.0,bitCast<f32>(0x3f800001u32))! == 1.0f32 {1} else {0});
    out(if random.rangeFloat(mut r,0.0f64,1.0f64)! == bitCast<f64>(0x3fefffffffffffffu64) {1} else {0});
    var bad=random.rangeInt<u8>(mut r,3,3);
    var invalid=random.rangeFloat<f64>(mut r,math.nan<f64>(),1.0);
    out(if result.errorOf(bad).unwrap()==random.RandomError.EmptyRange {1} else {0});
    out(if result.errorOf(invalid).unwrap()==random.RandomError.EmptyRange {1} else {0});
    out(if random.rangeFloat<f64>(mut r,-3.0,-3.0)! == -3.0 {1} else {0});
    out(i32(r.calls)!);
    ''',RANDOM_WORD,result='!void'),'0\n3\n1\n1\n1\n1\n1\n1\n1\n8\n',
    imports=('random','math','result'),suite=P)

run('proposal.api.random-canonical-rejection','numeric','API',main('''
    var r=ScriptRng();
    out(i32(random.rangeInt<u8>(mut r,0,10)!));
    out(i32(r.calls)!);
    ''','''
    class ScriptRng {
        #implements: random.Rng
        pub var calls:usize;
        pub init():calls(0){}
        pub method# nextU64() u64 {
            calls++;
            if calls==1 {0u64} else {23u64}
        }
        pub method# fill(dst:[]u8) void {}
    }
    ''',result='!void'),'3\n2\n',imports=('random',),suite=P)

run('proposal.api.random-canonical-adapters','numeric','API',main('''
    var r=WordRng(~u64(0));
    out(if random.randomU32(raw r)==~u32(0) && random.randomBool(raw r) {1} else {0});
    var dst=[3]u8{0,0,0};
    random.fill(mut r,dst[:]);
    out(i32(dst[2]));
    random.fill(raw r,dst[:]);
    out(i32(dst[0]));
    var integers=random.UniformInt<u128>.new(7u128,8u128)!;
    out(if integers.sample#(mut r)! == 7 {1} else {0});
    var floats=random.UniformFloat<f32>.new(2.0f32,2.0f32)!;
    out(if floats.sample#(mut r)! == 2.0f32 {1} else {0});
    out(i32(r.calls)!);
    ''',RANDOM_WORD,result='!void'),'1\n77\n77\n1\n1\n4\n',imports=('random',),suite=P)

run('proposal.api.random-canonical-consumers','numeric','API',main('''
    var r=WordRng(~u64(0));
    var weights=[3]f64{0.0,1.0,0.0};
    var distribution=random.WeightedIndex.new(weights[:])!;
    out(i32(distribution.sample#(raw r))!);
    var values=[3]i32{10,20,30};
    var pick=random.sample(values[:],3,raw r)!;
    out(pick[0]); out(pick[1]); out(pick[2]);
    var unicode=random.randomString("α界𐐷",2,raw r)!;
    out(if unicode=="αα" {1} else {0});
    var empty=random.randomString("",0,raw r)!;
    out(if empty=="" {1} else {0});
    ''',RANDOM_WORD,result='!void'),'1\n10\n30\n20\n1\n1\n',imports=('random',),suite=P)

run('proposal.api.fmt-integer-widths','numeric','API',main('''
    io.println(fmt.formatInt<i1>(-1,2)!)!;
    io.println(fmt.formatInt(i7(-64),16)!)!;
    io.println(fmt.formatInt<u1>(1,36)!)!;
    io.println(fmt.formatInt(u24(16777215),16)!)!;
    io.println(fmt.formatInt(i24(-8388608),16)!)!;
    io.println(fmt.formatInt(bitCast<i128>(1u128 << 127),10)!)!;
    io.println(fmt.formatInt(~u128(0),10)!)!;
    io.println(fmt.formatInt<u128>(0,2)!)!;
    io.println(fmt.formatUint(u9(511),36)!)!;
    var binary=fmt.formatInt(~u128(0),2)!;
    var minimum=fmt.formatInt(bitCast<i128>(1u128 << 127),2)!;
    out(if binary.byteLen()==128 && binary.asBytes()[0]==49 && binary.asBytes()[127]==49 &&
           minimum.byteLen()==129 && minimum.asBytes()[0]==45 &&
           minimum.asBytes()[1]==49 && minimum.asBytes()[128]==48 {1} else {0});
    var tooLow=fmt.formatInt<i32>(12,1);
    var tooHigh=fmt.formatInt<u32>(12,37);
    out(if result.errorOf(tooLow).unwrap()==fmt.FormatError.InvalidRadix &&
           result.errorOf(tooHigh).unwrap()==fmt.FormatError.InvalidRadix {1} else {0});
    ''',result='!void'),'-1\n-40\n1\nffffff\n-800000\n-170141183460469231731687303715884105728\n'
    '340282366920938463463374607431768211455\n0\ne7\n1\n1\n',
    imports=('fmt','io','result'),suite=P)

run('proposal.api.fmt-integer-static-and-interpolation','numeric','API',main('''
    const little:i1=-1;
    const wide:u24=16777215;
    const flexible:i7=-64;
    var values=fmt.format("{1:X}|{0:b}|{2:d}|{1:o}", little, wide, flexible)!;
    io.println(values)!;
    io.println(f"{wide:X}:{flexible:x}:{little:d}"!)!;
    var outbuf=io.MemoryWriter();
    fmt.writeTo(raw outbuf, "{{{:x}}}:{}", u9(511), i24(-456))!;
    io.println(text.fromBytes(outbuf.asSlice())!)!;
    ''',result='!void'),'FFFFFF|-1|-64|77777777\nFFFFFF:-40:-1\n{1ff}:-456\n',
    imports=('fmt','io','text'),suite=P)

run('proposal.api.fmt-integer-dynamic-arg','numeric','API',main('''
    var arguments=[2]fmt.FormatArg{fmt.arg(u24(65536)),fmt.arg<i7>(-63)};
    io.println(fmt.formatDynamic("{0:X}:{1:b}:{0:o}",arguments[:])!)!;
    var writer=io.MemoryWriter();
    var opts=fmt.FormatOptions();
    opts.radix=16;
    opts.width=6;
    opts.uppercase=true;
    opts.fill='0';
    opts.showSign=true;
    fmt.writeInt(raw writer,u9(511),opts)!;
    io.println(text.fromBytes(writer.asSlice())!)!;
    ''',result='!void'),'10000:-111111:200000\n+001FF\n',
    imports=('fmt','io','text'),suite=P)

run('proposal.api.fmt-integer-legacy-control','numeric','API',main('''
    io.println(fmt.formatInt(-27,16)!)!;
    io.println(fmt.formatUint(32u16,10)!)!;
    io.println(fmt.format("{:x}:{:d}",31u64,-4i32)!)!;
    ''',result='!void'),'-1b\n32\n1f:-4\n',imports=('fmt','io'),suite=P)

reject('proposal.api.fmt-integer-no-float','numeric','API',
       'func f() !void {\n fmt.formatInt<f32>(1.0f32,10)!; // BAD\n}',
       ' fmt.formatInt<i32>(1,10)!;',
       'no accessible overload matches the argument types',
       imports=('fmt',),suite=P,diagnostic_code='E202',
       diagnostic_columns=[len(' fmt.formatInt<f32>'),len(' fmt.formatInt<f32>')+1])
