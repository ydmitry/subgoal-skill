# Logbook: unused

One row per thing that a tool says nothing uses. It remembers what has to stay and why, so that a later run does not ask again.

## Address

`~/.local/share/subgoal/flow/books/remove-dead-code/<repository>/unused.sqlite`, one for each repository.

## Schema

```sql
CREATE TABLE unused (
  id               TEXT PRIMARY KEY,          -- the tool's line, without line numbers
  remove_status    TEXT CHECK (remove_status IN ('done', 'skip')),   -- skip = it stays: in use after all, or the tests need it
  remove_note      TEXT,                      -- the evidence, or where it is used
  remove_attempts  INTEGER NOT NULL DEFAULT 0,
  remove_verified  TEXT CHECK (remove_verified IN ('pass', 'fail'))  -- what the command said: the tool lists it no more
);
```

## Stages

| Stage | Ready when | Done | Skip |
|---|---|---|---|
| remove | the tool lists it, fewer than 2 attempts | the tool lists it no more, and the tests pass | it is in use, with where |

## Queries

    sqlite3 -box <address> "SELECT id, remove_note FROM unused WHERE remove_status = 'skip'"

To have something looked at again: `DELETE FROM unused WHERE id = '...'`, between two runs.
