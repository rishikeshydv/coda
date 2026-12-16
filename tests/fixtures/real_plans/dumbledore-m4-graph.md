# Milestone 4 slice — revision-scoped knowledge graph core in `crates/graph`

## Context

`docs/MILESTONES.md` milestone 4 ("Initial repository knowledge graph") has four completion bullets. Two of them — real parsing with Rust-compatible tooling, and persistence through a graph driver — need the workspace's first external dependencies (`tree-sitter`, a Neo4j driver), licence clearance against `deny.toml`, and a running database. The other two — stable entity identity with revision association and provenance, and querying one revision without mixing revisions — are pure domain rules that are cheap to settle now and expensive to get wrong later.

Today `crates/graph/src/lib.rs` is 71 lines: a `GraphStore` that validates a connection URL and nothing else. Its own doc comment says "No graph driver is selected yet (see milestone 4)". `crates/indexing/src/lib.rs` says it "writes the resulting files, definitions, imports and calls into the store owned by `dumbledore-graph`" — so the schema this slice defines is the contract `indexing` will write against, and milestone 6 will read through.

This slice follows the precedent `crates/ingestion` already set for exactly this situation: implement the invariant-bearing core in memory first, with no driver, because "the rules this crate enforces are the part worth settling first". The deliverable is an in-memory `RepositoryGraph` that accepts already-extracted facts, keys everything by revision, refuses to lose an edge it could not resolve, and exposes no way to query without naming a revision.

Outcome: milestone 4 bullets 1 and 4 are done and tested; bullets 2 and 3 become "swap the fact source and add a persistence backend behind this schema" rather than "design the schema".

**Scope boundary:** std only, no new dependencies, no network, no parsing. `crates/graph/Cargo.toml` keeps its empty `[dependencies]` — adding anything there is out of scope for this slice.

## Design decisions

**Revision identity is new, not reused.** `crates/ingestion/src/snapshot.rs` already has `SnapshotId { repository, commit }`, which is structurally the same pair. This slice defines its own `RevisionId` instead, because reusing `SnapshotId` would make `dumbledore-graph` depend on `dumbledore-ingestion` (a new `[workspace.dependencies]` entry) and would force graph constructors to return `SnapshotError` — an ingestion error — for graph validation failures, against the one-error-enum-per-module convention. The graph also needs to name revisions that were never snapshotted. If you would rather pay the coupling to avoid two near-identical types, say so before step 2 — it changes `revision.rs` only.

**Revision is the outer map key, not a field to filter on.** `RepositoryGraph` stores `BTreeMap<RevisionId, BTreeMap<EntityId, Entity>>`. Mixing two revisions is not a bug to be avoided by careful filtering; it is unrepresentable, because a query first has to pick a revision map. `BTreeMap` throughout, matching ingestion's deterministic-ordering convention.

**Uncertainty lives in the edge, not beside it.** An edge's target is part of its `Resolution`, so there is no state where an edge exists with a silently missing target. `Resolution::targets()` returns one target when resolved, every candidate when uncertain, and nothing when unresolved — so traversal is uniform and nothing is dropped.

**Entity ids carry no commit.** `EntityId` is `kind` plus a canonical qualifier derived from path and name only. The same definition at two revisions has the same id; the per-revision `Entity` record is what carries the revision and the line span. Call sites use an occurrence index rather than a line number so an id survives a shifted line.

## Steps

- Create `crates/graph/src/connection.rs` by moving the existing `GraphStore`, `GraphStoreError`, its `fmt::Display` and `Error` impls, and its two tests (`open_keeps_the_connection_url`, `open_rejects_a_blank_url`) verbatim out of `crates/graph/src/lib.rs`, so `lib.rs` becomes declarations and re-exports only, matching `crates/ingestion/src/lib.rs`.

