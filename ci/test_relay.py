"""End-to-end offline events. All branches, accounts, jobs and provider replies are fixtures."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import local_pr
import relay as r


class Coordination(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.head, self.base = "a" * 40, "b" * 40
        self.cfg = dict(repository="owner/project", owner_id=7, repository_id=11, workflow_id=12)
        repo = dict(full_name="owner/project", id=11, owner={"id": 7}, private=False)
        self.pr = dict(number=5, state="open", merged=False, draft=False, user=dict(type="User", id=7),
                       base=dict(ref="main", repo=repo, sha=self.base), changed_files=1,
                       head=dict(ref="codex/example", repo=deepcopy(repo), sha=self.head))
        self.run = dict(id=90, event="pull_request", workflow_id=12, path=".github/workflows/ci.yml",
                        head_sha=self.head, head_repository=repo, repository=repo, actor=dict(id=7),
                        triggering_actor=dict(id=7), run_attempt=1, status="completed", conclusion="success",
                        pull_requests=[deepcopy(self.pr)])
        self.jobs = [dict(name=name, head_sha=self.head, run_id=90, conclusion="success", steps=[])
                     for name in (*r.NEEDED, r.GATE)]
        self.jobs[-1]["steps"] = [dict(name=r.RELEASE, conclusion="success")]
        self.file = dict(filename="README.md", additions=1, deletions=1, status="modified",
                         patch="@@ -1 +1 @@\n-old\n+new")
        self.diff = dict(base_commit=dict(sha=self.base), merge_base_commit=dict(sha=self.base),
                         commits=[dict(sha=self.head)], files=[self.file])
        self.key = r.binding(self.cfg, self.pr, 5, self.head)
        self.folder = r.directory(self.root, self.key)
        self.issue = dict(file="README.md", line=1, severity="low", issue="Check the revision",
                          test="Reject any old reply")
        self.sent = []
        self.prepare = Mock(return_value=self.provider)
        self.response = dict(commit_id=self.head, user=dict(id=7), state="COMMENTED",
                             body="FW-Review " + self.head)

    def provider(self, data):
        self.sent.append(data)
        task = json.loads(data.split(b"\n", 1)[1])
        return json.dumps({"challenge": r.digest(r.encode(task))[:24], "findings": [self.issue]})

    def get(self, path):
        if path == "pulls/5":
            return self.pr
        if path.startswith("actions/runs?"):
            return {"workflow_runs": [self.run]}
        if path == "actions/runs/90/jobs?per_page=100":
            return {"jobs": self.jobs}
        if path == "compare/" + self.base + "..." + self.head:
            return self.diff
        if path == "pulls/5/reviews/16":
            return self.response
        raise AssertionError(path)

    def call(self, mode="review", payload=None):
        return local_pr.run(self.cfg, self.root, 5, self.head, mode, self.get,
                            self.prepare, [] if payload is None else payload)


    def test_runtime_policy_loads_in_flat_install(self):
        import importlib.util
        import policy
        folder = Path(policy.__file__).resolve().parent
        for name in ("policy.py", "files.txt"):
            (self.root / name).write_bytes((folder / name).read_bytes())
        spec = importlib.util.spec_from_file_location("installed_policy", self.root / "policy.py")
        installed = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(installed)
        self.assertEqual(installed.ALLOWED, policy.ALLOWED)

    def test_gate_constant_matches_workflow(self):
        import policy
        ci = (policy.ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        for name in (*r.NEEDED, r.GATE, r.RELEASE):
            self.assertEqual(ci.count("name: " + name + "\n"), 1)
        self.assertIn("ready_for_review", ci)
        self.assertIn("github.event.pull_request.head.repo.id == github.event.repository.id", ci)
        self.assertIn("!github.event.pull_request.draft", ci)
        section = ci.split("\n  coordinate:", 1)[1]
        self.assertIn("needs: required", section)
        self.assertIn("permissions: {}", section)
        self.assertNotIn("uses:", section)
        self.assertNotIn("secrets.", section)

    def test_forward_route_and_comment(self):
        self.assertEqual(self.call("check")["run"], 90)
        review = self.call(payload=[self.issue])["review"]
        self.assertNotIn(b"codex_review", self.sent[0])
        self.assertEqual(review["claude"], [self.issue])
        self.assertEqual(self.call()["review"], review)
        with self.assertRaises(ValueError):
            self.call("finish", {})
        actions = {"codex-1": dict(action="dismiss", reason="Evidence contradicts this report"),
                   "claude-1": dict(action="fix", reason="This condition is missing")}
        self.assertEqual(self.call("finish", actions)["open_issues"], ["claude-1"])
        self.assertEqual(self.call()["state"], "publication-unconfirmed")
        self.response["state"] = "APPROVED"
        with self.assertRaises(ValueError):
            self.call("receipt", 16)
        self.response["state"] = "COMMENTED"
        self.assertEqual(self.call("receipt", 16), {"published": 16})
        self.assertEqual(self.call()["state"], "published")
        self.prepare.assert_called_once()

    def test_claude_origin_receives_codex_critique(self):
        self.pr["head"]["ref"] = "claude/proposal"
        self.call(payload=[self.issue])
        self.assertIn(b"codex_review", self.sent[0])
        self.assertIn(self.issue["test"].encode(), self.sent[0])

    def test_draft_preview_only(self):
        self.pr["draft"] = True
        self.assertEqual(self.call("preview")["state"], "offline-preview")
        with self.assertRaises(ValueError):
            self.call()
        self.prepare.assert_not_called()

    def test_foreign_or_changed_input(self):
        original = deepcopy(self.pr)
        for section, value in [("head", dict(repo=dict(self.pr["head"]["repo"], id=222))),
                               ("user", dict(type="Bot")), ("head", dict(sha="c"*40)),
                               ("base", dict(ref="other")), ("user", dict(id=333))]:
            self.pr = deepcopy(original)
            self.pr[section].update(value)
            with self.assertRaises(ValueError):
                self.call()
        self.prepare.assert_not_called()

    def test_unverified_jobs(self):
        for prop, bad in [("run_attempt", 2), ("conclusion", "failure"), ("actor", dict(id=9)),
                          ("path", "another.yml"), ("head_repository", dict(id=123)),
                          ("triggering_actor", dict(id=10)), ("pull_requests", [])]:
            with patch.dict(self.run, {prop: bad}), self.assertRaises(ValueError):
                self.call()
        for job in self.jobs:
            for state in ["skipped", "cancelled", "failure"]:
                with patch.dict(job, conclusion=state), self.assertRaises(ValueError):
                    self.call()
        self.jobs[-1]["steps"][0]["conclusion"] = "skipped"
        with self.assertRaises(ValueError):
            self.call()
        self.jobs.append(self.jobs[0])
        with self.assertRaises(ValueError):
            r.eligible(self.cfg, self.key, self.run, self.jobs)
        self.prepare.assert_not_called()

    def test_no_binary_private_or_truncated_changes(self):
        for delta in [dict(filename=".env"), dict(additions=2), dict(patch=""),
                      dict(patch="@@ -1 +1 @@\n-old\n+ghp_" + "s"*36),
                      dict(status="renamed"), dict(patch="@@ -1 +1 @@\n-x\n+" + "x"*180001)]:
            with patch.dict(self.file, delta), self.assertRaises(ValueError):
                self.call()
        self.diff["files"] = []
        with self.assertRaises(ValueError):
            self.call()
        self.prepare.assert_not_called()

    def test_unavailable_does_not_claim(self):
        self.prepare.side_effect = RuntimeError("missing local login")
        with self.assertRaises(RuntimeError):
            self.call()
        self.assertFalse(self.folder.exists())

    def test_timeout_or_interrupted_claim(self):
        self.prepare.return_value = Mock(side_effect=TimeoutError())
        with self.assertRaises(TimeoutError):
            self.call()
        self.assertTrue((self.folder / "stopped.json").exists())
        with self.assertRaises(ValueError):
            self.call()
        self.prepare.assert_called_once()

    def test_change_during_call(self):
        def stale(data):
            self.pr["base"]["sha"] = "c"*40
            return self.provider(data)
        self.prepare.return_value = stale
        with self.assertRaises(ValueError):
            self.call()
        self.assertFalse((self.folder / "complete.json").exists())

    def test_duplicate_claim_and_modified_receipt(self):
        files = r.changes(self.key, self.diff)
        first = self.call()["review"]
        self.assertEqual(r.exchange(self.root, self.key, 90, files, [], self.prepare, lambda: None), first)
        with self.assertRaises(ValueError):
            r.exchange(self.root, self.key, 91, files, [], self.prepare, lambda: None)
        (self.folder / "review.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.call()
        self.assertEqual(len(self.sent), 1)

    def test_no_command_or_unbound_result(self):
        for item in [dict(self.issue, file="outside"), dict(self.issue, line=True),
                     dict(self.issue, test="send @everyone"), dict(self.issue, issue="two\nlines")]:
            with self.assertRaises(ValueError):
                self.call(payload=[item])
        self.prepare.assert_not_called()
        for bad in ['{"challenge":"x","findings":[],"extra":true}', '{"challenge":"old","findings":[]}',
                    '{"challenge":"a","challenge":"x","findings":[]}', 'not-json']:
            with self.assertRaises(ValueError):
                r.parse_reply(bad, "x", {})
