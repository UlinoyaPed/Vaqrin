# Vaqrin v0.2.0 — approved language decision ledger

**Status:** ratified target, not a claim that the compiler or standard library has migrated. The normative specification and grammar must agree with these decisions. When adding or changing a decision, record the explicit user approval and scope; do not infer unrelated restrictions.

| ID | Decision | Scope / non-goals |
| --- | --- | --- |
| ADR-001 | Single-layer member autodereference for *T, *const T and ^T | Per dot; Box own names shadow payload names even on mismatch. No automatic whole-value argument conversion, indexing, ownership transfer or wrapper unwrap. Explicit * remains. |
| ADR-002 | One loop keyword: for | Conditional, three-part, infinite, iteration, pattern matching. No while/loop statement; condition grouping allowed, whole three-part parentheses forbidden. |
| ADR-003 | Move requires Movable, independently of Copyable | Complete writable initialized owning place; actual source invalidation, no copy hook. Applies to parameters, closures, methods, capture and explicit move. Pinned, borrowed and ordinary partial places rejected. |
| ADR-004 | Direct finite Optional/Result composition | Any type position and finite nesting; aliases optional, no automatic flattening, postfix unwraps one layer. |
| ADR-005 | Unified consuming Box extraction | Named receiver (move box).intoInner(); no implicit consumption, same rules as other move methods. Box const/ownership permission semantics unchanged. |
| ADR-006 | for let | Reevaluate and match once per iteration, terminate on mismatch; scoped bindings and cleanup, continue reevaluates. Reuses if let, does not grant implicit ownership. |
| ADR-007 | Bare binding and underscore exhaustiveness | Both match remaining values, bare name binds; named constant needs =. No switch else. |
| ADR-008 | No general partial move expansion yet | Keep existing controlled direct-field exception in consuming bodies; defer wider partial move design. |
| ADR-009 | Align comptime declarations | Existing documented comptime const only, globally and locally. No new comptime mutable storage. Ordinary global/local var retained. |
| ADR-012 | One canonical source format (gofmt-style) | Approved 2026-12-08. Compiler owns the style, CLI and LSP agree; no per-user style switches. Exact layout policy and preservation requirements in canonical-format.md. This is a tooling decision, not a language/ABI change. |
| ADR-011 | Nonempty structural tuples, including singleton; explicit construction | Approved 2026-12-08 (option C). (T,), (x,), (p,) and core.Tuple<Ts...>, core.Tuple<Ts...>(...), core.Tuple(...) share tuple identity and ownership. No empty tuple or implicit scalar conversion. Explicit construction and pack expansion require implementation; other typed-I/O details remain a proposal. |
| ADR-013 | Unified constructor spelling and standard-library API direction | Approved by the user's 2026-12-09 request to apply the preceding API review. Supersedes the lowercase tuple factory in ADR-011: infer through core.Tuple(...). Generic class constructor inference, homogeneous packs, explicit copy/move arguments, and the value-first container API are target work, not implemented guarantees. Detailed contracts and staging in stdlib-api-v2.md. |
| ADR-010 | Aggregate class initialization; no struct | Approved 2026-12-07. Classes without init support T{fields} and contextual {fields}; empty lists when every field has a default or none exist. Nominal identity, visibility, declaration-order initialization, ownership and direct construction remain. No new heap syntax. |

The 2026-12-06 review explicitly approved ADR-003–008 and requested fixing inconsistent rules. ADR-001–002 restore earlier decisions; ADR-009 resolves a grammar-only discrepancy against the existing binding specification. Historical v0.1.x records are kept as historical evidence. Any later reversal needs an explicit new decision, synchronized specification, grammar, examples, tests and migration notes.