- Create `crates/graph/src/revision.rs` with `RevisionId` (private `repository: String`, `commit: String`; `RevisionId::new`, `RevisionId::repository`, `RevisionId::commit`, `fmt::Display` as `{repository}@{commit}`, deriving `Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash`), `SourceSpan` (private `start_line: u32`, `end_line: u32`; `SourceSpan::new`, `SourceSpan::start_line`, `SourceSpan::end_line`, `SourceSpan::line_count`, `fmt::Display` as `{start_line}-{end_line}`), `Provenance` (private `path: String`, `span: SourceSpan`; `Provenance::new`, `Provenance::path`, `Provenance::span`, `fmt::Display` as `{path}:{span}`), and `RevisionError` with variants `BlankRepository`, `BlankCommit`, `BlankPath`, `ZeroLine`, `BackwardSpan { start_line: u32, end_line: u32 }` plus hand-written `fmt::Display` and empty `impl Error`.

- Add to `crates/graph/src/revision.rs` an inline `#[cfg(test)] mod tests` with `revision_id_rejects_a_blank_repository`, `revision_id_rejects_a_blank_commit`, `revision_id_displays_repository_at_commit`, `source_span_rejects_line_zero`, `source_span_rejects_an_end_before_its_start`, `provenance_rejects_a_blank_path`, and `provenance_displays_path_and_span`.

- Create `crates/graph/src/entity.rs` with `EntityKind` (variants `File`, `Definition`, `Import`, `Call`, `Test`; `EntityKind::as_str` returning `"file"`, `"definition"`, `"import"`, `"call"`, `"test"`; `fmt::Display`; deriving `Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash`), `EntityId` (private `kind: EntityKind`, `qualifier: String`; constructors `EntityId::file`, `EntityId::definition`, `EntityId::import`, `EntityId::call`, `EntityId::test`; accessors `EntityId::kind`, `EntityId::qualifier`; `fmt::Display` as `{kind}:{qualifier}`), `Entity` (private `id: EntityId`, `revision: RevisionId`, `provenance: Provenance`; infallible `Entity::new`; accessors `Entity::id`, `Entity::revision`, `Entity::provenance`), and `EntityError` with variants `BlankPath`, `BlankName`, `BlankTarget`, `BlankCallee` plus `fmt::Display` and empty `impl Error`.

- Add to `crates/graph/src/entity.rs` doc comments pinning the canonical qualifier format for each constructor — `EntityId::file` is `{path}`, `EntityId::definition` is `{path}::{name}`, `EntityId::import` is `{path}->{target}`, `EntityId::test` is `{path}::{name}`, and `EntityId::call` is `{caller_qualifier}->{callee}#{occurrence}` — and state that no qualifier contains a commit, which is what makes an id stable across revisions.

- Add to `crates/graph/src/entity.rs` an inline `#[cfg(test)] mod tests` with `entity_id_is_stable_for_the_same_definition`, `entity_id_differs_between_kinds`, `entity_id_for_a_call_distinguishes_repeated_call_sites`, `entity_id_rejects_a_blank_name`, and `entity_keeps_its_revision_and_provenance`.

- Create `crates/graph/src/edge.rs` with `EdgeKind` (variants `Contains`, `Imports`, `Calls`, `Tests`; `EdgeKind::as_str` returning `"contains"`, `"imports"`, `"calls"`, `"tests"`; `fmt::Display`) and `Resolution` (variants `Resolved { target: EntityId }`, `Uncertain { candidates: Vec<EntityId>, reason: String }`, `Unresolved { reference: String, reason: String }`; methods `Resolution::targets` returning `&[EntityId]` via `std::slice::from_ref` for the resolved case, `Resolution::is_resolved`, `Resolution::reason`, `Resolution::as_str` returning `"resolved"`, `"uncertain"`, `"unresolved"`).

