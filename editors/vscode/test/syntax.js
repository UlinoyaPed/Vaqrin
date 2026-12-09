const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const oniguruma = require("vscode-oniguruma");
const textmate = require("vscode-textmate");

test("highlights Vaqrin tokens with the VS Code tokenizer", async () => {
    await oniguruma.loadWASM(fs.readFileSync(require.resolve("vscode-oniguruma/release/onig.wasm")).buffer);
    const registry = new textmate.Registry({
        onigLib: Promise.resolve({
            createOnigScanner: sources => new oniguruma.OnigScanner(sources),
            createOnigString: value => new oniguruma.OnigString(value)
        }),
        loadGrammar: async scope => {
            assert.equal(scope, "source.vaqrin");
            const file = path.join(__dirname, "../syntaxes/vaqrin.tmLanguage.json");
            return textmate.parseRawGrammar(fs.readFileSync(file, "utf8"), file);
        }
    });
    const grammar = await registry.loadGrammar("source.vaqrin");
    let state = textmate.INITIAL;
    for (const [line, tokens] of [
        ["package main", { main: "entity.name.namespace.vaqrin" }],
        ["import (", { import: "keyword.control.import.vaqrin" }],
        ["    service/api as rpc, io // declaration", { api: "entity.name.namespace.vaqrin", as: "keyword.control.import.vaqrin", "// declaration": "comment.line.double-slash.vaqrin" }],
        [")", {}],
        ["pub method# increment(n: mut i32) void {", { increment: "entity.name.function.vaqrin", i32: "support.type.primitive.vaqrin" }],
        ['    var value = "if \\n"; // ref', { value: "variable.other.definition.vaqrin", "if ": "string.quoted.double.vaqrin", "\\n": "constant.character.escape.vaqrin", "// ref": "comment.line.double-slash.vaqrin" }],
        ["    display#<i32>(42);", { display: "entity.name.function.vaqrin", "42": "constant.numeric.vaqrin" }]
    ]) {
        const result = grammar.tokenizeLine(line, state);
        state = result.ruleStack;
        for (const [token, scope] of Object.entries(tokens)) {
            const actual = result.tokens.find(item => line.slice(item.startIndex, item.endIndex) === token);
            assert.ok(actual?.scopes.includes(scope), `Expected ${JSON.stringify(token)} in ${line} to have scope ${scope}`);
        }
    }
    registry.dispose();
});
