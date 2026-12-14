# Graph crate

## Steps
- Add `GraphStore::open()` to `crates/graph/src/lib.rs`
- Add `test_open_creates_store` in `crates/graph/tests/store.rs`
- Run `cargo test -p graph` and confirm it passes
- Run `cargo clippy --workspace -- -D warnings` and check it is clean
- Wire `GraphStore` into `Indexer::run` in `crates/index/src/lib.rs`