- Add to `crates/graph/src/edge.rs` the `Edge` struct (private `kind: EdgeKind`, `from: EntityId`, `revision: RevisionId`, `provenance: Provenance`, `resolution: Resolution`) with constructors `Edge::resolved`, `Edge::uncertain` and `Edge::unresolved`, accessors `Edge::kind`, `Edge::from`, `Edge::revision`, `Edge::provenance`, `Edge::resolution`, `Edge::targets`, and `EdgeError` with variants `NoCandidates`, `SingleCandidate`, `BlankReason`, `BlankReference` plus `fmt::Display` and empty `impl Error`; `Edge::uncertain` rejects an empty candidate list with `EdgeError::NoCandidates` and a one-candidate list with `EdgeError::SingleCandidate` so uncertainty can never be claimed where there is none.

- Add to `crates/graph/src/edge.rs` an inline `#[cfg(test)] mod tests` with `resolved_edge_has_exactly_one_target`, `uncertain_edge_keeps_every_candidate`, `uncertain_edge_rejects_a_single_candidate`, `uncertain_edge_rejects_an_empty_candidate_list`, `unresolved_edge_keeps_the_reference_text`, and `unresolved_edge_rejects_a_blank_reason`.

- Create `crates/graph/src/graph.rs` with `RepositoryGraph` (private `entities: BTreeMap<RevisionId, BTreeMap<EntityId, Entity>>`, `edges: BTreeMap<RevisionId, Vec<Edge>>`; deriving `Debug, Clone, Default, PartialEq, Eq`; `RepositoryGraph::new` delegating to `Self::default`), the mutators `RepositoryGraph::insert_entity` and `RepositoryGraph::insert_edge`, the readers `RepositoryGraph::revisions` and `RepositoryGraph::view`, and `GraphError` with variants `ConflictingEntity { id: EntityId, revision: RevisionId }`, `UnknownEndpoint { id: EntityId, revision: RevisionId }` and `UnknownRevision { revision: RevisionId }` plus `fmt::Display` and empty `impl Error`.

- Add to `crates/graph/src/graph.rs` the insertion rules: `RepositoryGraph::insert_entity` files the entity under `entity.revision()`, accepts a byte-identical re-insert idempotently and returns `GraphError::ConflictingEntity` when the same `EntityId` is already present at that revision with different provenance; `RepositoryGraph::insert_edge` returns `GraphError::UnknownEndpoint` when `edge.from()` or any id in `edge.targets()` is not an entity at `edge.revision()`, which is where a cross-revision endpoint is caught, and otherwise appends to that revision's edge list so an unresolved edge with no target is still stored.

- Add to `crates/graph/src/graph.rs` `RepositoryGraph::view(&self, revision: &RevisionId) -> Result<RevisionView<'_>, GraphError>`, returning `GraphError::UnknownRevision` for a revision that was never indexed rather than an empty view, so an unindexed revision is reported instead of served as complete.

- Add to `crates/graph/src/graph.rs` an inline `#[cfg(test)] mod tests` with `insert_entity_is_idempotent_for_an_identical_entity`, `insert_entity_rejects_conflicting_provenance`, `insert_edge_rejects_an_endpoint_from_another_revision`, `insert_edge_accepts_an_unresolved_edge_without_a_target`, `view_rejects_an_unindexed_revision`, and `revisions_are_listed_in_sorted_order`.

- Create `crates/graph/src/query.rs` with `RevisionView<'a>` (private `revision: &'a RevisionId`, `entities: &'a BTreeMap<EntityId, Entity>`, `edges: &'a [Edge]`; a `pub(crate) fn new` that is the only way to build one, so `RepositoryGraph::view` is the sole public entry and no caller can assemble a view spanning two revisions) and the query methods `RevisionView::revision`, `RevisionView::entity`, `RevisionView::entities_of_kind`, `RevisionView::entity_count`, `RevisionView::outgoing`, `RevisionView::incoming`, `RevisionView::edges_of_kind`, `RevisionView::unresolved` and `RevisionView::tests_for`.

