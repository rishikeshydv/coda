# Milestone 2, part 2: remaining crates, tooling and local setup

Scope: the rest of "Rust workspace and operational foundation" in
docs/MILESTONES.md that needs no network and no external crates.

## Steps
- Create `crates/jobs/src/lib.rs` as a library crate with its own `Cargo.toml`, added to the workspace
- Create `crates/indexing/src/lib.rs` as a library crate with its own `Cargo.toml`, added to the workspace
- Create `crates/analysis/src/lib.rs` as a library crate with its own `Cargo.toml`, added to the workspace
- Create `rustfmt.toml` with the formatting rules
- Create `deny.toml` for dependency checks
- Create `.github/workflows/ci.yml` that runs formatting, clippy and tests
- Create `docker-compose.yml` for the graph store, the application database and artifact storage
- Create `docs/LOCAL_SETUP.md` explaining how to start the local stack
- Add `test_from_env_uses_defaults` in `crates/shared/src/lib.rs`
- Add `LogLevel` to `crates/shared/src/lib.rs` parsing the `log_level` setting into a typed value
- Wire `LogLevel` into `AppConfig` in `crates/shared/src/lib.rs`
- Run `cargo test --workspace --offline` and confirm it passes
- Run `cargo clippy --workspace --offline -- -D warnings` and confirm it passes
- Run `cargo fmt --check` and confirm it passes
