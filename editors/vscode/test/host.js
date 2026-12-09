const assert = require("node:assert/strict");
const path = require("node:path");
const vscode = require("vscode");

async function until(check, description) {
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline) {
        const value = await check();
        if (value) return value;
        await new Promise(resolve => setTimeout(resolve, 100));
    }
    throw new Error(`Timed out waiting for ${description}`);
}

async function run() {
    const root = vscode.workspace.workspaceFolders[0];
    const fixture = process.env.VAQRIN_VSCODE_TEST_SOURCE;
    const doc = await vscode.workspace.openTextDocument(fixture ?? path.join(root.uri.fsPath, "main.vqr"));
    const editor = await vscode.window.showTextDocument(doc);
    assert.equal(doc.languageId, "vaqrin");
    const plugin = vscode.extensions.getExtension("ulinoyaped.vaqrin");
    assert.ok(plugin);
    await plugin.activate();

    const text = doc.getText();
    const call = text.lastIndexOf("sum(20");
    assert.ok(call > 0);
    const pos = doc.positionAt(call + 1);
    const request = (feature, at = pos) => vscode.commands.executeCommand(feature, doc.uri, at);
    const definitions = await request("vscode.executeDefinitionProvider");
    assert.ok(definitions.some(def => {
        const range = def.targetSelectionRange ?? def.range;
        return doc.getText(range) === "sum" && range.start.line < pos.line;
    }));
    const references = await request("vscode.executeReferenceProvider");
    assert.ok(references.some(location => doc.offsetAt(location.range.start) === call));
    const rename = await vscode.commands.executeCommand(
        "vscode.executeDocumentRenameProvider", doc.uri, pos, "addTwo");
    assert.equal(rename.get(doc.uri).filter(edit => edit.newText === "addTwo").length, 2);
    const hover = await request("vscode.executeHoverProvider");
    assert.ok(hover.some(item => item.contents.some(part => (part.value ?? part).includes("sum"))));
    const completion = await request("vscode.executeCompletionItemProvider");
    assert.ok(completion.items.some(item => (item.label.label ?? item.label) === "sum"));
    const signature = await request("vscode.executeSignatureHelpProvider", doc.positionAt(call + 7));
    assert.ok(signature.signatures.some(item => item.label.includes("sum")));
    const format = await request("vscode.executeFormatDocumentProvider", { tabSize: 4, insertSpaces: true });
    assert.ok(format.length);
    const formatted = format.sort((a, b) => doc.offsetAt(b.range.start) - doc.offsetAt(a.range.start))
        .reduce((buffer, edit) => buffer.slice(0, doc.offsetAt(edit.range.start)) + edit.newText
            + buffer.slice(doc.offsetAt(edit.range.end)), text);
    assert.ok(formatted.includes("func sum(a: i32, b: i32) i32 { a + b }"), formatted);

    const hints = await request("vscode.executeInlayHintProvider", new vscode.Range(0, 0, doc.lineCount, 0));
    assert.ok(hints.some(hint => (typeof hint.label === "string" ? hint.label
        : hint.label.map(part => part.value).join("")).includes("i32")));

    if (process.env.VAQRIN_VSCODE_TEST_DEBUG === "1") {
        await checkPackageDefinition(root);
        await runAndDebug(root, doc);
    }

    const from = doc.positionAt(call);
    const to = doc.positionAt(call + 3);
    assert.ok(await editor.edit(edit => edit.replace(new vscode.Range(from, to), "missingFunction")));
    const diagnostic = await until(() => vscode.languages.getDiagnostics(doc.uri)
        .find(item => item.message.includes("missingFunction")), "an unsaved compiler diagnostic");
    assert.equal(diagnostic.source, "vaqc");
    assert.equal(diagnostic.range.start.line, from.line);
    console.log("VS Code host verified Vaqrin activation, completion, signature, definition, hover, inlay hints, formatting and unsaved diagnostics.");
}

async function checkPackageDefinition(root) {
    const project = path.join(root.uri.fsPath, "examples/projects/local_import");
    const doc = await vscode.workspace.openTextDocument(path.join(project, "main.vqr"));
    const position = doc.positionAt(doc.getText().indexOf("report.total") + "report.".length + 1);
    const definitions = await vscode.commands.executeCommand("vscode.executeDefinitionProvider", doc.uri, position);
    assert.ok(definitions.some(location =>
        (location.targetUri ?? location.uri).fsPath === path.join(project, "report/report.vqr")));
}

async function runAndDebug(root, doc) {
    const task = (await vscode.tasks.fetchTasks()).find(item => item.name === "build and run");
    assert.ok(task);
    let result;
    const finished = vscode.tasks.onDidEndTaskProcess(event => {
        if (event.execution.task.name === task.name) result = event;
    });
    try {
        await vscode.tasks.executeTask(task);
        assert.equal((await until(() => result, "the run task")).exitCode, 0);
    } finally {
        finished.dispose();
    }

    const line = doc.getText().split("\n").findIndex(line => line.includes("io.println(answer)"));
    assert.ok(line >= 0);
    const editor = await vscode.window.showTextDocument(doc);
    editor.selection = new vscode.Selection(line, 0, line, 0);
    await vscode.commands.executeCommand("editor.debug.action.toggleBreakpoint");
    const breakpoint = vscode.debug.breakpoints.find(item => item instanceof vscode.SourceBreakpoint
        && item.location.uri.toString() === doc.uri.toString() && item.location.range.start.line === line);
    assert.ok(breakpoint, "The Vaqrin editor must support a line breakpoint");
    let stop;
    let terminalLaunch = false;
    let ended = false;
    const tracker = vscode.debug.registerDebugAdapterTrackerFactory("vaqrin", {
        createDebugAdapterTracker() {
            return { onWillReceiveMessage(message) {
                if (message.type === "response" && message.command === "runInTerminal") {
                    console.log("Integrated terminal response:", message.success, message.body);
                }
            }, onDidSendMessage(message) {
                if (message.type === "request" && message.command === "runInTerminal") {
                    terminalLaunch = true;
                    console.log("Integrated terminal launcher:", message.arguments.args[0]);
                }
                if (message.type === "response" && message.command === "setBreakpoints") {
                    console.log("Breakpoint verification:", message.body?.breakpoints?.map(item => item.verified));
                }
                if (message.event === "stopped") stop = message.body;
                if (message.event === "terminated") ended = true;
            } };
        }
    });
    try {
        assert.ok(await vscode.debug.startDebugging(root, "Debug Current Vaqrin File"));
        const { threadId } = await until(() => stop, "the debugger to hit the breakpoint");
        const session = vscode.debug.activeDebugSession;
        const stack = await session.customRequest("stackTrace", { threadId });
        assert.equal(stack.stackFrames[0].source.path, doc.uri.fsPath);
        const value = await session.customRequest("evaluate", {
            expression: "answer", frameId: stack.stackFrames[0].id, context: "hover"
        });
        assert.match(value.result, /\b42\b/);
        assert.ok(terminalLaunch, "LLDB should launch the program in the integrated terminal");
        await session.customRequest("continue", { threadId });
        await until(() => ended, "the debug session to terminate");
        console.log("VS Code host verified the run task, debug prelaunch, integrated terminal launch, breakpoint and local value.");
    } finally {
        vscode.debug.removeBreakpoints([breakpoint]);
        tracker.dispose();
        const session = vscode.debug.activeDebugSession;
        if (session?.type === "vaqrin" && !ended) await vscode.debug.stopDebugging(session);
    }
}

module.exports = { run };