- Add to `crates/graph/src/query.rs` the resolution-aware behaviour: `RevisionView::incoming` matches any edge whose `Edge::targets` contains the given id, so an uncertain edge shows up for every candidate; `RevisionView::unresolved` yields every edge where `Resolution::is_resolved` is false, covering both uncertain and unresolved; `RevisionView::tests_for` walks `EdgeKind::Tests` edges incoming to a definition and returns the `Entity` of each test.

- Add to `crates/graph/src/query.rs` an inline `#[cfg(test)] mod tests` with `view_only_sees_entities_of_its_own_revision`, `outgoing_returns_edges_in_insertion_order`, `incoming_matches_uncertain_candidates`, `unresolved_lists_uncertain_and_unresolved_edges`, and `tests_for_returns_the_covering_tests`.

- Wire `crates/graph/src/lib.rs` to declare `pub mod connection;`, `pub mod edge;`, `pub mod entity;`, `pub mod graph;`, `pub mod query;` and `pub mod revision;` and re-export flat in the ingestion style: `pub use connection::{GraphStore, GraphStoreError};`, `pub use edge::{Edge, EdgeError, EdgeKind, Resolution};`, `pub use entity::{Entity, EntityError, EntityId, EntityKind};`, `pub use graph::{GraphError, RepositoryGraph};`, `pub use query::RevisionView;`, `pub use revision::{Provenance, RevisionError, RevisionId, SourceSpan};`.

- Add to the `crates/graph/src/lib.rs` crate doc comment that `RepositoryGraph` holds the graph in memory and is fed already-extracted facts, that no parser and no graph driver are wired yet, and that `GraphStore` still only validates a connection URL — the documented driver limitation milestone 4 asks for.

- Create `crates/graph/tests/repository_graph.rs` whose `//!` doc reads "The milestone 4 verification, end to end: index a fixture with cross-file calls, tests, ambiguous references, and two revisions, and check that entities, edges and source locations match the labelled expectations without mixing revisions.", importing only from the crate root re-exports via `use dumbledore_graph::{...}`.

- Add to `crates/graph/tests/repository_graph.rs` the fixture constants `REPOSITORY` (`"acme/widgets"`), `BASE_COMMIT` and `HEAD_COMMIT` as 40-character SHA-shaped strings, and the helpers `fn revision(commit: &str) -> RevisionId`, `fn span(start_line: u32, end_line: u32) -> Provenance` and `fn fixture_graph() -> RepositoryGraph` building both revisions with a cross-file resolved call, a test covering a definition, one ambiguous reference with two candidates, and one unresolvable reference.

- Add to `crates/graph/tests/repository_graph.rs` the tests `indexes_a_fixture_revision_with_files_definitions_imports_calls_and_tests`, `entity_identities_are_stable_across_two_revisions`, `provenance_points_at_the_exact_path_and_line_span`, `records_an_ambiguous_reference_as_uncertain_with_its_candidates`, `records_a_missing_reference_as_unresolved_with_its_reference_text`, `a_view_never_mixes_entities_from_two_revisions`, and `querying_an_unindexed_revision_reports_it_instead_of_returning_nothing`.

- Create `docs/GRAPH_SCHEMA.md` documenting the five `EntityKind` values and their canonical `EntityId` qualifier formats, the four `EdgeKind` values, the three `Resolution` states and when each is recorded, the rule that every `Entity` and `Edge` carries a `RevisionId` and a `Provenance`, and a "Limitations" section stating that the graph is in memory only, that facts are supplied by the caller rather than parsed, and that no graph driver is selected.

## Verification

- Run `cargo fmt --all --check` and confirm it passes.
- Run `cargo clippy --workspace --all-targets -- -D warnings` and confirm it passes.
- Run `cargo test --workspace --offline` and confirm it passes.
- Run `cargo test --package dumbledore-graph --test repository_graph --offline` and confirm all seven milestone-verification tests pass.

CI (`.github/workflows/ci.yml`) sets `RUSTFLAGS: -D warnings` workflow-wide, so an unused import or a dead `pub(crate)` helper in the new modules fails `cargo test` as well as clippy.
