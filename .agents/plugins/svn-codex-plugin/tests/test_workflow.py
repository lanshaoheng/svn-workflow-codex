import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
import server
import advanced


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.wc = self.base / "wc"
        self.cmd("svnadmin", "create", str(self.repo))
        self.cmd("svn", "checkout", self.repo.as_uri(), str(self.wc))
        (self.wc / "a.java").write_text("class A {\n  int x = 1;\n}\n")
        self.cmd("svn", "add", "a.java", cwd=self.wc)
        self.cmd("svn", "commit", "-m", "initial", cwd=self.wc)
        self.cmd("svn", "update", cwd=self.wc)
        self.old_state = server.STATE_FILE
        server.STATE_FILE = self.base / "state.json"

    def tearDown(self):
        server.STATE_FILE = self.old_state
        self.tmp.cleanup()

    def cmd(self, *args, cwd=None):
        return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout

    def test_commit_rechecks_contents(self):
        file = self.wc / "a.java"
        file.write_text("class A {\n  int x = 2;\n}\n")
        plan = server.prepare_write({"path": str(self.wc), "operation": "commit",
                                     "files": ["a.java"], "message": "change"})
        file.write_text("class A {\n  int x = 3;\n}\n")
        with self.assertRaisesRegex(RuntimeError, "内容"):
            server.execute_write(plan["token"])
        plan = server.prepare_write({"path": str(self.wc), "operation": "commit",
                                     "files": ["a.java"], "message": "change"})
        server.execute_write(plan["token"])
        self.assertIn("change", advanced.history(str(self.wc), "a.java")["entries"][0]["message"])

    def test_diff_and_lazy_tree(self):
        (self.wc / "a.java").write_text("class A {\n  int x = 2;\n}\n")
        data = server.file_diff({"path": str(self.wc), "file": "a.java"})
        self.assertTrue(any("<mark>" in r["rightHtml"] for r in data["rows"]))
        (self.wc / "new").mkdir()
        (self.wc / "new" / "nested").mkdir()
        tree = server.scan_tree(str(self.wc), untracked=True)
        self.assertEqual(tree["tree"][0]["name"], "new")
        self.assertNotIn("children", tree["tree"][0])
        result = server.handle_tool_call("svn_untracked_children", {"path": str(self.wc), "file": "new"})
        self.assertEqual(result["structuredContent"]["children"][0]["name"], "nested")

    def test_history_follows_rename(self):
        self.cmd("svn", "move", "a.java", "renamed.java", cwd=self.wc)
        self.cmd("svn", "commit", "-m", "rename", cwd=self.wc)
        entries = advanced.history(str(self.wc), "renamed.java")["entries"]
        self.assertGreaterEqual(len(entries), 2)
        self.assertIn(b"class A", advanced.revision_content(str(self.wc), "renamed.java", "1"))

    def test_scheduled_delete_and_add(self):
        self.cmd("svn", "delete", "a.java", cwd=self.wc)
        (self.wc / "b.java").write_text("class B {}")
        self.cmd("svn", "add", "b.java", cwd=self.wc)
        plan = server.prepare_write({"path": str(self.wc), "operation": "commit",
                                     "files": ["a.java", "b.java"], "message": "replace"})
        server.execute_write(plan["token"])
        self.assertIn("replace", self.cmd("svn", "log", "-l", "1", "b.java", cwd=self.wc))

    def test_scan_and_revision_comparison(self):
        import time
        (self.wc / "a.java").write_text("class A { int x = 9; }\n")
        token = server.start_scan({"path": str(self.wc), "fresh": True}, {})["token"]
        for _ in range(200):
            job = server.scan_job(token)
            if job["state"] != "running":
                break
            time.sleep(0.05)
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["result"]["summary"]["modified"], 1)
        old = advanced.revision_content(str(self.wc), "a.java", "1")
        new = advanced.revision_content(str(self.wc), "a.java", "WORKING")
        self.assertNotEqual(old, new)

    def test_update_and_resolve(self):
        other = self.base / "other"
        self.cmd("svn", "checkout", self.repo.as_uri(), str(other))
        (other / "a.java").write_text("remote\n")
        self.cmd("svn", "commit", "-m", "remote", cwd=other)
        (self.wc / "a.java").write_text("local\n")
        plan = server.prepare_write({"path": str(self.wc), "operation": "update", "files": ["."]})
        server.execute_write(plan["token"])
        self.assertEqual(server.read_status(str(self.wc))["a.java"]["status"], "conflicted")
        plan = server.prepare_write({"path": str(self.wc), "operation": "resolve",
                                     "files": ["a.java"], "choice": "mine-full"})
        server.execute_write(plan["token"])
        self.assertEqual((self.wc / "a.java").read_text(), "local\n")


if __name__ == "__main__":
    unittest.main()
