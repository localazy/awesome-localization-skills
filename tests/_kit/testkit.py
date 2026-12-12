"""The test kit of the skills' tests (tests/_kit is put on sys.path by tests/_kit/boot.py; a skill never imports it).

  import testkit
  SKILL = testkit.skill_dir()                         # the skill under test; a sibling skill is os.path.dirname(SKILL)/<name>
  self.assertEqual(out, testkit.golden(path, out))    # compare with a golden file; UPDATE_GOLDEN=1 rewrites it first
  code, out, err = testkit.run_script(path, "--format", "json", cwd=HERE)
  with testkit.MockServer(make_handler, state) as server:   # a local HTTP server: server.base, server.state.requests
      ...

Fixtures and goldens stay relative to the test file (`os.path.dirname(os.path.abspath(__file__))`); skill content is read
only through skill_dir(), so the same tests run against the skill in this repository, a copy of it alone, or an installed copy.
golden() is the one place that reads the golden switch (the lint rule `tests-layout` rejects a read anywhere else).
"""
import sys
sys.dont_write_bytecode = True
import difflib
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIFF_LINES = 60


def skill_dir():
    """The folder of the skill under test: SKILL_DIR, which tests/run.py sets. A clear error when it is unset."""
    path = os.environ.get("SKILL_DIR")
    if not path:
        raise RuntimeError("SKILL_DIR is not set: run the tests with python3 tests/run.py <skill>")
    return path


def updating():
    """True when goldens are rewritten: the switch is exactly `1` (unset, empty or `0` rewrites nothing)."""
    return os.environ.get("UPDATE_GOLDEN") == "1"


def _diff(want, got):
    lines = list(difflib.unified_diff(want.splitlines(), got.splitlines(), "golden", "this run", lineterm="", n=2))
    more = len(lines) - DIFF_LINES
    return "\n".join(lines[:DIFF_LINES] + (["... %d more diff lines" % more] if more > 0 else []))


def golden(path, actual, update_hint=None, parse=None):
    """Compare `actual`, the output of this run, with the golden file at `path`, and return the stored value.

    actual       a str is stored as it is and compared as text; any other value is a JSON value, stored as
                 json.dumps(actual, indent=2, ensure_ascii=False) + "\\n" and compared with the parsed file
    parse        for a str: compare parse(actual) with parse(stored text) instead of the two texts (json.loads, when the
                 layout of a JSON text does not matter); the text is still stored as it is
    update_hint  the end of the failure message (default: how to rewrite the goldens of the skill under test)

    With UPDATE_GOLDEN=1 the file is written first (its folder created), so the compare then passes. A difference raises
    AssertionError with the path and a diff. Returns the stored text, or for a JSON value the parsed file."""
    is_text = isinstance(actual, str)
    if updating():
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(actual if is_text else json.dumps(actual, indent=2, ensure_ascii=False) + "\n")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if is_text:
        stored = text
        same = (parse(actual) == parse(text)) if parse else actual == text
        shown = (actual, text)
    else:
        stored = json.loads(text)
        same = actual == stored
        shown = (json.dumps(actual, indent=2, sort_keys=True, ensure_ascii=False),
                 json.dumps(stored, indent=2, sort_keys=True, ensure_ascii=False))
    if not same:
        skill = os.path.basename(os.path.normpath(os.environ.get("SKILL_DIR", ""))) or "<skill>"
        hint = update_hint or ("UPDATE_GOLDEN=1 python3 tests/run.py %s rewrites it, only when the change is intended" % skill)
        raise AssertionError("golden %s differs from this run (%s)\n%s" % (path, hint, _diff(shown[1], shown[0])))
    return stored


def run_script(script, *args, cwd=None, stdin=None, env=None, timeout=None):
    """Run `python3 -B <script> <args>` with this interpreter and return (exit code, stdout, stderr) as text. `stdin` is a
    str fed to the script; `env` replaces the environment (None: inherited); `timeout` in seconds (None: no limit)."""
    r = subprocess.run([sys.executable, "-B", script] + list(args), cwd=cwd, input=stdin, env=env, timeout=timeout,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    return r.returncode, r.stdout, r.stderr


class RequestLog(object):
    """The request log of a mock server: `requests` (one dict per request, in order) under `lock`. A mock's own state
    (counters, seeded data) subclasses it."""

    def __init__(self):
        self.requests = []
        self.lock = threading.Lock()

    def record(self, **entry):
        with self.lock:
            self.requests.append(entry)


class MockHandler(BaseHTTPRequestHandler):
    """The quiet part every mock's handler shares: no log lines, the request body, a JSON reply. The routes are the mock's."""

    def log_message(self, *a):
        pass

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def reply(self, code, obj=None, headers=None):
        raw = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)


class MockServer(object):
    """A local HTTP server for one test or one class: 127.0.0.1 on a free port, served by a daemon thread, never the
    network. `make_handler(state)` returns the handler class (the mock's routes); `state` defaults to a RequestLog.

      server = MockServer(make_handler, State()).start()    # server.base = "http://127.0.0.1:<port>", server.state
      ...
      server.close()                                       # stops serving and closes the socket; safe to call twice
      with MockServer(make_handler) as server: ...         # the same, closed at the end of the block
    """

    def __init__(self, make_handler, state=None):
        self.make_handler = make_handler
        self.state = state if state is not None else RequestLog()
        self.httpd = None
        self.thread = None
        self.base = None
        self.port = None

    def start(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self.make_handler(self.state))
        self.port = self.httpd.server_address[1]
        self.base = "http://127.0.0.1:%d" % self.port
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def close(self):
        httpd, self.httpd = self.httpd, None
        if httpd is None:
            return
        httpd.shutdown()
        httpd.server_close()
        if self.thread is not None:
            self.thread.join(5)

    def __enter__(self):
        return self.start() if self.httpd is None else self

    def __exit__(self, *exc):
        self.close()
        return False
