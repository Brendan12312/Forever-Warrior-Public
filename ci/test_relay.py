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
        self.manager = {"tier": "routine", "reason": "Simple wording only"}
        self.opinion = "routine"
        self.launch = {"model":"gpt-6-luna", "effort":"low", "worker":"fixture-worker"}
        self.audit = Mock(return_value=self.assess)
        self.prepare = Mock(return_value=self.provider)
        self.response = dict(commit_id=self.head, user=dict(id=7), state="COMMENTED",
                             body="FW-Review " + self.head)

    def assess(self, data):
        self.audit_packet = data
        files = json.loads(data.split(b"\n", 1)[1])
        key = r.binding(self.cfg, self.pr, 5, self.head)
        challenge = r.digest(r.encode({"revision":key, "patches":files}))[:24]
        return json.dumps(dict(challenge=challenge, tier=self.opinion, reason="Independent assessment")), {}

    def provider(self, data):
        self.sent.append(data)
        task = json.loads(data.split(b"\n", 1)[1])
        return json.dumps({"challenge": r.digest(r.encode(task))[:24], "findings": [self.issue]}), {}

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
        if mode == "review":
            if not r.routing_dir(self.root, self.key).exists():
                self.call("plan", self.manager)
                self.call("started", self.launch)
            if not isinstance(payload, dict):
                payload = {"launch": self.launch, "findings": [] if payload is None else payload}
        return local_pr.run(self.cfg, self.root, 5, self.head, mode, self.get,
                            self.audit if mode == "plan" else self.prepare, payload)


    def test_tiers_and_one_line_floors(self):
        basic = self.manager
        for name, tier in (("README.md", "routine"), ("ci/test_relay.py", "standard"),
                           ("review/flow.py", "advanced"), ("ci/policy.py", "critical"),
                           (".github/workflows/ci.yml", "critical")):
            self.assertEqual(r.select({name: "one"}, basic, basic)["tier"], tier)
        self.assertEqual(r.minimum({"README.md": "credentials"}), "complex")
        self.assertEqual(r.minimum({"README.md": "x"*80000}), "critical")
        self.assertEqual(r.select({"README.md": "text"}, basic, dict(basic, tier="complex"))["claude"],
                         {"model": "opus", "effort": "xhigh"})
        self.assertEqual(r.select({"README.md": "text"}, dict(basic, tier="critical"), basic)["codex"],
                         {"model": "gpt-6.3-astra", "effort": "max"})

    def test_blind_auditor_and_single_slot(self):
        self.opinion = "critical"
        plan = self.call("plan", self.manager)["plan"]
        self.assertNotIn(self.manager["reason"].encode(), self.audit_packet)
        self.assertEqual(plan["route"]["tier"], "critical")
        self.assertEqual(self.call("check")["state"], "routing-claimed")
        with self.assertRaises(ValueError):
            self.call("plan", self.manager)
        self.audit.assert_called_once()
        for item in (self.launch, dict(self.launch, model="gpt-6.3-astra", effort="xhigh"),
                     dict(plan["route"]["codex"], worker="")):
            with self.assertRaises(ValueError):
                self.call("started", item)
        right = dict(plan["route"]["codex"], worker="fixture")
        self.call("started", right)
        with self.assertRaises(FileExistsError):
            self.call("started", right)
        with self.assertRaises(ValueError):
            self.call()
        self.prepare.assert_not_called()

    def test_bad_assessment_stops_and_is_not_retried(self):
        self.opinion = "fastest"
        with self.assertRaises(ValueError):
            self.call("plan", self.manager)
        with self.assertRaises(ValueError):
            self.call("plan", self.manager)
        self.audit.assert_called_once()
        self.assertEqual(self.call("status")["state"], "unconfirmed")
        self.prepare.assert_not_called()

    def test_tamper_or_wrong_run_prevents_start(self):
        self.call("plan", self.manager)
        self.file["patch"] = self.file["patch"].replace("new", "different")
        with self.assertRaises(ValueError):
            self.call("started", self.launch)
        p = r.routing_dir(self.root, self.key) / "route.json"
        p.write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.call("status")
        self.prepare.assert_not_called()

    def test_launch_cannot_change_and_status_is_local(self):
        self.assertEqual(self.call("status")["state"], "unclaimed")
        self.call("plan", self.manager)
        self.call("started", self.launch)
        for field in ("model", "worker", "effort"):
            with self.assertRaises(ValueError):
                self.call(payload=dict(launch=dict(self.launch, **{field:"other"}), findings=[]))
        self.prepare.assert_not_called()
        self.call(payload=[dict(self.issue, severity="high")])
        with self.assertRaises(ValueError):
            self.call("finish", {k:dict(action="dismiss", reason="No evidence") for k in ("codex-1","claude-1")})
        self.call("finish", {k:dict(action="escalate", reason="Requires investigation") for k in ("codex-1","claude-1")})
        result = local_pr.run(self.cfg, self.root, 5, self.head, "status", None, None)
        self.assertEqual(result["state"], "open issues")
        self.assertEqual(len(result["events"]), 6)
        self.assertEqual(result["launch_reported"], self.launch)
        self.assertNotIn("issue", result["launch_reported"])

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
        self.assertEqual(r.exchange(self.root, self.key, 90, files, dict(launch=self.launch,findings=[]), self.prepare, lambda: None), first)
        with self.assertRaises(ValueError):
            r.exchange(self.root, self.key, 91, files, dict(launch=self.launch,findings=[]), self.prepare, lambda: None)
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
