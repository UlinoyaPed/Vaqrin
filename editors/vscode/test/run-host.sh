#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/../../.." && pwd)"
cd "$root"
mkdir -p build
session="$(mktemp -d "$root/build/vscode-smoke.XXXXXX")"
mkdir -m 700 "$session/runtime"
unzip -q "${1:-build/vaqrin.vsix}" -d "$session/package"
cp editors/vscode/test/host.js "$session/package/extension/host-test.js"
cat > "$session/main.vqr" <<'VQR'
import (io)
func sum(a: i32,b: i32) i32 { a+b }
func main() !void {
    var answer = sum(20, 22);
    io.println(answer)!;
}
VQR

# Use a disposable extension host and do not attach to the user's editor.
code_executable="${VAQRIN_VSCODE_EXECUTABLE:-/usr/share/code/code}"
export VAQRIN_VSCODE_TEST_SOURCE="$session/main.vqr" VAQRIN_VSCODE_TEST_DEBUG=1
export XDG_RUNTIME_DIR="$session/runtime"
env -u WAYLAND_DISPLAY -u ELECTRON_OZONE_PLATFORM_HINT timeout 120s xvfb-run -a "$code_executable" \
    --ozone-platform=x11 --user-data-dir "$session/profile" --extensions-dir "$session/extensions" \
    --disable-workspace-trust --disable-gpu --skip-welcome --skip-release-notes \
    --extensionDevelopmentPath="$session/package/extension" \
    --extensionTestsPath="$session/package/extension/host-test.js" "$root" > "$session/host.log" 2>&1 || {
        tail -60 "$session/host.log" >&2
        exit 1
    }
# Some VS Code distributions return success when the test runner throws.
rg 'VS Code host verified' "$session/host.log"
rg -q 'VS Code host verified the run task' "$session/host.log"
rg -q 'VS Code host verified Vaqrin activation' "$session/host.log"
