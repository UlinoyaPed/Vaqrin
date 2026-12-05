"""Exercise the actual editor protocol and persistent syntax cache."""
from case_common import add, unit

# Same unsaved document: accepted new syntax, targeted invalid call, repaired
# call. No on-disk source changes, and UTF-16 position calculation includes a
# supplementary Unicode character before the cursor.
VALID='''package main;
class Counter {
    pub var n:i32;
    pub init():n(1) {}
    pub method# inc() void {n++;}
}
func f() i32 {
    var c=Counter();
    c.inc#();
    ref# r=c.n;
    /* 📚 */ r+=2;
    r
}
'''
add('toolchain.lsp-unsaved-method-and-alias','tooling','TOOLING R01 R02 S05','lsp','func f() void {}\n',
    timeout=90,lsp_buffers=[
        {'text':VALID,'diagnostics':'clean','requests':[{'method':'hover','at':'r+=2','patterns':[r'\br\s*:\s*i32\b']}]},
        {'text':VALID.replace('c.inc#();','c.inc();'),'diagnostics':r'write|writ|receiver|method|#|call'},
        {'text':VALID.replace('r+=2','r+=3'),'diagnostics':'clean'},
    ])
INCOMPLETE='''func measure<T,F:func(item:in T) i32>(item:in T,callback:in F) i32 {callback(in item)}
func f() i32 {
    var n=7;
    /* 📚 */ measure(n, )
}
'''
add('toolchain.lsp-contextual-lambda-snippet','tooling','TOOLING G05 R05','lsp','func f() void {}\n',timeout=90,
    lsp_buffers=[{'text':INCOMPLETE,'diagnostics':r'expected|expression|argument|syntax|call',
        'requests':[{'method':'completion','at':', )','offset':2,'item':{'label':r'^Lambda$',
          'insertText':r'\(item:\s*in i32\)\s*i32\s*=>'}}]},
        {'text':INCOMPLETE.replace('measure(n, )','measure(n, in item => item)'), 'diagnostics':'clean'}])

# The legacy cache fixture in acceptance.py is >2200 lines to cross the
# cache threshold. Keep the same criterion, but cache the new syntax and
# prove changing it into obsolete syntax is not hidden by a warm cache.
HEADER='package fixture;\n'+ ' // cache padding\n'*2200
BODY='''class Counter {
    var n:i32;
    pub init():n(1) {}
    pub method# inc() void {n++;}
    pub method get() i32 {n}
}
pub func value() i32 {
    var c=Counter(); c.inc#();
    var x:?i32=some(c.get());
    x? orelse 19
}
'''
add('toolchain.ast-cache-new-syntax','tooling','TOOLING A06 E09 R01','cache',unit('func main() i32 {fixture.value()}',('fixture',)),
    timeout=90,cache_source=HEADER+BODY,cache_edit=HEADER+BODY.replace('n(1)','n(3)'),
    cache_invalid=HEADER+BODY.replace('    x? orelse 19','    x ?? 19 // BAD'),
    diagnostic=r'operator|expected|optional|unwrap|orelse|\?',exit=2,edited_exit=4)
