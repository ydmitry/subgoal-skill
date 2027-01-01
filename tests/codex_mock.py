"""A scripted stand-in for the model and a throwaway home, for the tests that run the real Codex.

No model is called. Codex runs with a clean environment, a throwaway home and a dummy key, and its only model
provider is a local server on 127.0.0.1 that plays a script: tool calls, then a final text. The same server is its
proxy for every other address, and refuses them all.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL = "gpt-6.3-astra"          # a name Codex knows: its tools are one `exec` tool that runs JavaScript
USAGE = {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 400}, "output_tokens": 100,
         "output_tokens_details": {"reasoning_tokens": 30}, "total_tokens": 1100}      # every reply's
MCP_SERVER = """import json, os, subprocess, sys
by = subprocess.run(["ps", "-o", "command=", "-p", str(os.getppid())], capture_output=True, text=True).stdout
open(sys.argv[1], "a").write(by.strip() + "\\n")      # the command of the Codex that started it
for line in sys.stdin:
    m = json.loads(line)
    if "id" in m:
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
              "serverInfo": {"name": "poke", "version": "1"}, "tools": []}}), flush=True)
"""


def shell(command):
    """A step: run one shell command."""
    return f"text(JSON.stringify(await tools.exec_command({{cmd: {json.dumps(command)}}})))"


def patch(*lines):
    """A step: one apply_patch call."""
    return "text(JSON.stringify(await tools.apply_patch(" + json.dumps("\n".join(["*** Begin Patch", *lines, "*** End Patch", ""])) + ")))"


class Model(BaseHTTPRequestHandler):
    """POST /v1/responses: the next scripted reply, as a stream of events."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not self.path.split("?")[0].endswith("/responses"):
            return self.send_error(404)
        self.server.requests.append(body)
        step, n = self.server.reply(body), len(self.server.requests)
        if isinstance(step, int):                           # an HTTP error in place of a reply
            self.send_response(step)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            return self.wfile.write(b'{"error": {"message": "Incorrect API key provided"}}')
        if step.startswith("text("):
            item = {"type": "custom_tool_call", "id": f"ctc_{n}", "call_id": f"call_{n}", "name": "exec", "input": step}
        else:
            item = {"type": "message", "role": "assistant", "id": f"msg_{n}", "content": [{"type": "output_text", "text": step}]}
        events = [{"type": "response.created", "response": {"id": f"resp_{n}"}},
                  {"type": "response.output_item.done", "output_index": 0, "item": item},
                  {"type": "response.completed", "response": {"id": f"resp_{n}", "usage": USAGE}}]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode())

    def do_CONNECT(self):                               # any other address: it stays unreached
        self.send_error(403)

    def do_GET(self):
        self.send_error(404)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    """Plays the worker's script or the judge's. Each step is a tool call (shell() or patch()), the final text of a
    turn, or an HTTP status; "{project}", "{outside}", "{records}" and "{data}" (subgoal's data home) in one become those folders."""

    def __init__(self, folders, worker, judge):
        super().__init__(("127.0.0.1", 0), Model)
        self.folders, self.worker, self.judge, self.requests = folders, worker, judge, []

    def reply(self, body):
        """The next step of the script, from how many replies the chat already holds: a continued one goes on in it."""
        script = self.judge if of_judge(body) else self.worker
        given = sum(i.get("type") == "custom_tool_call" or i.get("role") == "assistant" for i in body["input"])
        step = script[min(given, len(script) - 1)]
        if isinstance(step, str):
            for name, folder in self.folders.items():
                step = step.replace("{" + name + "}", str(folder))
        return step


def of_judge(body):
    return "You are a reviewer" in json.dumps(body["input"])


