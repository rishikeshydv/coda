# Milestone 3 slice: in-memory snapshot store

## Context

Milestone 3 ("Repository ingestion and source snapshots", `docs/MILESTONES.md:33`) asks
Dumbledore to capture the exact repository state used for analysis: immutable snapshots
identified by repository and commit, correct handling of deleted files and renames between
two commits, and ingestion state that tolerates duplicate events and failed-job retries.
Its verification step is to "ingest a fixture repository at two commits, reproduce each
snapshot, and verify duplicate events and a failed job retry yield the correct state".

Nothing in the workspace models any of this yet. `crates/jobs/src/lib.rs` is a placeholder
whose doc comment says the queue "arrives with repository ingestion (see milestone 3)", and
`crates/indexing` expects snapshots as its input but has no type to receive.

This slice builds the data model and its behaviour first, in memory, with no Git provider,
no object storage and no database. That keeps the rules that are easy to get wrong —
immutability, rename detection, idempotency, retry — testable with plain `cargo test` while
the provider and storage choices are still open. Standard library only, matching the
workspace's current zero-dependency state, so `cargo test --offline` works on a clean
checkout.

Out of scope for this slice, and left to later Milestone 3 work: Git provider credentials
and commit/PR metadata ingestion, excluded content (ignore rules), persistence to PostgreSQL
or object storage, and exposing indexing status over the API.

## Design

Four small modules in a new `crates/ingestion` library crate:

- **`snapshot`** — what a snapshot is made of. Content identity comes from a 64-bit FNV-1a
  hash written by hand, so it is deterministic across toolchain versions (unlike
  `DefaultHasher`) and cheap enough to compare per file. Paths are `String`, not `PathBuf`:
  repository paths are slash-separated regardless of the host OS.
- **`diff`** — changes between two snapshots. A rename is detected as a path that left the
  base and a path that entered the head carrying the *same* `ContentHash`; anything
  unmatched stays a plain delete or add.
- **`store`** — the in-memory map from `SnapshotId` to `Snapshot`. Immutability and
  idempotency are the same rule seen from two sides: re-inserting an identical snapshot is a
  harmless no-op, while re-inserting a *different* snapshot under an id already present is a
  conflict error rather than an overwrite.
- **`job`** — per-snapshot ingestion state, so a retry after a failure continues the same job
  instead of starting a parallel one. Snapshots are assembled completely before insertion,
  so a job that dies mid-run leaves no partial snapshot behind and the retry cannot duplicate
  state.

Follow the conventions already in `crates/shared/src/lib.rs` and `crates/graph/src/lib.rs`:
`//!` module docs, a doc comment on every public item, `#[must_use]` on constructors and
accessors, a `# Errors` section on every fallible function, error enums implementing
`Display` and `std::error::Error`, and unit tests in a `#[cfg(test)] mod tests` with
`use super::*;`.

## Steps

### Create the crate

- Create `crates/ingestion/Cargo.toml` declaring package `dumbledore-ingestion` with
  `version.workspace = true`, `edition.workspace = true`, `license.workspace = true` and an
  empty `[dependencies]`, matching `crates/graph/Cargo.toml`.
- Add `"crates/ingestion"` to the `members` list in `Cargo.toml`, between `"crates/indexing"`
  and `"crates/jobs"` to keep the list alphabetical.
- Create `crates/ingestion/src/lib.rs` with a `//!` crate doc naming milestone 3 and the
  in-memory scope, the declarations `pub mod diff;`, `pub mod job;`, `pub mod snapshot;` and
  `pub mod store;`, and root re-exports `pub use diff::{FileChange, SnapshotDiff};`,
  `pub use job::{IngestionJournal, JobOutcome, JobState, JournalError};`,
  `pub use snapshot::{ContentHash, FileEntry, Snapshot, SnapshotError, SnapshotId};` and
  `pub use store::{IngestOutcome, SnapshotStore, SnapshotStoreError};`.

### Model the snapshot

- Create `crates/ingestion/src/snapshot.rs` holding the content-identity and snapshot types
  described in the next five bullets.
- Add `ContentHash` to `crates/ingestion/src/snapshot.rs` as a `pub struct ContentHash(u64)`
  deriving `Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash`, with
  `ContentHash::of(bytes: &[u8]) -> ContentHash`, a `fmt::Display` impl writing 16 lowercase
  hex digits, and a private `fn fnv1a_64(bytes: &[u8]) -> u64` using offset basis
  `0xcbf2_9ce4_8422_2325` and prime `0x0000_0100_0000_01b3`.
