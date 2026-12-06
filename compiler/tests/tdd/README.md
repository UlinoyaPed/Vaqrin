# v0.2.0 test-driven development gates

Baseline: `c82ecd9597695f4ed8c504e86cfa7c87ee5cb4c9` (target design, not a released implementation). This suite intentionally tests the target language, not the current compatibility parser. It does not implement any language features or silently bless old syntax.

## Ratified syntax update

The latest specification allows one-layer pointer/Box member selectors and uses `for` for condition-only loops as well as the other loop forms. The new target tests preserve permission and ownership rejection, distinguish multi-level dereference, and exercise loop control/cleanup; the independent audit originally defined 82 cases; the latest A-E revision defines 88 cases (47 rejection, 41 execution). Historical counts below are snapshots, not a fresh run. Move is Movable-only (actual source invalidation, no copy hook); direct finite wrapper nesting, explicit Box consumption, for let, binding exhaustiveness and global/local comptime const-only syntax are target tests, not implementation claims. No compiler results are asserted here.

## Run and inspect

From a complete Vaqrin checkout:

```sh
python3 compiler/tests/tdd/run.py --self-test --validate --suite all
python3 compiler/tests/tdd/run.py --list --suite all
python3 compiler/tests/tdd/run.py --compiler build/ci/vaqc --suite normative --jobs 2 --output build/tdd-results
python3 compiler/tests/tdd/run.py --compiler build/ci/vaqc --suite normative --filter 'S0[1-9]|C0[1-9]' --output build/tdd-positions
python3 compiler/tests/tdd/run.py --compiler build/ci/vaqc --suite proposal --output build/tdd-proposals
```

`--allow-missing-matrix` is only for offline, metadata-only snapshots. Do not use it in a normal checkout or CI. The pinned set of 74 independent-audit IDs must agree with `docs/v0.2.0/semantic-edge-cases.md`; all must map to at least one normative fixture. A mapping is a traceability check, not proof that every conceivable subcase is covered or that any compiler passes.

`normative.py` contains accepted target-language rules; `proposals.py` contains executable candidates from the subsequent design discussion. Proposal spellings are assumptions to ratify, not current public API promises. A rejected proposal must be changed or removed with a documented design decision, not marked xfail. `case_common.py` owns the registration helpers. The old CTest suites remain separate and intact. The dedicated GitHub workflow uses LLVM 20 Debug/Release and LLVM 22 Release, an installation of the exact commit, and target -O0/-O2 per runnable test. It runs normative on push, and permits explicitly requested proposal/all runs. No `continue-on-error`, automatic skip, or version-dependent acceptance of removed syntax.

## Oracles and red/green discipline

- A positive runtime case type-checks, compiles with both target optimizations, runs in a fresh temp directory, and compares stdout, exit status and any declared output files. Independent C ABI consumers link against generated objects. Check-only fixtures never execute a possibly undefined operation.
- A negative fixture has a positive control, one marked `// BAD` line, a phase, and a reason regex. The control must pass full checking. Semantic negatives must also pass syntax-only checking. The first structured compiler error must identify the expected file and span and a relevant reason. Crashes, unrelated imports, unrecognized prerequisites and link failures cannot pass a rejection test. A failed prerequisite is `BLOCKED`, which is red, not skipped. Refine a diagnostic regex with a reviewed semantic reason/code, never merely `.*`.
- Trap cases compile a valid program first and require a real runtime trap signal (Linux/POSIX); they do not count compilation failure or arbitrary SIGSEGV as success. Resource traces use ordinary hosted C `putchar` to keep core tests independent of the migrating io module. Traces track copy/destruction counts and order. No hidden language intrinsics in successful user-program tests.
- Formatter fixtures check required token boundaries, idempotence, rechecking and execution. IR cases inspect the selected alias-sensitive definition rather than unrelated runtime functions. Hints/callable cases query the compiler's existing editor interfaces.
- JSON and JUnit record every selected case as PASS/FAIL/BLOCKED/ERROR, durations, version, commit when available, suite/filter, diagnostics. The runner exits nonzero for anything red or an empty selection. Python harness tests prove the negative oracle cannot be fooled by the wrong line/reason/file or a crash, validate discovery, and verify blocked results remain red.

