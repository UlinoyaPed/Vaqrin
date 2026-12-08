const path = require("node:path");
const vscode = require("vscode");
const { LanguageClient, TransportKind } = require("vscode-languageclient/node");

let client;

async function activate(context) {
    const python = () => vscode.workspace.getConfiguration("vaqrin").get("pythonPath");
    const script = name => context.asAbsolutePath(path.join("server", name));
    const folder = vscode.workspace.workspaceFolders?.[0];
    const activeDocument = vscode.window.activeTextEditor?.document
        ?? vscode.workspace.textDocuments.find(document => document.languageId === "vaqrin");
    const documentDirectory = activeDocument?.uri.scheme === "file"
        ? path.dirname(activeDocument.uri.fsPath) : undefined;
    const root = folder?.uri.fsPath ?? documentDirectory ?? process.cwd();

    context.subscriptions.push(vscode.debug.registerDebugConfigurationProvider("vaqrin", {
        resolveDebugConfiguration(_folder, config) {
            return { runInTerminal: true, disableASLR: false, ...config };
        }
    }));
    context.subscriptions.push(vscode.debug.registerDebugAdapterDescriptorFactory("vaqrin", {
        createDebugAdapterDescriptor(session) {
            const workspace = session.workspaceFolder?.uri.fsPath ?? root;
            const lldb = vscode.workspace.getConfiguration("vaqrin").get("lldbDapPath");
            return new vscode.DebugAdapterExecutable(python(), [
                "-I", script("dap.py"), workspace, lldb, "--no-lldbinit"
            ], { cwd: workspace });
        }
    }));

    const compiler = vscode.workspace.getConfiguration("vaqrin", folder?.uri).get("compilerPath")?.trim();
    const env = compiler ? { ...process.env, VAQC: compiler } : process.env;
    client = new LanguageClient("vaqrin", "Vaqrin Language Server", {
        command: python(),
        args: ["-I", script("server.py"), root],
        transport: TransportKind.stdio,
        options: { cwd: root, env }
    }, {
        documentSelector: [{ scheme: "file", language: "vaqrin" }],
        workspaceFolder: folder
    });
    await client.start();
}

function deactivate() {
    return client?.stop();
}

module.exports = { activate, deactivate };