- Add `SnapshotId` to `crates/ingestion/src/snapshot.rs` as a `pub struct SnapshotId` with
  private `repository: String` and `commit: String`, deriving
  `Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash` so it can key a `BTreeMap`, plus
  `SnapshotId::new(repository: &str, commit: &str) -> Result<SnapshotId, SnapshotError>`
  rejecting blank values, accessors `SnapshotId::repository` and `SnapshotId::commit`, and a
  `fmt::Display` impl writing `repository@commit`.
- Add `FileEntry` to `crates/ingestion/src/snapshot.rs` as a `pub struct FileEntry` with
  private `path: String`, `content: String` and `hash: ContentHash`, deriving
  `Debug, Clone, PartialEq, Eq`, plus
  `FileEntry::new(path: &str, content: &str) -> Result<FileEntry, SnapshotError>` rejecting a
  blank path and computing `hash` with `ContentHash::of`, and accessors `FileEntry::path`,
  `FileEntry::content` and `FileEntry::hash`.
- Add `Snapshot` to `crates/ingestion/src/snapshot.rs` as a `pub struct Snapshot` with private
  `id: SnapshotId` and `files: BTreeMap<String, FileEntry>`, deriving
  `Debug, Clone, PartialEq, Eq`, plus
  `Snapshot::new(id: SnapshotId, files: &[(&str, &str)]) -> Result<Snapshot, SnapshotError>`
  returning `SnapshotError::DuplicatePath` when a path repeats, and the accessors
  `Snapshot::id`, `Snapshot::file(path: &str) -> Option<&FileEntry>`,
  `Snapshot::paths() -> impl Iterator<Item = &str>` yielding paths in sorted order, and
  `Snapshot::file_count() -> usize`. Give `Snapshot` no mutating method at all — that absence
  is what makes a stored snapshot immutable.
- Add `SnapshotError` to `crates/ingestion/src/snapshot.rs` as a `pub enum SnapshotError` with
  variants `BlankRepository`, `BlankCommit`, `BlankPath` and `DuplicatePath { path: String }`,
  deriving `Debug, Clone, PartialEq, Eq` and implementing `fmt::Display` and
  `std::error::Error`.
- Add a `#[cfg(test)] mod tests` to `crates/ingestion/src/snapshot.rs` with
  `content_hash_is_stable_for_the_same_bytes`, `content_hash_differs_for_different_bytes`,
  `snapshot_id_rejects_a_blank_repository`, `snapshot_id_rejects_a_blank_commit`,
  `snapshot_new_rejects_a_duplicate_path` and `snapshot_exposes_files_in_path_order`.

### Diff two snapshots

- Create `crates/ingestion/src/diff.rs` with a `pub enum FileChange` whose variants are
  `Added { path: String }`, `Modified { path: String }`, `Deleted { path: String }` and
  `Renamed { from: String, to: String }`, deriving `Debug, Clone, PartialEq, Eq`.
- Add `SnapshotDiff` to `crates/ingestion/src/diff.rs` as a `pub struct SnapshotDiff` with a
  private `changes: Vec<FileChange>`, deriving `Debug, Clone, PartialEq, Eq`, plus
  `SnapshotDiff::between(base: &Snapshot, head: &Snapshot) -> SnapshotDiff` and the readers
  `SnapshotDiff::changes() -> &[FileChange]`,
  `SnapshotDiff::added_paths() -> Vec<&str>`, `SnapshotDiff::modified_paths() -> Vec<&str>`,
  `SnapshotDiff::deleted_paths() -> Vec<&str>` and
  `SnapshotDiff::renamed_paths() -> Vec<(&str, &str)>`.
- Add a private `fn detect_renames` to `crates/ingestion/src/diff.rs` that `SnapshotDiff::between`
  calls: walk the base-only paths in sorted order and pair each with the first not-yet-claimed
  head-only path carrying an equal `ContentHash`, emit those pairs as `FileChange::Renamed`,
  and leave every unpaired base-only path as `FileChange::Deleted` and every unpaired
  head-only path as `FileChange::Added`. Paths present in both snapshots become
  `FileChange::Modified` when their hashes differ and produce no change when they match.
  Sort the finished `changes` by the primary path (`path`, or `from` for a rename) so the
  result is deterministic, and say so in the doc comment.
