"""A follow-up: --feedback "words" starts a new run that takes the goal, the flags and the notes from an earlier run's
record. That record is only read. What counts as done, and whether the feedback was tested, is decided in loop.py."""
import json
import os
from pathlib import Path

from .loop import fingerprint, records_home, safe_workdir

KEEP = 2_000    # characters of the last review and of the last words that go on
OPTIONS = ("check", "judge", "protect", "allow", "only_allow", "model", "judge_model", "provider", "judge_provider", "same_session",
           "max_iterations", "max_minutes", "max_tokens")       # what a run saves and a follow-up starts from
BLOCK = """\
FEEDBACK FROM THE USER, who read the result of the work above
{text}

Do this now; where it and the text above differ, the feedback wins. If it breaks the check or needs a protected path, do not undo it: say so."""


def follow(parser, typed):
    """The arguments of the follow-up, with the record it follows in `after`. What is typed wins over what was saved. Refusals: ValueError."""
    args = parser.parse_args(typed)                             # what was typed, before the saved flags come in
    if not (args.feedback or "").strip():
        raise ValueError("--feedback is empty (and --run needs it)")
    workdir, accepted = safe_workdir(args.dir), {p.rstrip("/") for p in args.protect}
    saved = _earlier(workdir, args.run)
    if moved := [p for p, digests in saved["guarded"].items() if fingerprint(workdir, [p])[p] not in digests and p.rstrip("/") not in accepted]:
        raise ValueError(f"changed since the earlier run began: {', '.join(moved)}. If that is right, name it again: --protect {moved[0]}")
    parser.set_defaults(**saved["options"])
    args = parser.parse_args(typed)
    args.protect, args.allow = list(dict.fromkeys(args.protect)), list(dict.fromkeys(args.allow))   # argparse adds typed to saved
    args.goal = f"{saved['goal'].rstrip()}\n\n{BLOCK.format(text=args.feedback.strip())}"
    args.defaults = f"follows {saved['folder']}\n  check {args.check}\n  allow {args.allow}\n  protect {args.protect}\n"
    args.after = saved | {"carried": _carried(saved)}
    return args


def _earlier(workdir, run_id):
    """The record of run_id, or of the newest run. One that reached no step (refused, say) did nothing to follow."""
    found = [json.loads(f.read_text()) for f in sorted(records_home(workdir).glob("*/run.json"), reverse=True)]
    found = [r for r in found if r["dir"] == str(workdir)]                      # /a/b-c and /a/b/c share a records folder
    if live := [r["folder"] for r in found if r["status"] == "running" and _alive(r.get("pid"))]:
        raise ValueError(f"{live[0]} is still running: wait for it, or stop it first")
    found = [r for r in found if r["steps"] and run_id in (None, os.path.basename(r["folder"]))]
    if not found or "options" not in found[0]:
        raise ValueError(f"{found[0]['folder']} was recorded before --feedback existed: start a normal run" if found
                         else f"no earlier run to follow in {records_home(workdir)}/{run_id or ''}")
    return found[0]


def _alive(pid):
    try:
        return os.kill(pid, 0) is None
    except (OSError, TypeError):                                # gone, or another user's by now; TypeError: an old record, with no pid
        return False


def _carried(saved):
    """The new run's first notes.md: a review that said not met and the last words, cut to their ends so that the notes still fit, then those."""
    verdict, notes = saved["last_verdict"], Path(saved["folder"], "notes.md")
    parts = [f"THE LAST REVIEW (a reviewer's opinion)\n{verdict['reasons'][-KEEP:]}"] if verdict and not verdict["met"] else []
    parts += [f"THE EARLIER RUN'S LAST WORDS (unverified)\n{saved['last_words'].strip()[-KEEP:]}"] if saved["last_words"] else []
    return "\n\n".join(parts + ([notes.read_text().strip()] if notes.exists() else [])) + "\n"