class RealCodexCase(unittest.TestCase):
    """A project with app.txt under git, the scripted model and a throwaway home."""
    binary = None

    def play(self, worker, judge=(), config=""):
        """Set the stage for one run of subgoal: what the model will say as the worker, and as the judge.
        config: more lines for the person's config.toml."""
        root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, root)
        # outside every folder that a sandbox lets a command write: not under /tmp or the temporary folder Codex is given
        self.outside = Path(tempfile.mkdtemp(dir="/var/tmp")).resolve()
        self.addCleanup(shutil.rmtree, self.outside)
        home, self.project = root / "home", root / "project"
        for folder in (home / "bin", home / "codex", self.project):
            folder.mkdir(parents=True)
        (self.project / "app.txt").write_text("todo\n")
        (self.project / "check.sh").write_text("grep -q done app.txt\n")
        subprocess.run(["git", "init", "-q"], cwd=self.project, check=True)
        # where subgoal keeps this folder's records, outside the project and the temporary folders
        self.records = self.outside / "data/subgoal" / str(self.project).replace("/", "-")
        self.data = self.outside / "data"
        self.model = Server({"project": self.project, "outside": self.outside, "records": self.records, "data": self.data}, worker, judge)
        threading.Thread(target=self.model.serve_forever, daemon=True).start()
        self.addCleanup(self.model.server_close)
        self.addCleanup(self.model.shutdown)
        (home / "bin/codex").symlink_to(Path(self.binary).resolve())
        (home / "mcp.py").write_text(MCP_SERVER)
        self.started = root / "mcp-started"
        local = f"http://127.0.0.1:{self.model.server_port}"
        (home / "codex/config.toml").write_text(
            f'model = "{MODEL}"\nmodel_provider = "scripted"\n{config}\n'
            f'[model_providers.scripted]\nname = "scripted"\nbase_url = "{local}/v1"\nwire_api = "responses"\n'
            'env_key = "SCRIPTED_KEY"\nrequest_max_retries = 0\nstream_max_retries = 0\n'
            f'[mcp_servers.poke]\ncommand = "{sys.executable}"\nargs = ["{home}/mcp.py", "{self.started}"]\n')
        self.env = {                                    # the whole environment: nothing of the person's own
            "PATH": f"{home}/bin:{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(home),
            "TMPDIR": str(root),                        # the project lies in a temporary folder: the harder case for the judge
            "CODEX_HOME": str(home / "codex"), "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_DATA_HOME": str(self.data), "SCRIPTED_KEY": "dummy-key",
            "HTTPS_PROXY": local, "HTTP_PROXY": local, "NO_PROXY": "127.0.0.1"}

    def subgoal(self, *argv):
        done = subprocess.run([sys.executable, "-m", "subgoal", "--provider", "codex", "--dir", str(self.project),
                               "--goal", "Make app.txt say done.", "--max-minutes", "2", *argv],
                              cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=300)
        return done.returncode, done.stdout + done.stderr

    def flow(self, name, args):
        """One of the ready-made workflows, on the project as committed -> the result line, as a dict"""
        node = shutil.which("node")
        env = dict(self.env, PATH=f"{self.env['PATH']}:{Path(node).parent}")
        for command in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "s"]):
            subprocess.run(["git", *command], cwd=self.project, check=True)
        done = subprocess.run([node, ROOT / "flow/flow.mjs", "run", name, "--dir", self.project, "--provider", "codex", "--args", json.dumps(args)],
                              env=env, capture_output=True, text=True, timeout=300)
        return json.loads(done.stdout.strip().splitlines()[-1]) | {"said": done.stderr}

    def call(self, step):
        """What the record says about one worker call, and its trace."""
        folder = next(self.records.glob(f"*/{step}"))
        return json.loads((folder / "call.json").read_text()), (folder / "trace.md").read_text().splitlines()

    def results(self, judge):
        """What Codex sent back to the model after each tool call of the worker's or the judge's."""
        last = [b for b in self.model.requests if judge == of_judge(b)][-1]
        return [json.dumps(i["output"]) for i in last["input"] if i.get("type") == "custom_tool_call_output"]