## Traceability and scope

| Group | Primary coverage |
| --- | --- |
| syntax/control | canonical and removed grammar, attributes, Unicode identifiers, ranges, patterns, loops, tuple and block behavior |
| positions/parameters/generics | S01-S09, G01-G06, C01-C09; complete slot/target permissions, type conversion, aliases, fixed positions, explicit markers, argument evaluation |
| ownership/cleanup | M01-M06, A01-A06, D01-D07; move/drop/reinitialize, consuming fields/captures, self operations, deferred registration/capture, branch/loop cleanup |
| signals/callable/methods | E01-E09, L01-L05, R01-R05; nested channels, lazy routing, lexical boundaries, callback modes, receiver overloads and embed |
| swap | SW01-SW12; self/alias/owned/pointer/Box/large inline values, forbidden capabilities, copy/destructor traces and alias-sensitive IR |
| numeric/generator/tooling/packages/ABI | checked arithmetic, wrapping, precedence, lazy generator/close/drop, editor and formatter, named multi-file build, C object linkage |
| result-location/replace-take (proposal) | direct pinned construction, materialized vs fresh values, failed partial initialization, replacement ordering, dynamic move state and owned take |
| containers/protocols/errors (proposal) | pointer queries, iterators, preserving failure, comparator and hash contracts, user format protocols, rich error objects, allocation-failure context |
| programs (proposal) | Dijkstra with priority queue, UTF-8 file statistics, JSON config validation, custom owning dynamic array and injected allocation failure, bounded channel/producer-consumer, C layout/callback |

These cases are a first executable TDD baseline. In particular, SW10 is check-only for unknown overlap; add a deterministic statically provable partial-overlap diagnostic fixture once typed overlap/provenance modeling is implemented. Add explicit diagnostics for known invalidation and warning/audit-mode assertions for unknown reallocation, rehash, and view expiry; never run invalid accesses. Further gates still to add: full compiler LSP protocol and cache-version testing; cross-platform/embedded builds; sanitizer/fuzz and native IR/ABI differential coverage; failure injection at each allocation/short I/O point, empty/ZST/over-aligned layouts, preserving map errors; exhaustive error-report allocation failure and formatting failures; command-line argument and filesystem transaction integration; runtime performance regression thresholds derived from measured baselines. Existing legacy suites continue covering their current areas during migration. Do not claim exhaustive coverage solely from the matrix-ID mapping.

## Proposed API assumptions to review

- Guaranteed final-location construction applies to fresh results, including fallible payloads; returning a materialized pinned local is rejected. Replacing a live non-Movable value is provisionally rejected. The dynamic self-move data-flow cases distinguish the two possible paths. Copyable/Movable independence stays intact.
- `core.Exchange<T>.replace` and `opt.take` are candidate APIs with the previously discussed no-extra-copy handoff. `Vec` and map query names: `get`, `get#`, `at`, `at#`, `getCopy`, `iter`, `iter#`, `iterCopy`, consuming `intoIter`; legacy static `intoIter` remains a migration matter. Iterator stability through Vec-handle swap is a candidate guarantee. Self-append is proposed to trap. Existing preserving result enum shapes are reused; check-only risk fixtures are not run.
- Compare/HashKey protocols use read-only `in` arguments; `Compare` may return `?Ordering`. The candidate default map constructors and custom comparator signatures must be ratified; no fixed hash digest is assumed. `fmt.Display`/`Debug`, `Formatter.write#`, `fmt.formatValue/debugValue` are provisional names for streaming formatting. Test the capability and failure semantics, not a mandatory rendering style.
- `errors.Outcome<T,E>.Success/Failure`, infallible `Report.fromError`, `Report.fromErrorWithAllocator`, `addContextBestEffort#`, and `contextTruncated` are candidate spellings for explicit rich errors and deterministic allocation-failure tests; `!T` remains the ErrorId channel. Do not introduce global last-error state. Report output only requires the original identity and context, not exact indentation.

## Test-first implementation sequence

