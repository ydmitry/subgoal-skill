# Logbook: bugs

One row per claimed bug: who proved it, what the user decided, and whether it is fixed. A later run neither reports nor proves it again.

## Address

`~/.local/share/subgoal/flow/books/prove-bugs/<repository>/bugs.sqlite`, one for each repository.

## Schema

```sql
CREATE TABLE bugs (
  id              TEXT PRIMARY KEY,           -- its short name, also in the path of its test
  file            TEXT,
  claim           TEXT,                       -- what is wrong, in the words of the agent that looked
  fails_when      TEXT,                       -- the input, what comes out, what should
  prove_status    TEXT CHECK (prove_status IN ('done', 'skip')),    -- what the agent said; skip = no bug, or no test can show it
  prove_note      TEXT,
  prove_attempts  INTEGER NOT NULL DEFAULT 0,
  prove_verified  TEXT CHECK (prove_verified IN ('pass', 'fail')),  -- what the command said: its test fails now, or passes after the fix
  fix_status      TEXT CHECK (fix_status IN ('done', 'skip')),      -- skip = the user set it aside, or the agent gave up
  fix_note        TEXT,
  fix_attempts    INTEGER NOT NULL DEFAULT 0,
  fix_verified    TEXT CHECK (fix_verified IN ('pass', 'fail'))     -- what the command said: its test passes
);
```

## Stages

| Stage | Ready when | Done | Skip |
|---|---|---|---|
| prove | not proved, fewer than 2 attempts | its test fails on the code as it is | the code is right, or no test can show it |
| fix | proved, and chosen by the user | its test passes, and the suite with it | set aside, or a test that was there before asks for the opposite |

## Queries

    sqlite3 -box <address> "SELECT id, file, prove_verified, fix_status, fix_verified FROM bugs"
    sqlite3 -box <address> "SELECT id, prove_note FROM bugs WHERE prove_status = 'skip'"

To have a bug that was set aside asked about again: `UPDATE bugs SET fix_status = NULL, prove_verified = NULL, prove_attempts = 0 WHERE id = '...'`.
