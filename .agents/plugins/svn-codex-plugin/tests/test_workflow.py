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

    def test_batch_fingerprints_and_property_recheck(self):
        from unittest.mock import patch
        for name in ["b.java", "name@v.java"]:
            (self.wc / name).write_text("new")
            self.cmd("svn", "add", name + ("@" if "@" in name else ""), cwd=self.wc)
        (self.wc / "a.java").write_text("changed")
        paths = ["a.java", "b.java", "name@v.java"]
        with patch.object(advanced, "run", wraps=advanced.run) as run:
            values = advanced.fingerprints(str(self.wc), paths)
        self.assertEqual(set(values), set(paths))
        self.assertEqual(run.call_count, 2)
        plan = server.prepare_write({"path": str(self.wc), "operation": "commit",
                                     "files": paths, "message": "batch"})
        self.cmd("svn", "propset", "custom:example", "changed", "a.java", cwd=self.wc)
        with self.assertRaisesRegex(RuntimeError, "内容或属性"):
            server.execute_write(plan["token"])

    def test_missing_delete_and_restore(self):
        file = self.wc / "a.java"
        file.unlink()
        plan = server.prepare_write({"path": str(self.wc), "operation": "revert", "files": ["a.java"]})
        server.execute_write(plan["token"])
        self.assertTrue(file.exists())
        file.unlink()
        plan = server.prepare_write({"path": str(self.wc), "operation": "delete_missing", "files": ["a.java"]})
        server.execute_write(plan["token"])
        self.assertEqual(server.read_status(str(self.wc))["a.java"]["status"], "deleted")
        with self.assertRaises(RuntimeError):
            server.prepare_write({"path": str(self.wc), "operation": "delete_missing", "files": ["a.java"]})

    def test_revert_rechecks_local_changes(self):
        file = self.wc / "a.java"
        file.write_text("first")
        plan = server.prepare_write({"path": str(self.wc), "operation": "revert", "files": ["a.java"]})
        file.write_text("second")
        with self.assertRaisesRegex(RuntimeError, "内容或属性"):
            server.execute_write(plan["token"])
        self.assertEqual(file.read_text(), "second")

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

    def test_remote_changes_log_and_pinned_update(self):
        other = self.base / "other"
        self.cmd("svn", "checkout", self.repo.as_uri(), str(other))
        (other / "a.java").write_text("remote change\n")
        (other / "new.txt").write_text("new")
        self.cmd("svn", "add", "new.txt", cwd=other)
        self.cmd("svn", "commit", "-m", "team change", cwd=other)
        (self.wc / "a.java").write_text("local change\n")
        result = server.remote_status(str(self.wc))
        changes = {row["path"]: row for row in result["changes"]}
        self.assertEqual(changes["a.java"]["status"], "modified")
        self.assertTrue(changes["a.java"]["localChanged"])
        self.assertEqual(changes["new.txt"]["status"], "added")
        entry = server.remote_log(str(self.wc))["entries"][0]
        self.assertEqual(entry["message"], "team change")
        self.assertEqual(entry["pathCount"], 2)
        self.assertEqual({p["path"]: p["action"] for p in entry["paths"]},
                         {"a.java": "M", "new.txt": "A"})
        plan = server.prepare_write({"path": str(self.wc), "operation": "update", "files": ["."]})
        self.assertIn("-r 2", plan["command"])
        (other / "later.txt").write_text("later")
        self.cmd("svn", "add", "later.txt", cwd=other)
        self.cmd("svn", "commit", "-m", "later", cwd=other)
        response = server.execute_write(plan["token"])
        self.assertIn("a.java", response["conflicts"])
        self.assertTrue((self.wc / "new.txt").exists())
        self.assertFalse((self.wc / "later.txt").exists())
        self.assertIn("later.txt", {row["path"] for row in server.remote_status(str(self.wc))["changes"]})

    def test_remote_log_filters_other_projects(self):
        other = self.base / "other"
        self.cmd("svn", "checkout", self.repo.as_uri(), str(other))
        for directory in ("project", "sibling"):
            (other / directory).mkdir()
            (other / directory / "file.txt").write_text(directory)
        self.cmd("svn", "add", "project", "sibling", cwd=other)
        self.cmd("svn", "commit", "-m", "both projects", cwd=other)
        project = self.base / "project-wc"
        self.cmd("svn", "checkout", self.repo.as_uri() + "/project", str(project))
        entry = server.remote_log(str(project))["entries"][0]
        self.assertEqual({p["path"] for p in entry["paths"]}, {".", "file.txt"})

    def test_remote_deletion(self):
        other = self.base / "other"
        self.cmd("svn", "checkout", self.repo.as_uri(), str(other))
        self.cmd("svn", "delete", "a.java", cwd=other)
        self.cmd("svn", "commit", "-m", "remove", cwd=other)
        changes = {row["path"]: row for row in server.remote_status(str(self.wc))["changes"]}
        self.assertEqual(changes["a.java"]["status"], "deleted")
        self.assertTrue((self.wc / "a.java").exists())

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
