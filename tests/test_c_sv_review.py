"""Tests ci/c_sv_review.py with a stand-in claude and a local stand-in GitLab."""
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
    " token=" + os.environ.get("C_SV_REVIEW_TOKEN", "absent") + "\\n/merge\\n// ok"}}))
"""


class ReviewTest(unittest.TestCase):
    def run_script(self, status=201, is_error=False, **overrides):
        posts = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                posts.append((self.path, self.headers["PRIVATE-TOKEN"],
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
            fake.write_text(FAKE_CLAUDE.format(python=sys.executable, is_error=is_error))
            fake.chmod(0o755)
            env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}",
                   "no_proxy": "127.0.0.1", "ANTHROPIC_API_KEY": "sekret-a",
                   "C_SV_REVIEW_TOKEN": "sekret-b", "CI_PROJECT_ID": "7",
                   "CI_API_V4_URL": f"http://127.0.0.1:{server.server_port}/api/v4",
                   "CI_MERGE_REQUEST_IID": "3", "CI_COMMIT_SHA": "abcdef1234",
                   "CI_MERGE_REQUEST_DIFF_BASE_SHA": "123456", **overrides}
            done = subprocess.run([sys.executable, str(SCRIPT)], cwd=d, env=env,
                                  capture_output=True, text=True)
            return done, posts, pathlib.Path(d, "c-sv-review.md").exists()

    def test_posts_clean_report(self):
        done, posts, saved = self.run_script()
        self.assertEqual(done.returncode, 0, done.stderr)
        (path, token, body), = posts
        self.assertEqual(path, "/api/v4/projects/7/merge_requests/3/notes")
        self.assertEqual(token, "sekret-b")
        self.assertIn("## c-sv-reviewer", body)
        self.assertIn("abcdef12", body)
        self.assertIn("limit=2 ", body)              # default spending limit
        self.assertIn("token=absent", body)          # agent never sees the token
        self.assertNotIn("sekret", body + done.stdout)
        self.assertNotIn("\n/merge", body)           # quick action neutralised
        self.assertIn("\n// ok", body)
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

    def test_missing_variable_is_named(self):
        done, posts, _ = self.run_script(C_SV_REVIEW_TOKEN="")
        self.assertIn("C_SV_REVIEW_TOKEN", done.stderr)
        self.assertEqual(posts, [])


if __name__ == "__main__":
    unittest.main()
