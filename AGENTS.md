# AGENTS.md

## Comment and suppression contract

- Write a comment only to carry one of: a URL-backed external quirk, a Rust `// SAFETY:` note, an `@covers` / `ADR-` / `CONTRACT-` / `TD-` reference where the intent is non-obvious, public API docs for externally consumed libraries, a license header, or a build/codegen directive.
- Every suppression (`# noqa`, `type: ignore`, `#[allow(...)]`, etc.) must carry a human-readable reason; unreasoned suppressions are rejected.
- Never commit history narration, bead/task IDs, review-finding notes, decorative dividers, commented-out code, or TODOs without a linked issue.
- Gate: run `./scripts/check-comments.sh [base-ref]` (default `origin/main`); it runs the vendored `skills/helix/scripts/check-comments.py` (from DocumentDrivenDX/helix v0.31.0) against the merge base, and CI enforces it on pushes and pull requests.