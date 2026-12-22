"""Installed local review entry point. Never run this from a pull request checkout."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.request

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import relay as core  # noqa: E402


def fetch(config, route):
    # Public API only. No access token, local Git credentials or remote code execution.
    req = urllib.request.Request("https://api.github.com/repos/" + config["repository"] + "/" + route,
                                 headers={"User-Agent": "local-review-check", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=20) as response:
        core.require(response.geturl() == req.full_url, "redirected repository")
        data = response.read(3_000_001)
    core.require(len(data) <= 3_000_000, "oversized API response")
    return json.loads(data)


def wait_for_ci(config, key, get, timeout):
    deadline = time.monotonic() + timeout
    while True:
        runs = get("actions/runs?event=pull_request&per_page=15&head_sha=" + key["head"])
        matches = [r for r in runs["workflow_runs"] if r["workflow_id"] == config["workflow_id"]
                   and any(p["number"] == key["number"] and p["base"]["sha"] == key["base"]
                           for p in r["pull_requests"])]
        if matches:
            run = max(matches, key=lambda r: r["id"])
            if run["status"] == "completed":
                jobs = get("actions/runs/" + str(run["id"]) + "/jobs?per_page=100")["jobs"]
                # A ready event can arrive before GitHub queues its run. Ignore earlier holds.
                released = any(j["name"] == core.GATE and any(
                    s["name"] == core.RELEASE and s["conclusion"] == "success" for s in j["steps"] or [])
                               for j in jobs)
                if released or run["conclusion"] != "success":
                    return core.eligible(config, key, run, jobs)
        core.require(time.monotonic() < deadline, "CI release missing or still pending")
        time.sleep(25)


def run(config, root, number, head, mode, get, prepare, payload=None, wait=0):
    if mode == "status":
        return core.status(root, number, head)
    preview = mode == "preview"

    def current():
        fresh = core.binding(config, get(f"pulls/{number}"), number, head, preview=preview)
        core.require(fresh == key, "base or PR changed")

    key = core.binding(config, get(f"pulls/{number}"), number, head, preview=preview)
    path = core.directory(root, key)
    if mode == "finish":
        return core.decide(root, key, payload, current)
    if mode == "receipt":
        review = core.verified(path, key)
        decision = core.read(path / "decision.json")
        core.require(decision["review_sha256"] == core.digest(core.encode(review)), "wrong decision")
        core.require(type(payload) is int and payload > 0, "invalid review ID")
        remote = get(f"pulls/{number}/reviews/{payload}")
        core.require(remote["commit_id"] == head and remote["user"]["id"] == config["owner_id"]
                     and remote["state"] == "COMMENTED" and "FW-Review " + head in remote["body"],
                     "unconfirmed comment")
        core.put(path / "published.json", {"head": head, "id": payload})
        return {"published": payload}
    if not preview and path.exists():
        if (path / "decision.json").exists():
            return {"state": "published" if (path / "published.json").exists()
                    else "publication-unconfirmed", "redispatch": False}
        return {"state": "cached", "review": core.verified(path, key)}
    if mode == "check" and core.routing_dir(root, key).exists():
        return {"state": "routing-claimed", "redispatch": False}
    run_id = None if preview else wait_for_ci(config, key, get, wait)
    files = core.changes(key, get("compare/" + key["base"] + "..." + key["head"]))
    if mode in ("preview", "check"):
        current()
        return {"state": "offline-preview" if preview else "ready", "key": key, "run": run_id,
                "floor": core.minimum(files), "patch_bytes": len(core.encode(files)), "files": sorted(files)}
    if mode == "plan":
        return {"state": "planned", "plan": core.propose(root, key, run_id, files, payload, prepare, current)}
    if mode == "started":
        return core.started(root, key, run_id, files, payload, current)
    core.require(mode == "review", "invalid operation")
    return {"state": "reviewed", "review": core.exchange(root, key, run_id, files, payload, prepare, current)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("status", "preview", "check", "plan", "started", "review", "finish", "receipt"))
    parser.add_argument("number", type=int)
    parser.add_argument("head")
    parser.add_argument("--wait", type=int, choices=range(0, 481), default=0, metavar="SECONDS")
    args = parser.parse_args()
    core.require(sys.flags.isolated and not os.environ.get("CI") and not os.environ.get("GITHUB_ACTIONS"),
                 "run locally in isolated Python")
    config = core.read(HERE / "binding.json")
    core.require(re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", config["repository"]), "bad repository")
    root = HERE.parent / "records"
    core.require(root.resolve() == root and root.is_dir(), "invalid receipt directory")

    def prepare(target):
        import providers
        return providers.prepare_routed(target)

    payload = None
    if args.mode in ("plan", "started", "review", "finish", "receipt"):
        raw = sys.stdin.buffer.read(20001)
        core.require(len(raw) <= 20000, "oversized submission")
        payload = core.response_object(raw.decode("utf-8-sig"))
    response = run(config, root, args.number, args.head, args.mode,
                   lambda path: fetch(config, path), prepare, payload, args.wait)
    print(json.dumps(response, ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Never put provider output, source, environment or credentials in an error message.
        detail = str(exc) if type(exc) is ValueError and exc.__traceback__.tb_next else ""
        if not re.fullmatch("[a-zA-Z ,]+", detail):
            detail = ""
        print(json.dumps({"state": "stopped", "error": type(exc).__name__, "reason": detail, "retry": False}))
        sys.exit(2)