- Add a `#[cfg(test)] mod tests` to `crates/ingestion/src/diff.rs` with
  `between_of_identical_snapshots_is_empty`,
  `between_reports_added_modified_and_deleted_paths`,
  `between_reports_a_rename_instead_of_a_delete_and_an_add`,
  `between_reports_a_delete_with_no_matching_content_as_deleted` and
  `between_pairs_renames_deterministically` (two files with identical content moved at once).

### Store the snapshots

- Create `crates/ingestion/src/store.rs` with a `pub struct SnapshotStore` holding a private
  `snapshots: BTreeMap<SnapshotId, Snapshot>`, deriving `Debug, Clone, Default, PartialEq, Eq`,
  with `SnapshotStore::new() -> Self`.
- Add `SnapshotStore::insert(&mut self, snapshot: Snapshot) -> Result<IngestOutcome, SnapshotStoreError>`
  to `crates/ingestion/src/store.rs`: a new id stores the snapshot and returns
  `IngestOutcome::Stored`; an id already present whose stored snapshot equals the new one
  returns `IngestOutcome::AlreadyStored` and changes nothing, which is what makes a duplicate
  ingestion event harmless; an id already present whose stored snapshot differs returns
  `SnapshotStoreError::ContentConflict` instead of overwriting.
- Add the readers `SnapshotStore::get(&self, id: &SnapshotId) -> Option<&Snapshot>`,
  `SnapshotStore::contains(&self, id: &SnapshotId) -> bool`,
  `SnapshotStore::snapshot_count(&self) -> usize` and
  `SnapshotStore::commits(&self, repository: &str) -> Vec<&str>` to
  `crates/ingestion/src/store.rs`.
- Add `SnapshotStore::diff(&self, base: &SnapshotId, head: &SnapshotId) -> Result<SnapshotDiff, SnapshotStoreError>`
  to `crates/ingestion/src/store.rs`, returning `SnapshotStoreError::UnknownSnapshot` when
  either id is absent and otherwise delegating to `SnapshotDiff::between`.
- Add `IngestOutcome` to `crates/ingestion/src/store.rs` as a `pub enum IngestOutcome` with
  variants `Stored` and `AlreadyStored`, deriving `Debug, Clone, Copy, PartialEq, Eq`.
- Add `SnapshotStoreError` to `crates/ingestion/src/store.rs` as a `pub enum SnapshotStoreError`
  with variants `ContentConflict { id: SnapshotId }` and `UnknownSnapshot { id: SnapshotId }`,
  deriving `Debug, Clone, PartialEq, Eq` and implementing `fmt::Display` and
  `std::error::Error`.
- Add a `#[cfg(test)] mod tests` to `crates/ingestion/src/store.rs` with
  `insert_stores_a_new_snapshot`, `insert_of_an_identical_snapshot_is_already_stored`,
  `insert_with_different_content_is_a_content_conflict`,
  `commits_lists_only_the_requested_repository` and `diff_rejects_an_unknown_snapshot`.

### Track ingestion jobs

- Create `crates/ingestion/src/job.rs` with a `pub enum JobState` whose variants are
  `Running { attempt: u32 }`, `Failed { attempt: u32, reason: String }` and
  `Succeeded { attempt: u32 }`, deriving `Debug, Clone, PartialEq, Eq`.
- Add `JobOutcome` to `crates/ingestion/src/job.rs` as a `pub enum JobOutcome` with variants
  `Started { attempt: u32 }`, `AlreadyRunning { attempt: u32 }` and `AlreadySucceeded`,
  deriving `Debug, Clone, PartialEq, Eq`.
- Add `IngestionJournal` to `crates/ingestion/src/job.rs` as a `pub struct IngestionJournal`
  holding a private `jobs: BTreeMap<SnapshotId, JobState>`, deriving
  `Debug, Clone, Default, PartialEq, Eq`, with `IngestionJournal::new() -> Self` and
  `IngestionJournal::state(&self, id: &SnapshotId) -> Option<&JobState>`.
- Add `IngestionJournal::begin(&mut self, id: &SnapshotId) -> JobOutcome` to
  `crates/ingestion/src/job.rs`: an unknown id records `JobState::Running { attempt: 1 }` and
  returns `JobOutcome::Started { attempt: 1 }`; a `JobState::Failed { attempt, .. }` records
  `JobState::Running { attempt: attempt + 1 }` and returns
  `JobOutcome::Started { attempt: attempt + 1 }`, which is how a retry continues the same job;
  a `JobState::Running { attempt }` returns `JobOutcome::AlreadyRunning { attempt }` and a
  `JobState::Succeeded` returns `JobOutcome::AlreadySucceeded`, in both cases leaving the
  state untouched so a duplicate event starts no second job.
