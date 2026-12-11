# ADR-A016: Row ids are UUIDv7, made by Alfred before the row is written

- Status: Accepted (built in A2)
- Date: 2026-12-11

## Context

The plan's §5.3 said "ULID keys". Every row needs an id that:
- sorts by when it was made, so that B-tree indexes stay compact and an id
  tells when its row was born;
- can be made before the row is written, so that one transaction can link
  rows that do not yet exist (a source, its node, its capture);
- is a type Postgres knows, and indexes as 16 bytes.

## Decision

- **UUIDv7** (RFC 9562): 48 bits of Unix milliseconds, then 12 bits of the
  millisecond's fraction (the RFC's method 3, as Postgres 18's `uuidv7()`
  does), then 62 random bits. Stored as `uuid`.
- **Made in Python** (`alfred.core.ids.uuid7`), since Python 3.13 has no
  `uuid.uuid7`. Within a process ids only increase, even when the clock steps
  back: a stamp at or below the last one becomes the last one plus one.
- **No database default.** Every insert gives its id, so that no path makes
  ids two ways.

## Consequences

- `created_at(id)` reads when a row was made, exactly to the millisecond.
- Ids from two processes in the same millisecond are kept apart by their 62
  random bits, not ordered between processes: order within a process is all
  that is promised.
- Python 3.14's `uuid.uuid7` can replace the module when Alfred moves to it,
  after checking that it keeps the same monotonic rule.

## Alternatives considered

- **ULID.** The same layout in spirit, but a text form Postgres does not know:
  it would be stored as `uuid` anyway, or as 26 characters.
- **Postgres's own `uuidv7()`** as a column default. Ids would exist only
  after an insert's round trip, and Alfred's development Postgres (16, A2)
  has no such function.
- **bigint sequences.** Ids made only by the database, guessable, and they
  tell nothing of when.
