"""Codex in non-interactive mode (codex exec --json), a new session per call unless one is continued."""
import os
import shlex
import shutil
from contextlib import suppress
from dataclasses import replace

from .claude_code import _json, trace
from .process import run_process
from .provider import ProviderError, Reply

# The files of the judge and planner: all read, temporary folders written for tests, DIR read-only (--sandbox read-only has no such mix)
JUDGE_FILES = '{":root"="read",":tmpdir"="write",":slash_tmp"="write",":workspace_roots"="read"}'
# ChatGPT apps and the tools that drive this computer or a browser: they reach past any sandbox
OFF = ("apps", "computer_use", "browser_use")


class Codex:
    """Every call runs with the same permissions, fixed here, once."""
    CONTINUE = "codex resume {}"

    def __init__(self, model=None, allow=(), executable="codex", edit=True, records=None):
        # exec --json              headless, one JSON event per line; the prompt on stdin (`-`)
        # approval_policy=never    nobody is there to ask: what the sandbox refuses stays refused, and so do MCP calls that need a yes
        # workspace-write          commands and patches write in DIR, temporary folders and the records; .git is read-only; no network
        # default_permissions      (edit=False) the files above. Codex keeps its apply_patch tool; the sandbox refuses what it writes
        # plugins, mcp_servers     (edit=False) off: an MCP server runs outside the sandbox. See _without_mcp()
        # allow                    Claude Code rules, unused: the worker may already run any command inside its sandbox
        self.edit, self.executable, self.spent, self.no_mcp = edit, executable, {}, []
        self.argv = [executable, "exec", "--json", "--skip-git-repo-check", "-c", 'approval_policy="never"',
                     *(word for feature in OFF for word in ("--disable", feature))]
        if edit:
            books = os.environ.get("FLOW_BOOKS", "")            # a workflow's logbook, outside DIR: its workers write in it
            folders = [str(records)] * bool(records) + [books] * os.path.isdir(books)
            self.argv += ["--sandbox", "workspace-write", *(word for folder in folders for word in ("--add-dir", folder))]
        else:
            self.argv += ["-c", 'default_permissions="subgoal"', "-c", f"permissions.subgoal.filesystem={JUDGE_FILES}", "--disable", "plugins"]
            self.no_mcp = None                                  # asked for before the first call
        if model:
            self.argv += ["--model", model]

    def describe(self):
        model = "" if "--model" in self.argv else ", your default model"
        only = ", it cannot write in DIR, your MCP servers are off" if not self.edit else ""
        return f"{shlex.join([*self.argv, '-'])}  (run in DIR, prompt on stdin{model}{only})"

    def run(self, prompt, workdir, timeout_s, resume=None):
        if not shutil.which(self.executable):
            raise ProviderError(f"{self.executable} not found: is Codex on PATH?")
        if self.no_mcp is None:
            self.no_mcp = self._without_mcp(workdir, timeout_s)
        argv = [*self.argv, *self.no_mcp, *["resume", resume] * bool(resume), "-"]      # the flags first: resume keeps no sandbox
        code, out, err, timed_out = run_process(argv, workdir, timeout_s, stdin=prompt)
        if timed_out:
            raise ProviderError(f"no reply within {timeout_s:.0f}s; the call was stopped")
        reply = parse(code, out, err, workdir)
        before = self.spent.get(resume, 0) if resume else 0             # codex reports what the whole chat has used
        own = reply.tokens and reply.tokens - before * (reply.tokens >= before)
        self.spent[reply.session] = before + (own or 0)
        return replace(reply, tokens=own)

    def _without_mcp(self, workdir, timeout_s):
        """The flags that switch off each MCP server of the person's config, by name: no one flag does."""
        code, out, err, _ = run_process([self.executable, "mcp", "list", "--json"], workdir, min(timeout_s, 60))
        servers = _json(out) if code == 0 else None
        if not isinstance(servers, list):
            detail = (err or out).strip()[-500:] or "no output"
            raise ProviderError(f"{self.executable} mcp list gave no list of servers (exit {code}), so none can be switched off: {detail}")
        return [word for s in servers if isinstance(s, dict) for word in ("-c", f"mcp_servers.{s.get('name')}.enabled=false")]


def parse(exit_code, stdout, stderr, workdir=None):
    """Map codex's events onto a Reply: the last message, the usage of the finished turn (of the whole chat, if it was continued),
    the chat's id and the trace. Anything unusable raises ProviderError."""
    events = [e for e in map(_json, stdout.split("\n")) if isinstance(e, dict)]      # not splitlines(): it cuts at U+2028 and others too
    of = lambda kind: [e for e in events if e.get("type") == kind]
    items = [e["item"] for e in of("item.completed") if isinstance(e.get("item"), dict)]
    text = next((str(i["text"]) for i in reversed(items) if i.get("type") == "agent_message" and i.get("text")), "")
    done, failed = of("turn.completed"), of("turn.failed")
    if exit_code != 0 or failed or not done or not text:
        # an `error` event alone ends no turn (it may be a retry), but says why when the turn did not finish
        said = [(e.get("error") or e).get("message") for e in failed or of("error")]
        why = (said and said[-1]) or (exit_code and stderr.strip()[-2000:]) or \
            ("no output" if not events else "no turn.completed" if not done else "no final text")
        raise ProviderError(f"codex exec failed (exit {exit_code}): {why}")       # never the stream: it holds what tools returned
    usage = done[-1].get("usage") if isinstance(done[-1].get("usage"), dict) else {}
    counts = [usage[k] for k in ("input_tokens", "output_tokens") if isinstance(usage.get(k), int)]      # cached input and reasoning are in them
    return Reply(text=text, tokens=sum(counts) if counts else None, trace=trace(_calls(items), workdir),
                 session=next((e.get("thread_id") for e in of("thread.started")), None))       # codex gives no cost


def _calls(items):
    """The tool calls among codex's items, as trace() takes them. A patch that the sandbox refused leaves no item."""
    for item in items:
        kind, mark = item.get("type"), {"failed": "failed: ", "declined": "denied: "}.get(item.get("status"), "")
        if kind == "command_execution":
            yield "Bash", {"command": _typed(str(item.get("command")))}, mark
        elif kind == "file_change":
            for change in item.get("changes") or []:
                done_as = change.get("kind")
                yield "Write" if done_as == "add" else "Edit", {"file_path": change.get("path")}, mark or "deleted: " * (done_as == "delete")
        elif kind == "mcp_tool_call":
            yield f"mcp__{item.get('server')}__{item.get('tool')}", {}, mark
        elif kind == "web_search":
            yield "WebSearch", {}, mark


def _typed(command):
    """The command as the model wrote it: codex reports it wrapped in a shell, as `/bin/zsh -lc '...'`."""
    with suppress(ValueError):
        words = shlex.split(command)
        if len(words) == 3 and words[1] in ("-lc", "-c"):
            return words[2]
    return command

