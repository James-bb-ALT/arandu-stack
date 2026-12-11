# Docker build failure: stale NLU `Cargo.lock` — diagnosis and fix

Date: 2026-12-09. Log: Home Assistant supervisor updating app
`dce6a02a_arandu_stack`, 2026-12-09 14:42 -03 (uploaded
`logs-3_0_dhzh.txt`).

## The failure

```
[nlu_builder 4/4] RUN cargo build --manifest-path engine/Cargo.toml --locked --offline --release
error: cannot update the lock file /build/engine/Cargo.lock because --locked was passed to prevent this
ERROR: process ... did not complete successfully: exit code: 101
```

The failing step is in `arandu_stack/Dockerfile` (stage `nlu_builder`,
`rust:1.98.0-alpine3.22`), which copies only
`rootfs/modules/arandu_nlu/rootfs/src/addon/` to `/build`. The add-on's own
`addon/Dockerfile` runs the same command on the same files, so it would fail
identically.

## Root cause

Two lock files exist for the same package, and only one of them was kept in
sync when the engine version was bumped 0.7.1 → 0.7.2 (PR #32, merged into
main as `e43d0c4` "fix: consolidate PRs #31, #32, #33 and release v11.4.8"):

| File | `local-nlu` version | Status |
|---|---|---|
| `arandu_nlu/rootfs/src/Cargo.lock` (workspace lock) | 0.7.2 | in sync |
| `arandu_nlu/rootfs/src/addon/engine/Cargo.lock` | 0.7.1 | **stale** |

The repo has a workspace at `arandu_nlu/rootfs/src/Cargo.toml`
(`members = ["addon/engine"]`). Every build and test run inside the repo
resolves through the workspace and therefore uses `src/Cargo.lock` — the
stale `engine/Cargo.lock` is never consulted there, so the drift was
invisible locally and in `cargo metadata --locked` / `cargo build --locked`
run from the repo. The Docker build strips the workspace away (it copies
only `addon/`), the engine becomes a standalone package, and cargo then
uses the stale `engine/Cargo.lock` — which fails under `--locked`.

## Evidence (all with cargo 1.98.0, the same version as the Docker builder)

| State | Command | Result |
|---|---|---|
| main `c462621` (repo/workspace) | `cargo build --locked --offline --release` | PASS (uses `src/Cargo.lock` 0.7.1) |
| PR #32 `23480aa` (repo/workspace) | same | PASS (uses `src/Cargo.lock` 0.7.2) |
| main `e43d0c4` (repo/workspace) | same | PASS (uses `src/Cargo.lock` 0.7.2) |
| PR #34 branch `feat/stt-cancel-feedback` (`db4042c6`, via GitHub) | `Cargo.toml` 0.7.1 / `Cargo.lock` 0.7.1 | in sync — not the culprit (its lock blob SHA `7d1ecd39…` is identical to main's old lock) |
| `e43d0c4` addon copied standalone (exactly what Docker sees) | same command | **FAIL exit 101, byte-identical error to the log** |
| Standalone copy, dependency requirement changed (`serde =1.0.229`) | same command | FAIL exit 101, but a *different* error ("failed to select a version…") — rules out a dependency drift |
| Standalone copy, `Cargo.lock` deleted | same command | FAIL exit 101, but "cannot *create* the lock file" — rules out a missing lock |
| Standalone copy, extra vendored dep added without lock update | same command | FAIL exit 101, exact log error — confirms the error class is manifest/lock mismatch |
| Standalone copy with the fixed lock | same command | PASS (53 s) |

Two cargo quirks made this hard to see, both verified empirically:

- `cargo generate-lockfile` run inside the repo updates the *workspace*
  lock only; run against an existing stale `engine/Cargo.lock` it leaves the
  root-package version untouched. `cargo update --offline` run standalone is
  the command that actually moves `local-nlu` 0.7.1 → 0.7.2 in that file.
- `cargo metadata --locked` run inside the repo passes on the stale tree
  (workspace lock), so it is **not** a sufficient guard on its own — the
  guard must replicate the standalone Docker layout.

Note: Docker itself is not available in this sandbox, so the Alpine image
was not run; the reproduction used the same cargo 1.98.0 and the exact same
command and file layout the Dockerfile produces, and it reproduces the log
error verbatim (same message, same exit code 101).

## The fix (branch `fix/nlu-cargo-lock`, base `e43d0c4`)

1. Regenerated `arandu_stack/rootfs/modules/arandu_nlu/rootfs/src/addon/engine/Cargo.lock`
   with `cargo update --offline` run standalone. Diff: exactly one line,
   `local-nlu` 0.7.1 → 0.7.2. No dependency changes, no version bumps
   anywhere else. The workspace lock `src/Cargo.lock` already said 0.7.2
   and is untouched.
2. Added CI job `Job 1b — NLU Cargo.lock (standalone Docker layout)` to
   `.github/workflows/build.yml`: installs Rust 1.98.0, copies `addon/` to
   `/tmp/nlu-standalone` (no parent workspace, exactly like the Docker
   `COPY`), and runs
   `cargo metadata --manifest-path engine/Cargo.toml --locked --offline`.
   Verified: exit 101 on the stale lock, exit 0 on the fixed lock. The job
   is wired into the release gate (`Job 5`), so a stale lock blocks merge.
   No new third-party actions (uses preinstalled `rustup` on
   `ubuntu-latest`).

Deliberately **not** changed: the Dockerfiles (the `--locked` build is
correct and should stay strict), the engine version (already 0.7.2), the
workspace lock, and the consolidation release v11.4.8. An alternative
considered and rejected: making the Dockerfiles copy the workspace
(`src/Cargo.toml` + `src/Cargo.lock`) — more invasive and it would paper
over the two-lock divergence instead of fixing it.

## Verification

- Standalone Docker-layout build, fixed lock:
  `cargo build --manifest-path engine/Cargo.toml --locked --offline --release` → PASS (53 s).
- NLU Rust tests, workspace: `cargo test -p local-nlu --locked --offline`
  → **126 passed, 0 failed** (prior audits reported 62; the tree now has
  126 tests for this package, all green).
- CI workflow YAML parses (`yaml.safe_load` OK); guard commands verified
  manually on both the stale (exit 101) and fixed (exit 0) standalone
  copies.
- `git status` in the worktree shows only the two intended files.

## What this PR is / what it is not

- This is a fix on **main** (`e43d0c4`), not on PR #32 or PR #34: main
  itself is the stale tree and it is what the supervisor builds. PR #32's
  branch has the same stale engine lock, but that branch is already merged;
  PR #34's branch is in sync and untouched by this change.
- Suggested PR: `fix(nlu): regenerate stale engine Cargo.lock (0.7.1 → 0.7.2) and guard it in CI`,
  branch `fix/nlu-cargo-lock` → `main`, draft. Do not merge automatically.
- After merge, the supervisor update should be retried; no other action is
  needed on the HA host (no credentials, no config change).
- Still pending (out of scope here): the mini-PC / real-HA validation items
  already open on PRs #32–#34, and confirming the supervisor rebuild goes
  green on the merged tree.
