const fs = require("node:fs");
const path = require("node:path");

const shared = path.join(__dirname, "../zed/src");
const output = path.join(__dirname, "server");
fs.mkdirSync(output, { recursive: true });
for (const entry of ["server.py", "dap.py"]) {
    const sources = ["debug_hover.py", "protocol.py", entry];
    fs.writeFileSync(path.join(output, entry),
        sources.map(file => fs.readFileSync(path.join(shared, file), "utf8")).join("\n"));
}
fs.copyFileSync(path.join(__dirname, "../../LICENSE"), path.join(__dirname, "LICENSE"));
