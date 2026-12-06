# Repository engineering policy

On the v0.2.0 development branch, use docs/v0.2.0/specification-draft.md and grammar.ebnf as the target language contract; use design.md and semantic-edge-cases.md for rationale and combinations. Historical v0.1.x documentation describes released versions. Unratified proposals must remain separate from normative requirements. Read docs/v0.2.0/compiler-quality-plan.md before changing compiler semantics.

## Implementation

- Fix the general semantic rule, not a particular fixture or AST spelling. Do not hard-code file names, case IDs, identifiers, constant examples, diagnostic outputs, or test-only successful paths.
- Reuse one authority for each type capability, value category, place, ownership transfer, access permission and call contract. Distinguish internal relocation from source move. Keep LLVM generation separate from semantic decisions incrementally.
- Do not restore removed source grammar (including explicit reference types, independent reference expressions and from) to keep old tests green. Migrate the standard library, examples, tooling, formatter and legacy tests to the ratified syntax while retaining their behavioral oracles.
- No hidden global exclusivity, noalias, or mandatory proof of unknown raw pointer validity. Reject definite illegal accesses, ownership/type violations and known local escapes; unknown provenance may be audited separately. Do not weaken definite checks under unsafe.
- Changes to the language contract require an explicit design decision, synchronized specification, grammar, examples and tests. Record approved decisions and their precise scope in docs/v0.2.0/decisions.md. Do not expand a scoped decision (for example no argument autodereference) into unrelated syntax restrictions. Historical snapshots and legacy implementation/tests cannot override current decisions. Do not infer a new public constraint merely from a generic body operation.

## Tests and evidence

- Add a failing regression with an independent positive control before changing a semantic rule; include equivalent spellings and cross-feature cases. Keep the original regression until the implementation passes it.
- A negative fixture must fail at the intended phase, diagnostic identity and source span, not merely somewhere on the same line or in a dependent feature. Until stable IDs exist, report reason/span limitations; do not widen regexes to accept unrelated failures.
- Do not use xfail, skip, continue-on-error, fake outputs, no-op checks, changed expected results or silent fallbacks to hide implementation failures. BLOCKED, ERROR and TRAP_SIGNAL_ONLY are not PASS. Do not execute invalid or potentially undefined negative fixtures.
- Changes to test inputs/oracles must cite the ratified contract or an independently reproduced harness bug; preserve the original behavior under valid new syntax. Do not reduce the tested semantics to make an implementation pass.
- Run the manifest/harness self-tests, the independent semantic audit, normative target TDD and legacy CTest at the same commit. Preserve O0/O2 equality for defined behavior, Debug/Release and installed standard library checks. Coverage and mutation results are separate evidence, never substitutes for acceptance.
- Record the exact commit, build flags, real outcomes and remaining limitations. No claim of passing, implemented, or complete without the corresponding evidence. Report blocked work honestly.

## Incremental changes

Use small reviewable commits (tests, implementation, migration). Do not rewrite unrelated subsystems or modify unrelated branch history. Consult the quality plan for acceptance milestones and unresolved decisions.
