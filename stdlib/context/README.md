# context

`context.background()` returns a context with no cancellation flag or deadline.
Use `withCancel()` to create a derived context and its `CancelHandle`.
`withDeadline(deadline)` and `withTimeout(duration)` also assign a deadline.
They keep the earlier of the new and inherited deadlines. These constructors
can fail when allocating their shared cancellation state. A timeout can also
fail if the clock or deadline calculation fails.

Calling `CancelHandle.cancel()` is idempotent. It cancels the associated
context and its descendants. Parent and sibling contexts keep their own
cancellation state. Contexts and handles can be copied and passed to native
threads. A copy observes the same cancellation flag. `child()` copies the
inherited state without allocating an independent flag.

Call `checkCancelled()` before starting work or at a cooperative checkpoint.
It reports `ContextError.Cancelled` for explicit cancellation and
`ContextError.DeadlineExceeded` when the effective deadline passes. If both
apply, it reports cancellation. `CancelHandle.isCancelled()` checks explicit
cancellation of the context or its ancestors. Use `Context.deadline()` to
pass the effective deadline to I/O that accepts one.

On GNU/Linux, `checkTaskCancelled(ctx)` also checks cancellation of the
current lightweight task, which reports `task.TaskError.Cancelled`.
The context flag is checked cooperatively. Waking blocked operations and
attaching typed request metadata remain part of the package design.

[Package source](context.vqr)