1. Fix and verify installed-test selection; retain all old regressions.
2. Run the new normative tests and preserve the red report. Triage BLOCKED by first missing prerequisite, not as a passed rejection.
3. Implement one coherent semantic layer with tests (grammar/positions, call contracts and flow states, cleanup/propagation, then controlled relocation). Record the cases changed from red to green and run the complete normative group before moving on.
4. Review proposal cases with the design owner. Promote accepted cases to normative in the same change that updates the specification; reject or revise ambiguous proposed signatures before implementing them. Keep the six program fixtures as combined evidence, not a substitute for isolated tests.
5. Release only after the old regressions, full target suite, and applicable platform, installation, sanitizer, tools and performance gates have actually run on one commit. Local manifest/self-test success is not a Vaqrin implementation result.

## Second-pass coverage expansion

The expanded target suite has 548 executable case definitions (458 normative,
90 proposal). The exact count is discoverable with `--list --suite all`; cases
are not assumed to pass until the matching compiler and libraries execute them.
New modules separate independent host models (`model_cases.py`), isolated
boundary cases (`boundary_cases.py`), proposed failure/application contracts
(`failure_cases.py`) and actual tooling protocol/cache tests (`toolchain_cases.py`).

| Coverage dimension | Added oracle |
| --- | --- |
| Alias partitions | All eight three-parameter assignments over two slots and all 27 over three array slots; read-only paths observe writes made through other aliases |
| Owner state joins | 25 combinations of keep/move/replace/move-reinitialize/drop across two branches; six forbidden operations on moved, dropped or uninitialized slots; reject uses after possibly moved/ended joins |
| Wrapper paths | All 30 outer-to-inner Missing/Error wrapper sequences of depth 1 through 4, all-success and first-failure at each layer; short-circuit visitation traces for all pairs of three-valued optional booleans |
| Numeric boundaries | Both signed and unsigned 8/16/32/64/128-bit overflow/underflow for add/subtract/multiply and matching modular oracles; bounds and shift traps, narrow/truncate, maximum inclusive range |
| Permissions/provenance | Array, tuple, owned Box, borrowed fields, independent slices, projection aliases, known dangling aggregate paths, Result payload invalidation, all principal call forms and unsafe lexical boundaries |
| Swap | Seeded sequences of scalar swaps (every element checked after each step), zero-sized resource ownership, Result payload preservation on self-swap |
| Result construction | First/middle/last field failure and successful cleanup; fresh pinned values from switch, handlers and indirect calls; copyable pinned initialization; old-value observation and replacement-failure paths |
| Containers | Deterministic host list/dictionary comparisons after operations, collision-heavy hash table deletion/reinsertion, BTree split/merge, first through fourth reserve-allocation refusal, map failure returns both owners, zero-sized ownership |
| Protocol and application failure | Original error/context preservation, formatting-error propagation, cyclic/invalid graph routes, independent package visibility and Unicode NFC |
| Toolchain | Unsaved LSP edits including UTF-16 cursor positions, corrected diagnostics and contextual Lambda snippets; cold/warm/corrupt/edited AST cache, old syntax rejected after edit |

### Three distinct measures

1. **Specification traceability.** All 74 pinned matrix IDs are still required
   to have normative cases. Every selected case is processed; an unselected
   case is `NOT_RUN` in `traceability.json`. Counts are grouped by suite, tag
   and topic. `all_passed` requires every planned case in that group to pass,
   including during filtered runs. Do not treat ID mapping or total case count
   as exhaustive semantic coverage.
2. **Test results.** `results.json`, `junit.xml` and `traceability.json` describe
   the actual observed statuses, not estimates. Each optimization has a
   pristine fixture directory, so undeclared filesystem side effects from
   the previous optimization cannot mask a failure. Failure artifacts store
   the exact case JSON, target source, any positive control, and diagnostic;
   replay with `--filter '^exact-case-id$'` from the same revision. Separate
   replay directories preserve earlier output. A BLOCKED prerequisite remains
   red. Use the independent model oracle before modifying expectations.
