# ADR-A017: The database keeps the sensitivity labels

- Status: Accepted (built in A2)
- Date: 2026-12-11
- Builds on: ADR-A004 (the privacy locks), `alfred.core.labels`

## Context

Every privacy lock (ADR-A004) reads labels: public, personal, secret. A label
comes from provenance, never from a caller (§11.1), and what is derived from
several items carries the highest of their labels. If the application alone
kept these rules, one forgotten raise in one repository would leave a
personal row marked public, and the gateway would let it leave the box.

## Decision

The rules are the database's (migration m0001):

1. **A row's label is at least the label of every row it derives from.**
   - One parent of a kind (a segment, in its artifact): the child holds a
     copy of the parent's label in its foreign key,
     `(artifact_id, artifact_label) REFERENCES artifact (id, label)
     ON UPDATE CASCADE`. A trigger fills the copy when the row is made or
     moved, and raises the row's own label to it. A
     `CHECK (label >= artifact_label)` stands behind the trigger, and holds
     even with triggers off (`session_replication_role = replica`, a restore).
   - A row that is only its parent's (an embedding) has no label of its own:
     its label is the copy.
   - Many parents (a verdict, from its evidence): a link table raises what it
     supports when a link is made, and a cited row whose label rises raises
     everything it is cited by.
2. **A label only rises.** Lowering one is refused, never quietly undone:
   Postgres fires a table's triggers in the order of their names, so
   `<table>_never_falls` runs before `<table>_takes_parents_labels`.
   Declassification (lock 2) never edits a label: it writes a new, public spec.
3. **A rise flows on.** Raising a source raises its artifacts, their segments,
   embeddings, mentions and assertions, and the verdicts, attributes,
   relations and user facts that cite them, through the foreign keys'
   cascades and the link tables' triggers.
4. **Graph nodes keep their label on `node`.** Each facet (source, entity,
   proposition, user fact, decision) holds it in its `(id, node_kind, label)`
   key, so a node's label is changed in one place.
5. **What is the user's is never public**: the user's node, their facts,
   decisions, captures and corrections (`CHECK (label >= 'personal')`).
6. **Search takes a ceiling, with no default.** Each search filters by label
   in its WHERE clause, as the index is read (§6.2: filter first).

## Consequences

- A forgotten raise in Python cannot leak: the database raises the row, or
  refuses it.
- A test states each rule as a SQL query naming the rows that break it, and a
  property test builds random worlds, raises random labels, and finds none
  (5000 examples when the schema changes).
- Rows carry their parents' labels as extra columns. Inserts fill them by
  trigger, so repositories never pass them.
- Changing a facet's label directly is refused with a message that says to
  update `node`.

## Alternatives considered

- **Labels kept by the repositories alone.** One missed path breaks privacy,
  and nothing would notice.
- **Labels computed at query time**, by joining up to the sources. Filtered
  vector search needs the label on the row it reads, or the filter comes
  after the ranking, which §6.2 forbids.
- **Only CHECK constraints.** A CHECK can refuse a low label but cannot raise
  one, nor reach across tables when a parent rises.
