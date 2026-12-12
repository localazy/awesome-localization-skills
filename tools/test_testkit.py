"""Tests for tests/_kit/testkit.py, the test kit of the skills' tests (stdlib only): the skill folder, the golden compare and
its switch (unset, 0 and 1) in a temp folder, the script runner, and the mock server's start and stop."""
import sys
sys.dont_write_bytecode = True
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.join(os.path.dirname(HERE), "tests", "_kit", "testkit.py")
spec = importlib.util.spec_from_file_location("testkit_under_test", KIT)
tk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tk)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="testkit-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def env(self, **values):
        """os.environ with these values for the rest of the test (None removes a name)."""
        clean = {k: v for k, v in values.items() if v is not None}
        patcher = mock.patch.dict(os.environ, clean)
        patcher.start()
        self.addCleanup(patcher.stop)
        for k, v in values.items():
            if v is None:
                os.environ.pop(k, None)

    def write(self, rel, text):
        p = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def read(self, p):
        with open(p, encoding="utf-8") as fh:
            return fh.read()


class SkillDir(Base):
    def test_skill_dir_is_skill_dir_and_says_how_to_run_when_unset(self):
        self.env(SKILL_DIR="/x/skills/demo-skill")
        self.assertEqual(tk.skill_dir(), "/x/skills/demo-skill")
        self.env(SKILL_DIR=None)
        with self.assertRaises(RuntimeError) as cm:
            tk.skill_dir()
        self.assertIn("python3 tests/run.py <skill>", str(cm.exception))