3. **Compiler source coverage.** `source_coverage.py` consumes actual LLVM
   profiles from an instrumented compiler and produces per-file weighted
   line, branch, region and function counts and optional annotated HTML.
   `v020-coverage.yml` builds the matching LLVM 20 compiler, measures the
   target suite and legacy CTest suite separately, and merges their profiles
   for a union report. This workflow runs when the coverage infrastructure
   changes on the feature branch, and can also be dispatched when available.
   It records test exit codes and returns red for failed acceptance even if
   coverage generation succeeds. A source file with no mapping is listed
   explicitly. The scope is `compiler/src`; it excludes external LLVM code,
   generated native programs and Vaqrin library code. Library API/failure
   coverage must be evaluated by its own tests, not this percentage.

Example from a **complete** checkout with the matching LLVM toolchain installed:

```sh
cmake -S compiler -B build/coverage -G Ninja \
  -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_COMPILER=clang++ \
  -DCMAKE_C_COMPILER=clang -DLLVM_DIR="$(llvm-config --cmakedir)" \
  '-DCMAKE_CXX_FLAGS=-fprofile-instr-generate -fcoverage-mapping' \
  -DBUILD_TESTING=ON
cmake --build build/coverage --parallel 2
mkdir -p build/coverage/raw-target
# Preserve and inspect the exit status independently; do not hide a red run.
LLVM_PROFILE_FILE="$PWD/build/coverage/raw-target/%4m.profraw" \
  python3 compiler/tests/tdd/run.py --compiler build/coverage/vaqc \
  --suite normative --jobs 2 --output build/coverage/target-results
python3 compiler/tests/tdd/source_coverage.py --binary build/coverage/vaqc \
  --profiles build/coverage/raw-target --label target-normative \
  --commit "$(git rev-parse HEAD)" --output build/coverage/source-report --html
```

The source-coverage runner's unit tests verify weighted aggregation, scope,
empty/invalid profiles and missing mappings. The collection command was also
smoke-tested locally against an actually instrumented small C executable;
that result is evidence about the harness only, not vaqc. The TDD and coverage
workflows must still run against the full repository and project LLVM version.

### Before calling coverage sufficient

Do not choose a passing percentage from the number of test cases. First obtain
an actual red baseline on the target commit and review uncovered branches in
parser, body, expressions, patterns, generic/interface dispatch, numeric,
CTFE, generator and driver. A test that only fails an earlier prerequisite
cannot verify a later branch. Close BLOCKED prerequisites, then inspect
coverage again. Every normative contract and each known critical negative
must pass, including both target optimization levels for runtime cases. Review
uncovered error and cleanup paths and record justified exclusions rather than
asserting 100% compiler coverage. Proposed contracts require ratification and
promotion before they become release gates.

Remaining explicit gaps: deterministic typed partial-overlap rejection (SW10)
and exact zero-size storage identity where distinguishable; comprehensive
cross-platform and freestanding/embedded execution; sanitizer and mutation
measurement against the migrated compiler; full allocation/short I/O failure
injection for every public API (the new fixtures cover selected critical
points); remaining editor protocol operations; performance budgets based on
measured results. Do not invent diagnostics, run potentially undefined
accesses, or turn these gaps into passing placeholder tests. The existing old
regression suite remains in place until a deliberate, reviewed migration.

## Independent semantic audit

`semantic_audit.py` is a separate 81-case oracle pinned to the accepted v0.2.0 semantics. It runs in addition to this manifest on normative/all CI, even if the primary target suite is red. The rationale, expected results and migration order are in [compiler-quality-plan.md](../../../docs/v0.2.0/compiler-quality-plan.md).

```sh
python3 compiler/tests/tdd/semantic_audit.py --self-test
python3 compiler/tests/tdd/semantic_audit.py --list
python3 compiler/tests/tdd/semantic_audit.py --compiler /path/to/installed/vaqc --jobs 2 --output build/semantic-audit
```

`--strict-ids` is a future stronger gate requiring diagnostic ID and phase. Current compatibility regex/line checks are not precise span evidence. `TRAP_SIGNAL_ONLY` is incomplete evidence and returns failure, not PASS. Negative controls are checked but never executed. CI uploads independent reports alongside target results. Follow AGENTS.md when changing tests.
