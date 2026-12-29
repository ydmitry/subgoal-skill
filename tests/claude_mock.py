"""A scripted stand-in for the model and a throwaway home, for the tests that run the real Claude Code.

No model is called. Claude Code runs with a clean environment, a throwaway home and a dummy key, and finds the
model's API at a local server on 127.0.0.1 that plays a script: tool calls, then a final text, streamed as the
API streams them. The same server is its proxy for every other address, and refuses them all.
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
USAGE = {"input_tokens": 1000, "output_tokens": 100}        # every reply's


class Model(BaseHTTPRequestHandler):
    """POST /v1/messages: the next scripted reply, as a stream of events."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.split("?")[0] != "/v1/messages":
            return self.send_error(404)
        self.server.requests.append(body)
        said, n = self.server.reply(body), len(self.server.requests)     # n: Claude Code joins replies that share an id
        text = isinstance(said, str)
        block = {"type": "text", "text": ""} if text else {"type": "tool_use", "id": f"toolu_{n}", "name": said[0], "input": {}}
        delta = {"type": "text_delta", "text": said} if text else {"type": "input_json_delta", "partial_json": said[1]}
        events = [
            {"type": "message_start", "message": {
                "id": f"msg_{n}", "type": "message", "role": "assistant", "model": body["model"], "content": [],
                "stop_reason": None, "stop_sequence": None, "usage": USAGE}},
            {"type": "content_block_start", "index": 0, "content_block": block},
            {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn" if text else "tool_use", "stop_sequence": None},
             "usage": USAGE},
            {"type": "message_stop"}]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode())

    def do_CONNECT(self):                               # any other address: it stays unreached
        self.send_error(403)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    """Plays the worker's script or the judge's. Each step is a tool call (name, input) or the final text of a session;
    "{project}", "{outside}" and "{records}" in an input become those folders."""

    def __init__(self, folders, worker, judge):
        super().__init__(("127.0.0.1", 0), Model)
        self.folders, self.worker, self.judge, self.requests = folders, worker, judge, []

    def reply(self, body):
        """The next step of the script, from how many replies the chat already holds: a continued one goes on in it."""
        if not body.get("tools"):                       # a side call, such as the session's title
            return "A title"
        script = self.judge if of_judge(body) else self.worker
        step = script[min(sum(m["role"] == "assistant" for m in body["messages"]), len(script) - 1)]
        if isinstance(step, str):
            return step
        text = json.dumps(step[1])
        for name, folder in self.folders.items():
            text = text.replace("{" + name + "}", str(folder))
        return step[0], text


def of_judge(body):
    return "You are a reviewer" in json.dumps(body["messages"])


class RealClaudeCase(unittest.TestCase):
    """A project with app.txt under git, the scripted model and a throwaway home."""
    binary = None

    def play(self, worker, judge=()):
        """Set the stage for one run of subgoal: what the model will say as the worker, and as the judge."""
        root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, root)
        home, self.project, self.outside = root / "home", root / "project", root / "outside"
        for folder in (home / "bin", home / "tmp", self.project, self.outside):
            folder.mkdir(parents=True)
        (self.project / "app.txt").write_text("todo\n")
        (self.project / "check.sh").write_text("grep -q done app.txt\n")
        subprocess.run(["git", "init", "-q"], cwd=self.project, check=True)
        # where subgoal keeps this folder's records under that home: outside the project, and the one place outside it may reach
        self.records = home / "data/subgoal" / str(self.project).replace("/", "-")
        self.model = Server({"project": self.project, "outside": self.outside, "records": self.records}, worker, judge)
        threading.Thread(target=self.model.serve_forever, daemon=True).start()
        self.addCleanup(self.model.server_close)
        self.addCleanup(self.model.shutdown)
        (home / "bin/claude").symlink_to(Path(self.binary).resolve())
        local = f"http://127.0.0.1:{self.model.server_port}"
        self.env = {                                    # the whole environment: nothing of the person's own
            "PATH": f"{home}/bin:{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home / "tmp"),
            "CLAUDE_CONFIG_DIR": str(home / "claude"), "XDG_CONFIG_HOME": str(home / "config"), "XDG_DATA_HOME": str(home / "data"),
            "ANTHROPIC_BASE_URL": local, "ANTHROPIC_API_KEY": "sk-ant-dummy-key",
            "HTTPS_PROXY": local, "HTTP_PROXY": local, "NO_PROXY": "127.0.0.1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1"}

    def subgoal(self, *argv):
        done = subprocess.run([sys.executable, "-m", "subgoal", "--dir", str(self.project), "--goal", "Make app.txt say done.",
                               "--model", "claude-haiku-5-5", "--max-minutes", "2", *argv],
                              cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=300)
        return done.returncode, done.stdout + done.stderr

    def call(self, step):
        """What the record says about one worker call, and its trace."""
        folder = next(self.records.glob(f"*/{step}"))
        return json.loads((folder / "call.json").read_text()), (folder / "trace.md").read_text().splitlines()

    def offered(self, judge):
        """The tools that the worker, or the judge, was given."""
        return {t["name"] for b in self.model.requests if b.get("tools") and judge == of_judge(b) for t in b["tools"]}

    def results(self, judge):
        """What Claude Code sent back to the model after each tool call of the worker's or the judge's."""
        last = [b for b in self.model.requests if b.get("tools") and judge == of_judge(b)][-1]
        return [json.dumps(c["content"]) for m in last["messages"] if isinstance(m["content"], list)
                for c in m["content"] if c["type"] == "tool_result"]
