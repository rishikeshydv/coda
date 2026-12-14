# Milestone 2 slice: Rust workspace skeleton

Scope: the first part of "Rust workspace and operational foundation" from
docs/MILESTONES.md. Standard library only, no network, no external crates.

## Steps
- Create `Cargo.toml` as a workspace whose members are the three crates below
- Add `AppConfig` to `crates/shared/src/lib.rs` with a `from_env()` constructor
- Add `GraphStore` to `crates/graph/src/lib.rs` with an `open()` constructor
- Add `health()` to `crates/api/src/lib.rs` returning the string "ok"
- Add `test_health_is_ok` in `crates/api/src/lib.rs`
- Wire `health()` into `main` in `crates/api/src/main.rs`
- Run `cargo fmt --check` and confirm it passes
- Run `cargo test --workspace --offline` and confirm it passes
- Run `cargo clippy --workspace --offline -- -D warnings` and confirm it passes
