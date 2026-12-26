"""A second provider: opencode in non-interactive mode (opencode run), a new session per call."""
import json
import re
import shlex
import shutil

from .claude_code import trace
from .process import run_process
from .provider import ProviderError, Reply

AGENT = "subgoal"    # every call runs as this agent, which the call's own config defines
NAMES = {"read": "Read", "glob": "Glob", "grep": "Grep", "write": "Write", "edit": "Edit", "patch": "Edit",   # for the
         "apply_patch": "Edit", "bash": "Bash", "shell": "Bash", "skill": "Skill", "task": "Task"}    # trace: Claude Code's
# opencode asks before these by default. `opencode run` rejects every ask, and a rejection ends
# the session, so the worker is told no instead and goes on: no paths outside the folder.
WORKER_RULES = {"external_directory": "deny", "doom_loop": "deny"}
# What the judge (edit=False) may use: read files, and run shell commands in the folder like the
# worker. Everything else is denied, edit (which covers write and apply_patch) included.
JUDGE_RULES = {"*": "deny", "read": "allow", "glob": "allow", "grep": "allow", "bash": "allow"}


class OpenCode:
    """Every call runs the same command with the same config, so the permissions are fixed here, once."""
    CONTINUE = "opencode --session {}"

    def __init__(self, model=None, allow=(), executable="opencode", edit=True, records=None):
        # run --format json        a new session, one JSON event per line; run(resume=ID) adds --session ID
        # OPENCODE_CONFIG_CONTENT  merged over your own config: one agent with the rules above, made
        #                          the default, so no session starts as another agent (a missing
        #                          default agent is an error, not a fallback)
        # allow                    Claude Code rules, unused: the worker may already run any command in the folder
        # --pure (edit=False)     no plugins, whose code would run unasked in the judge's session
        self.edit, self.executable = edit, executable
        outside = {"external_directory": {"*": "deny", f"{records}/*": "allow"}} if records else {}   # the records only
        config = {"default_agent": AGENT, "agent": {AGENT: {"mode": "primary", "permission": {**(WORKER_RULES if edit else JUDGE_RULES), **outside}}}}
        self.argv = ["env", "OPENCODE_CONFIG_CONTENT=" + json.dumps(config, separators=(",", ":")),
                     executable, "run", "--format", "json"]
        if not edit:
            self.argv.append("--pure")
        if model:
            self.argv += ["--model", model]

    def describe(self):
        model = "" if "--model" in self.argv else ", your default model"
        only = ", no edit tools: it may run commands" if not self.edit else ""
        return f"{shlex.join(self.argv)} --dir DIR  (prompt on stdin{model}{only})"

    def run(self, prompt, workdir, timeout_s, resume=None):
        if not shutil.which(self.executable):           # `env` would start, then not find it
            raise ProviderError(f"{self.executable} not found: is opencode on PATH?")
        # --dir: opencode takes its folder from $PWD, which a child's cwd does not change. --session: go on with that one
        code, out, err, timed_out = run_process([*self.argv, *["--session", resume] * bool(resume), "--dir", str(workdir)],
                                                workdir, timeout_s, stdin=prompt)
        if timed_out:
            raise ProviderError(f"no reply within {timeout_s:.0f}s; the call was stopped")
        if code and "Unrecognized flag: --dir" in err:
            raise ProviderError("this looks like opencode 2, which has no --dir: use --provider opencode2")
        return parse(code, out, err, workdir)


def parse(exit_code, stdout, stderr, workdir=None):
    """Map opencode's JSON events, one per line, onto a Reply. Anything unusable raises ProviderError."""
    try:
        events = [json.loads(line) for line in stdout.split("\n") if line.strip()]     # not splitlines(): it cuts at U+2028 and others too
    except ValueError:
        events = None
    if events is None or not all(isinstance(e, dict) for e in events):
        detail = stderr.strip()[-2000:] or stdout.strip()[-2000:]
        raise ProviderError(f"opencode run printed lines that are not JSON events (exit {exit_code}): {detail}")
    text, tokens, cost, errors, calls = [], [], 0.0, [], []
    for event in events:
        part = event.get("part") if isinstance(event.get("part"), dict) else {}
        if event.get("type") == "step_start":
            text = []                                   # the reply is the last step's words only
        elif event.get("type") == "text" and isinstance(part.get("text"), str):
            text.append(part["text"])
        elif event.get("type") == "tool_use": calls.append(call(part))        # one per call, as it ends
        elif event.get("type") == "step_finish":
            tokens.append(step_tokens(part.get("tokens")))
            cost += part.get("cost") if isinstance(part.get("cost"), (int, float)) else 0
        elif event.get("type") == "error":
            error = event.get("error") if isinstance(event.get("error"), dict) else {}
            data = error.get("data") if isinstance(error.get("data"), dict) else {}
            errors.append(str(data.get("message") or error.get("message") or error.get("name")
                              or event.get("error")))           # opencode 1 nests it in data, 2 does not
    reply = "\n".join(text).strip()
    if exit_code != 0 or errors or not reply:
        detail = "; ".join(errors) or (stderr.strip()[-2000:] if exit_code else "") or "no final text"
        raise ProviderError(f"opencode run failed (exit {exit_code}): {detail}")
    counted = [n for n in tokens if n is not None]
    return Reply(text=reply, tokens=sum(counted) if counted else None,
                 cost_usd=cost or None,                 # 0 is what opencode says when it has no price
                 session=next((e["sessionID"] for e in events if e.get("sessionID")), None), trace=trace(calls, workdir))


def call(part):
    """A tool call for the trace: Claude Code's names and keys (a patch's files as its path), `failed: ` if it erred."""
    state, tool = part.get("state") if isinstance(part.get("state"), dict) else {}, part.get("tool")
    a = state.get("input") if isinstance(state.get("input"), dict) else {}
    patched = ", ".join(re.findall(r"^\*\*\* \w+ File: (.+)$", str(a.get("patchText", "")), re.M))
    return (NAMES.get(tool, tool) if isinstance(tool, str) else str(tool), {"file_path": a.get("filePath") or a.get("path")
            or patched, "command": a.get("command"), "skill": a.get("name"), "description": a.get("description")},
            "failed: " * (state.get("status") == "error"))       # denied, or it erred: either way it did not happen


def step_tokens(tokens):
    """One step's tokens: input, output, reasoning, cache reads and writes. None if it gave none."""
    if not isinstance(tokens, dict):
        return None
    cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
    counts = [n for n in (tokens.get("input"), tokens.get("output"), tokens.get("reasoning"),
                          cache.get("read"), cache.get("write")) if isinstance(n, int)]
    return sum(counts) if counts else None
