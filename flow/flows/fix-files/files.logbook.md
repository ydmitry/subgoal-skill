# Logbook: files

One row per file that a command must pass on. The flow's script hands rows out and checks them; agents record what they did and add files they find.

## Address

`~/.local/share/subgoal/flow/books/fix-files/<repository>/files.sqlite`, one for each repository. When the user moves this file, update the address here.

## Storage

SQLite: several workers write at the same time.

## Schema

```sql
CREATE TABLE files (
  id            TEXT PRIMARY KEY,            -- the file's path in the repository
  fix_status    TEXT CHECK (fix_status IN ('done', 'skip')),   -- what the agent said; NULL = pending
  fix_note      TEXT,                        -- the agent's evidence or reason; after a refused "done", the command's output
  fix_attempts  INTEGER NOT NULL DEFAULT 0,  -- counted when the script hands the row out, so a crash counts
  fix_verified  TEXT CHECK (fix_verified IN ('pass', 'fail'))  -- what the command said; only the script writes it
);
```

## Identity

The path. A file added twice stays one row.

## Partial rows

NULL. In `fix_status` it means pending and nothing else.

## Corrections

Patch in place. The history of a run is its journal.

## Stages

| Stage | Ready when | Action | Done | Terminal-skip | Parked |
|---|---|---|---|---|---|
| fix | `fix_verified IS NOT 'pass' AND fix_status IS NOT 'skip' AND fix_attempts < 3` | one worker makes the command pass | the command passes | `skip`, with a reason | 3 attempts used |

**Whose rows:** a run works on the files in its `--args`, and on those that agents add while it is at work, whether or not an earlier run had them. The other rows stay as they are: what they say comes from the command of an earlier run. Those still open are named in the result, in `not_asked`. A run without `files` takes every row.

## Queries

    sqlite3 -box <address> "SELECT id, fix_status, fix_verified, fix_attempts FROM files"
    sqlite3 -box <address> "SELECT id, fix_note FROM files WHERE fix_status = 'skip' OR (fix_attempts >= 3 AND fix_verified IS NOT 'pass')"

## Validation

A row is ready when the command passes on it in the files of the current run.

## Actions

No actions defined.

## Governance

- **Access:** agents write `fix_status` and `fix_note` and add rows; the script writes the rest.
- **Lifetime:** as long as the work on these files.
- **Conflict resolution:** SQLite transactions; one run hands rows out at a time.
- **Sunset rule:** delete it when every row passes on the main branch.
