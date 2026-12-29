"""Tests ci/c_sv_review.py with a stand-in claude and a local stand-in GitHub."""
import http.server
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "ci" / "c_sv_review.py"
FAKE_CLAUDE = """#!{python}
import json, os, sys
limit = sys.argv[sys.argv.index("--max-budget-usd") + 1]
if limit == "0.01":
    print(json.dumps({{"is_error": True, "subtype": "error_max_budget_usd"}}))
    sys.exit(1)
print(json.dumps({{"is_error": {is_error}, "result": "limit=" + limit + " "
    "key=" + os.environ["ANTHROPIC_API_KEY"] +
    " token=" + os.environ.get("REVIEW_TOKEN", "absent") + "\\n@someone\\n`@(posedge clk) @x`" + "y" * {pad}}}))
"""


class ReviewTest(unittest.TestCase):
    def run_script(self, status=201, is_error=False, pad=0, **overrides):
        posts = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                posts.append((self.path, self.headers["Authorization"],
                              json.loads(data)["body"]))
                self.send_response(status)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as d:
            fake = pathlib.Path(d, "claude")
            fake.write_text(FAKE_CLAUDE.format(python=sys.executable, is_error=is_error,
                                               pad=pad))
            fake.chmod(0o755)
            env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}",
                   "no_proxy": "127.0.0.1", "ANTHROPIC_API_KEY": "sekret-a",
                   "REVIEW_TOKEN": "sekret-b", "GITHUB_REPOSITORY": "o/r",
                   "GITHUB_API_URL": f"http://127.0.0.1:{server.server_port}",
                   "PR_NUMBER": "3", "HEAD_SHA": "abcdef1234",
                   "BASE_SHA": "123456", **overrides}
            done = subprocess.run([sys.executable, str(SCRIPT)], cwd=d, env=env,
                                  capture_output=True, text=True)
            return done, posts, pathlib.Path(d, "c-sv-review.md").exists()

    def test_posts_clean_report(self):
        done, posts, saved = self.run_script()
        self.assertEqual(done.returncode, 0, done.stderr)
        (path, token, body), = posts
        self.assertEqual(path, "/repos/o/r/issues/3/comments")
        self.assertEqual(token, "Bearer sekret-b")
        self.assertIn("## c-sv-reviewer", body)
        self.assertIn("abcdef12", body)
        self.assertIn("limit=2 ", body)              # default spending limit
        self.assertIn("token=absent", body)          # agent never sees the token
        self.assertNotIn("sekret", body + done.stdout)
        self.assertNotIn("@someone", body)           # nobody gets notified
        self.assertIn("`@(posedge clk) @x`", body)   # code is left alone
        self.assertTrue(saved)

    def test_failed_review_posts_nothing(self):
        done, posts, _ = self.run_script(is_error=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(posts, [])
        self.assertNotIn("sekret", done.stderr)

    def test_spending_limit_posts_nothing(self):
        done, posts, _ = self.run_script(C_SV_REVIEW_MAX_USD="0.01")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("spending limit", done.stderr)
        self.assertEqual(posts, [])

    def test_failed_post_keeps_report(self):
        done, _, saved = self.run_script(status=403)
        self.assertNotEqual(done.returncode, 0)
        self.assertTrue(saved)

    def test_long_report_is_cut_to_fit(self):
        done, posts, _ = self.run_script(pad=70000)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertLess(len(posts[0][2]), 65536)
        self.assertIn("Cut short", posts[0][2])

    def test_no_api_key_skips(self):
        done, posts, _ = self.run_script(ANTHROPIC_API_KEY="")
        self.assertEqual(done.returncode, 0)
        self.assertIn("Review skipped", done.stdout)
        self.assertEqual(posts, [])

    def test_missing_variable_is_named(self):
        done, posts, _ = self.run_script(REVIEW_TOKEN="")
        self.assertIn("REVIEW_TOKEN", done.stderr)
        self.assertEqual(posts, [])


class NeedsTest(unittest.TestCase):
    def needs(self, *files, key="true", remove=None):
        with tempfile.TemporaryDirectory() as d:
            def git(*args):
                return subprocess.run(
                    ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                     "-c", "commit.gpgsign=false", *args],
                    cwd=d, check=True, capture_output=True, text=True).stdout.strip()
            git("init", "-q")
            if remove:
                pathlib.Path(d, remove).write_text("x")
                git("add", ".")
            git("commit", "-q", "--allow-empty", "-m", "base")
            base = git("rev-parse", "HEAD")
            if remove:
                pathlib.Path(d, remove).unlink()
            for name in files:
                path = pathlib.Path(d, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x")
            git("add", ".")
            git("commit", "-q", "-m", "change")
            out = pathlib.Path(d, "out")
            out.touch()
            subprocess.run(["bash", str(SCRIPT.with_name("c_sv_review_needs.sh"))],
                           cwd=d, check=True, capture_output=True,
                           env={**os.environ, "HAS_KEY": key, "BASE_SHA": base,
                                "HEAD_SHA": git("rev-parse", "HEAD"),
                                "GITHUB_OUTPUT": str(out)})
            return out.read_text().split()

    def test_needs(self):
        both = ["review=true", "verilator=true"]
        self.assertEqual(self.needs("src/a.c"), ["review=true"])
        self.assertEqual(self.needs("src/a.c", "rtl/my mux.sv"), both)
        self.assertEqual(self.needs("rtl/a.vh"), both)
        self.assertEqual(self.needs("rtl/a.sv", key="false"), [])
        self.assertEqual(self.needs("notes.csv", "ci/x.yml"), [])
        self.assertEqual(self.needs("a.txt", remove="a.sv"), both)  # a rename


if __name__ == "__main__":
    unittest.main()