class Golden(Base):
    def setUp(self):
        super().setUp()
        self.env(UPDATE_GOLDEN=None, SKILL_DIR="/somewhere/skills/localazy-check-thing")

    def test_text_is_compared_as_text_and_returned(self):
        p = self.write("expected/out.txt", "a\nb\n")
        self.assertEqual(tk.golden(p, "a\nb\n"), "a\nb\n")
        with self.assertRaises(AssertionError) as cm:
            tk.golden(p, "a\nc\n")
        msg = str(cm.exception)
        self.assertIn("golden %s differs from this run" % p, msg)
        self.assertIn("UPDATE_GOLDEN=1 python3 tests/run.py localazy-check-thing rewrites it", msg)
        self.assertIn("-b", msg)
        self.assertIn("+c", msg)
        self.assertEqual(self.read(p), "a\nb\n")                     # nothing written without the switch

    def test_a_json_value_is_compared_parsed_and_the_parsed_file_returned(self):
        p = self.write("expected/out.json", '{"b": [1, 2], "a": "é"}')
        self.assertEqual(tk.golden(p, {"a": "é", "b": [1, 2]}), {"a": "é", "b": [1, 2]})    # key order and layout do not matter
        with self.assertRaises(AssertionError):
            tk.golden(p, {"a": "é", "b": [2, 1]})

    def test_parse_compares_a_text_by_its_meaning_and_returns_the_text(self):
        p = self.write("expected/out.json", '{"a": 1}\n')
        self.assertEqual(tk.golden(p, '{ "a" : 1 }', parse=json.loads), '{"a": 1}\n')
        with self.assertRaises(AssertionError):
            tk.golden(p, '{"a": 2}', parse=json.loads)
        with self.assertRaises(AssertionError):
            tk.golden(p, '{ "a" : 1 }')                              # without parse the texts differ

    def test_the_hint_and_a_missing_golden(self):
        p = self.write("expected/out.txt", "x\n")
        with self.assertRaises(AssertionError) as cm:
            tk.golden(p, "y\n", update_hint="UPDATE_GOLDEN=1 only if intended")
        self.assertIn("(UPDATE_GOLDEN=1 only if intended)", str(cm.exception))
        with self.assertRaises(FileNotFoundError):
            tk.golden(os.path.join(self.tmp, "expected", "none.txt"), "x\n")

    def test_the_switch_unset_0_and_other_values_write_nothing(self):
        p = self.write("expected/out.txt", "old\n")
        for value in (None, "", "0", "true", "yes", " 1"):
            self.env(UPDATE_GOLDEN=value)
            with self.assertRaises(AssertionError, msg=repr(value)):
                tk.golden(p, "new\n")
            self.assertEqual(self.read(p), "old\n", repr(value))
            self.assertFalse(tk.updating(), repr(value))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "fresh")))

    def test_the_switch_1_writes_the_exact_text_and_the_standard_json(self):
        self.env(UPDATE_GOLDEN="1")
        self.assertTrue(tk.updating())
        p = self.write("expected/out.txt", "old\n")
        self.assertEqual(tk.golden(p, "new\nno final newline"), "new\nno final newline")
        with open(p, "rb") as fh:
            self.assertEqual(fh.read(), b"new\nno final newline")
        q = os.path.join(self.tmp, "fresh", "deep", "out.json")       # a missing folder is created
        self.assertEqual(tk.golden(q, {"b": 1, "a": ["é"]}), {"b": 1, "a": ["é"]})
        with open(q, "rb") as fh:
            self.assertEqual(fh.read(), (json.dumps({"b": 1, "a": ["é"]}, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
        r = self.write("expected/raw.json", "{}")
        self.assertEqual(tk.golden(r, '{"a":1}', parse=json.loads), '{"a":1}')   # with parse the text is still stored as it is
        self.assertEqual(self.read(r), '{"a":1}')


class RunScript(Base):
    def test_code_output_input_folder_and_environment(self):
        script = self.write("s.py", "import os, sys\nsys.stdout.write(sys.stdin.read().upper() + os.getcwd() + '|' + "
                                    "os.environ.get('TK_X', '-') + '|' + str(sys.flags.dont_write_bytecode))\n"
                                    "sys.stderr.write('err:' + ' '.join(sys.argv[1:]))\nsys.exit(3)\n")
        folder = os.path.join(self.tmp, "work")
        os.makedirs(folder)
        code, out, err = tk.run_script(script, "a", "b c", cwd=folder, stdin="hi", env=dict(os.environ, TK_X="1"))
        self.assertEqual(code, 3)
        self.assertEqual(out, "HI" + os.path.realpath(folder) + "|1|1")     # -B: no bytecode
        self.assertEqual(err, "err:a b c")
        code, out, _ = tk.run_script(script)
        self.assertEqual((code, out.endswith("|-|1")), (3, True))

    def test_a_timeout_ends_the_script(self):
        script = self.write("slow.py", "import time\ntime.sleep(10)\n")
        with self.assertRaises(subprocess.TimeoutExpired):
            tk.run_script(script, timeout=0.5)


def make_handler(state):
    class H(tk.MockHandler):
        def do_GET(self):
            state.record(method="GET", path=self.path)
            if self.path == "/empty":
                return self.reply(204)
            self.reply(200, {"path": self.path}, {"X-Mock": "yes"})

        def do_POST(self):
            body = self.body()
            state.record(method="POST", path=self.path, body=body.decode())
            self.reply(201, json.loads(body))
    return H


class Server(Base):
    def get(self, url, data=None):
        req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.headers.get("X-Mock"), r.read()

    def test_start_routes_log_and_close(self):
        server = tk.MockServer(make_handler).start()
        self.addCleanup(server.close)
        self.assertTrue(server.base.startswith("http://127.0.0.1:"))
        self.assertEqual(server.base, "http://127.0.0.1:%d" % server.port)
        self.assertIsInstance(server.state, tk.RequestLog)
        self.assertEqual(self.get(server.base + "/a?b=1"), (200, "yes", b'{"path": "/a?b=1"}'))
        self.assertEqual(self.get(server.base + "/p", data=b'{"x": 1}'), (201, None, b'{"x": 1}'))
        self.assertEqual(self.get(server.base + "/empty")[0], 204)
        self.assertEqual(server.state.requests, [{"method": "GET", "path": "/a?b=1"},
                                                 {"method": "POST", "path": "/p", "body": '{"x": 1}'},
                                                 {"method": "GET", "path": "/empty"}])
        httpd = server.httpd
        server.close()
        self.assertEqual(httpd.socket.fileno(), -1)                    # the socket is closed: no ResourceWarning
        self.assertFalse(server.thread.is_alive())
        with self.assertRaises((urllib.error.URLError, ConnectionError, socket.timeout)):
            self.get(server.base + "/a")
        server.close()                                                 # a second close does nothing

    def test_context_manager_own_state_and_two_free_ports(self):
        class State(tk.RequestLog):
            def __init__(self):
                tk.RequestLog.__init__(self)
                self.extra = "kept"
        with tk.MockServer(make_handler, State()) as one, tk.MockServer(make_handler) as two:
            self.assertNotEqual(one.port, two.port)
            self.get(one.base + "/x")
            self.assertEqual((one.state.extra, len(one.state.requests), len(two.state.requests)), ("kept", 1, 0))
        self.assertIsNone(one.httpd)
        self.assertIsNone(two.httpd)


if __name__ == "__main__":
    unittest.main()