- Add `IngestionJournal::fail(&mut self, id: &SnapshotId, reason: &str) -> Result<(), JournalError>`
  and `IngestionJournal::succeed(&mut self, id: &SnapshotId) -> Result<(), JournalError>` to
  `crates/ingestion/src/job.rs`, each moving a `JobState::Running { attempt }` to
  `JobState::Failed` or `JobState::Succeeded` with the same `attempt`, and returning
  `JournalError::NotRunning` for any other state.
- Add `JournalError` to `crates/ingestion/src/job.rs` as a `pub enum JournalError` with the
  variant `NotRunning { id: SnapshotId }`, deriving `Debug, Clone, PartialEq, Eq` and
  implementing `fmt::Display` and `std::error::Error`.
- Add a `#[cfg(test)] mod tests` to `crates/ingestion/src/job.rs` with
  `begin_starts_the_first_attempt`, `begin_after_a_failure_starts_the_next_attempt`,
  `begin_while_running_reports_already_running`,
  `begin_after_success_reports_already_succeeded` and
  `fail_rejects_an_id_with_no_running_job`.

### Cover the milestone verification end to end

- Create `crates/ingestion/tests/snapshot_store.rs` with a helper
  `fn fixture_snapshot(commit: &str, files: &[(&str, &str)]) -> Snapshot` that builds a
  snapshot of the fixture repository `acme/widgets`, and the constants `BASE_COMMIT` and
  `HEAD_COMMIT`.
- Add `two_commits_of_a_fixture_repository_reproduce_each_snapshot` to
  `crates/ingestion/tests/snapshot_store.rs`, ingesting the fixture at both commits and
  asserting each `SnapshotStore::get` returns exactly the files that commit was built with,
  so neither commit's content leaks into the other.
- Add `a_delete_and_a_rename_between_two_commits_are_reported_separately` to
  `crates/ingestion/tests/snapshot_store.rs`, where the head commit drops one file, moves a
  second to a new path with unchanged content and edits a third, then asserting
  `SnapshotStore::diff` reports one `FileChange::Deleted`, one `FileChange::Renamed` and one
  `FileChange::Modified` and no `FileChange::Added`.
- Add `duplicate_ingestion_events_leave_one_snapshot` to
  `crates/ingestion/tests/snapshot_store.rs`, inserting the same snapshot three times and
  asserting the outcomes are `IngestOutcome::Stored` then `IngestOutcome::AlreadyStored`
  twice, that `SnapshotStore::snapshot_count` is 1, and that a fourth insert with changed
  content fails with `SnapshotStoreError::ContentConflict` and leaves the stored snapshot
  unchanged.
- Add `a_failed_job_is_retried_without_duplicating_state` to
  `crates/ingestion/tests/snapshot_store.rs`, driving `IngestionJournal::begin` →
  `IngestionJournal::fail` with nothing inserted, asserting `SnapshotStore::contains` is
  false, then `IngestionJournal::begin` reporting `JobOutcome::Started { attempt: 2 }` →
  `SnapshotStore::insert` → `IngestionJournal::succeed`, and finally asserting
  `SnapshotStore::snapshot_count` is 1 and a further `IngestionJournal::begin` returns
  `JobOutcome::AlreadySucceeded`.

### Wire it into the workspace

- Leave `[workspace.dependencies]` in `Cargo.toml` alone: its comment records that a crate is
  listed there only once something depends on it, and nothing depends on `dumbledore-ingestion`
  in this slice, so adding it now would trip the unused-workspace-dependency warning that CI
  turns into an error.
- Add a `crates/ingestion` row reading "Repository ingestion and source snapshots" to the
  crate table in `docs/LOCAL_SETUP.md`, placed after the `crates/indexing` row.
- Add the new `dumbledore-ingestion` package entry to `Cargo.lock` by running
  `cargo build --workspace --offline`, and commit the updated lockfile.

### Verify

- Run `cargo fmt --all --check` and confirm it reports no diff.
- Run `cargo clippy --workspace --all-targets --offline -- -D warnings` and confirm it passes
  with no warnings.
- Run `cargo test --workspace --offline` and confirm it passes, including the four
  integration tests in `crates/ingestion/tests/snapshot_store.rs`.
- Run `cargo test -p dumbledore-ingestion --offline` and confirm every unit test in
  `snapshot`, `diff`, `store` and `job` passes.
