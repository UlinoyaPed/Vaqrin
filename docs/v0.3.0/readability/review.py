"""Reproduce the source survey, or run the paired acceptance probes with vaqc.

No build, network, git or third-party dependency is needed for the survey.
Only use --compiler on a trusted checkout. It runs the selected example programs.
"""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE.parents[2] / "examples"
SOURCES = {
    "stdin": "stdlib/stdin.vqr",
    "files": "stdlib/files.vqr",
    "p1918": "contests/p1918.vqr",
    "p1102": "contests/p1102.vqr",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return path.read_text(encoding="utf-8")


def candidates():
    sections = re.split(r"^## (.+)$", read(HERE / "cases.md"), flags=re.M)
    found = {}
    for title, section in zip(sections[1::2], sections[2::2]):
        blocks = re.findall(r"^```vaqrin\n(.*?)^```$", section, re.M | re.S)
        if title in SOURCES or blocks:
            require(title not in found and len(blocks) == 1, f"ambiguous section: {title}")
            found[title] = blocks[0]
    require(found.keys() == SOURCES.keys(), f"check cases.md headings: {list(found)}")
    return found


def lines(source):
    return [s.strip() for s in source.splitlines() if s.strip() and not s.lstrip().startswith("//")]


def size(source):
    body = lines(source)
    return len(body), sum(map(len, body))


def survey(experiments):
    names = sorted(set(re.findall(r"\]\(([\w./-]+\.vqr)\)", read(EXAMPLES / "README.md"))))
    require(set(SOURCES.values()) <= set(names), "example index lost study inputs")
    corpus = [s for name in names for s in lines(read(EXAMPLES / name))]
    patterns = {
        "var-inferred": r"^var\s+\w+\s*=",
        "var-typed": r"^var\s+\w+\s*:",
        "short": r"^\w+(?:,\s*\w+)*\s*:=",
        "markers": r"!\?",
        "break-on-missing": r"!\?\s+orelse\s+\{\s*break;\s*\}",
        "unwrap": r"\.unwrap\(\)",
    }
    print(f"index: {len(names)} files, {len(corpus)} lines")
    for key, pattern in patterns.items():
        print(key, sum(bool(re.search(pattern, s)) for s in corpus))
    print("study: lines, trimmed characters (before -> after)")
    for key, program in experiments.items():
        original = read(EXAMPLES / SOURCES[key])
        require(program != original, f"{key}: baseline changed, reselect the control")
        print(key, size(original), "->", size(program))


@dataclass(frozen=True)
class Case:
    data: bytes
    output: bytes
    error: bytes = b""


def cases():
    result = {
        "stdin": [
            Case(b"", b"0\n"), Case(b"1 -2 43\n", b"42\n"),
            Case(b" 0\t-5\r\n2", b"-3\n"), Case(b"1 x", b"", b"InvalidSyntax"),
        ],
        "files": [Case(b"", b"first line\nsecond line\n")],
        "p1918": [
            Case(b"4\n5 7 9 12\n3\n9 3 5\n", b"3\n0\n1\n"),
            Case(b"0\n2\n9 9\n", b"0\n0\n"),
            Case(b"2\n7 7\n1\n7", b"2\n"),
            Case(b"1\n8\n2\n8\n", b"1\n", b"UnexpectedEof"),
        ],
        "p1102": [
            Case(b"4 1\n1 1 2", b"", b"UnexpectedEof"),
            Case(b"4 1\n1 1 2 x", b"", b"InvalidSyntax"),
            Case(b"100000 1\n" + b"1 " * 50000 + b"2 " * 50000, b"2500000000\n"),
        ],
    }
    # Independent ordered pairs, not a second implementation using a map.
    for values, gap in [([1, 1, 2, 2], 1), ([1, 1, 3, 5, 5, 7], 2),
                        ([2, 2, 2], 9), (list(range(70)) * 2, 7)]:
        answer = sum(a - b == gap for a in values for b in values)
        data = f"{len(values)} {gap}\n" + " ".join(map(str, values)) + "\n"
        result["p1102"].append(Case(data.encode(), f"{answer}\n".encode()))
    require(result.keys() == SOURCES.keys() and all(result.values()), "missing oracle")
    return result


def run(directory, *args, data=b"", status=0):
    p = subprocess.run(args, cwd=directory, capture_output=True, input=data, timeout=120)
    require(p.returncode == status, f"{args}: expected {status}, got {p.returncode}: {p.stderr[:1200]!r}")
    return p


def execute(compiler, program, tests, label):
    with tempfile.TemporaryDirectory(prefix="vaqrin-review-") as tmp:
        root = Path(tmp).resolve()
        source, exe = root / "case.vqr", root / "program"
        source.write_text(program, encoding="utf-8")
        run(root, compiler, "check", source)
        for level in ("-O0", "-O2"):
            run(root, compiler, "build", level, source, "-o", exe)
            for index, test in enumerate(tests):
                tag = f"{label} {level} input {index}"
                p = run(root, exe, data=test.data, status=1 if test.error else 0)
                require(p.stdout == test.output, f"{tag}: stdout {p.stdout[:200]!r}")
                if test.error:
                    require(test.error in p.stderr, f"{tag}: stderr {p.stderr[:300]!r}")
                else:
                    require(not p.stderr, f"{tag}: unexpected stderr {p.stderr[:300]!r}")
            exe.unlink()
        print(f"{label}: {len(tests)} inputs x 2 builds")


def diagnostics(compiler):
    # These mutations target exactly one token in a valid control.
    # Both must pass syntax checking. Never build or execute the bad program.
    probes = [
        ("class Meter { pub var n: i32; pub method# inc() void { n++; } }\n"
         "func main() void { var m = Meter{n: 1}; m.inc#(); }\n",
         "inc#();", "inc();", "(", "E230", "writable receiver call must be marked '#'"),
        ("func main() i32 { var n: i32 = 1; n }\n",
         "; n }", "; n? }", "?", "E201", "postfix '?' requires an Optional operand"),
    ]
    with tempfile.TemporaryDirectory(prefix="vaqrin-check-") as tmp:
        root = Path(tmp).resolve()
        path = root / "probe.vqr"
        for good, old, new, token, code, reason in probes:
            require(good.count(old) == new.count(token) == 1, "unclear mutation")
            path.write_text(good, encoding="utf-8")
            run(root, compiler, "check", path)
            bad = good.replace(old, new)
            path.write_text(bad, encoding="utf-8")
            run(root, compiler, "check", "--syntax-only", path)
            p = run(root, compiler, "check", "--diagnostics=json", path, status=1)
            d = json.loads(p.stderr)
            offset = good.index(old) + new.index(token)
            line = bad[:offset].count("\n")
            column = len(bad[:offset].split("\n")[-1].encode("utf-16-le")) // 2
            target = {"start": {"line": line, "character": column},
                      "end": {"line": line, "character": column + 1}}
            require(Path(d["path"]).resolve() == path and d["code"] == code
                    and reason in d["message"] and d["range"] == target, str(d))
    print("checked 2 semantic rejections against matching controls (baseline codes and spans)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, help="also compile and run baseline-language cases")
    args = parser.parse_args()
    programs, tests = candidates(), cases()
    survey(programs)
    print(sum(map(len, tests.values())), "paired inputs")
    if args.compiler is None:
        print("SOURCE SURVEY ONLY: compiler and runtime checks NOT RUN")
        return
    compiler = args.compiler.resolve(strict=True)
    print(run(HERE, compiler, "--version").stdout.decode().strip())
    diagnostics(compiler)
    for name, path in SOURCES.items():
        execute(compiler, read(EXAMPLES / path), tests[name], name + "/original")
        execute(compiler, programs[name], tests[name], name + "/candidate")
    execute(compiler, read(EXAMPLES / "language/generators.vqr"),
            [Case(b"", b"0\n1\n1\n2\n3\n5\n8\n13\n2\n20\n3\n40\n42\nclosed\n")], "generators")


if __name__ == "__main__":
    main()
