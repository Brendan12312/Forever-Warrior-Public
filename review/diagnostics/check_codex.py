"""Read-only Codex CLI startup checks. No task, model prompt, account details or changes to permissions."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import tempfile
import threading

HERE = Path(__file__).resolve().parent
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def status(text):
    s = text.lower()
    for needle, code in [
        ("os error 5", "windows-access-denied"), ("access is denied", "windows-access-denied"),
        ("permission denied", "access-denied"), ("unauthorized", "sign-in-rejected"),
        ("not logged in", "sign-in-required"), ("not available for", "unsupported-account"),
        ("not authenticated", "sign-in-required"), ("forbidden", "forbidden"),
        ("timeout", "timeout"), ("timed out", "timeout"), ("unknown option", "options"),
        ("connection", "connectivity"), ("error sending request", "connectivity"),
    ]:
        if needle in s:
            return code
    return "other"


def classify(stderr):
    # A warning about the temporary PATH alias can occur even when a command succeeds.
    lines = stderr.splitlines()
    errors = [s for s in lines if re.match(r"^\s*(?:error|fatal)\s*:", s, re.I)]
    return {"alias_warning":any("arg0" in line or "path aliases" in line.lower() for line in lines),
            "fatal":status(" ".join(errors)) if errors else None}


def run_check(exe, args, cwd, env):
    return subprocess.run([exe, *args], cwd=cwd, env=env, timeout=15, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=FLAGS,
                          encoding="utf-8", errors="replace", shell=False)


def handshake(exe, cwd, env, config, probe_limits):
    proc = subprocess.Popen([exe, "app-server", "--stdio", *config], env=env, cwd=cwd,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=FLAGS, shell=False)
    events = queue.Queue()
    diag = []
    def collect():
        for line in proc.stdout:
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and obj.get("id") in (1,2):
                    events.put(obj)
            except ValueError:
                continue
        events.put(None)
    def errors():
        for line in proc.stderr:
            if len(diag)<64:
                diag.append(line.decode("utf-8","replace"))
    threads = [threading.Thread(target=target,daemon=True) for target in (errors,collect)]
    for t in threads:t.start()
    def send(body):
        proc.stdin.write((json.dumps(body)+"\n").encode("utf-8"))
        proc.stdin.flush()
    result={"initialized":False,"allowance":"not-queried"}
    try:
        send({"method":"initialize","id":1,"params":{
              "clientInfo":{"name":"fw_preflight","version":"1.0.0"},"capabilities":{}}})
        first=events.get(timeout=12)
        if first and first.get("id")==1 and "result" in first:
            result["initialized"]=True
            send({"method":"initialized"})
            if probe_limits:
                send({"method":"account/rateLimits/read","id":2})
                ans=events.get(timeout=15)
                if ans and ans.get("id")==2 and "result" in ans:
                    limits=ans["result"].get("rateLimits") or {}
                    windows=[limits.get(k) for k in ("primary","secondary") if isinstance(limits.get(k),dict)]
                    usage = [w.get("usedPercent") for w in windows]
                    valid = usage and all(type(v) in (int, float) and 0 <= v <= 100 for v in usage)
                    full = limits.get("rateLimitReachedType") or (valid and max(usage) >= 100)
                    result["allowance"]="limit-reported" if full else ("available" if valid else "no-window-returned")
                else:
                    result["allowance"]="unconfirmed-"+status(str((ans or {}).get("error","")))
        else:
            result["startup"]="ended-before-initialize" if not first else "init-rejected"
    except (queue.Empty, OSError) as exc:
        result["startup"]="timeout" if isinstance(exc,queue.Empty) else "pipe-closed"
    finally:
        try:proc.stdin.close()
        except OSError:pass
        try:proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            result["forced_stop"]=True
        for t in threads:t.join(timeout=1)
        result.update(classify("".join(diag)))
        result["exit"]=proc.returncode
    return result


def probe():
    if os.environ.get("CI") or os.environ.get("FW_OFFLINE_TEST"):
        return {"model_prompts":0,"conclusion":"offline-only"}
    result={"model_prompts":0}
    base=Path(os.environ["APPDATA"])/"npm/node_modules/@openai/codex/node_modules/@openai/codex-win32-x64"
    exe=base/"vendor/x86_64-pc-windows-msvc/bin/codex.exe"
    if not exe.is_file() or exe.resolve()!=exe:
        return dict(result,conclusion="expected-install-missing")
    env=os.environ.copy()
    if any(k in env for k in ("CODEX_API_KEY","OPENAI_API_KEY","OPENAI_BASE_URL","CODEX_HOME")):
        return dict(result,conclusion="different-environment-no-probe")
    work=Path(tempfile.mkdtemp(prefix="FW-cli-check-"))
    env.update(TMP=str(work),TEMP=str(work),CODEX_SQLITE_HOME=str(work),NO_COLOR="1")
    config=[]
    for c in ("sqlite_home="+json.dumps(work.as_posix()),"log_dir="+json.dumps(work.as_posix()),
              "check_for_update_on_startup=false","analytics.enabled=false","project_doc_max_bytes=0",
              'history.persistence="none"'):
        config.extend(["-c",c])
    v=run_check(exe,["--version"],work,env)
    m=re.search(r"\b\d+\.\d+\.\d+\b",v.stdout)
    result["version"]=m[0] if m else "unknown"
    result["binary_sha256"]=hashlib.sha256(exe.read_bytes()).hexdigest()
    who=run_check(exe,["login","status"],work,env)
    result["chatgpt_login"]=bool(who.returncode==0 and re.search(r"logged in (using|with) chatgpt",who.stdout+who.stderr,re.I))
    result["login_alias_warning"]=classify(who.stderr)["alias_warning"]
    result["normal"]=handshake(exe,work,env,config,result["chatgpt_login"])
    n=result["normal"]
    if not n["initialized"]:
        isolate=work/"empty-profile"
        isolate.mkdir()
        isolated=dict(env,CODEX_HOME=str(isolate))
        result["empty_profile"]=handshake(exe,work,isolated,config,False)
        result["conclusion"]="profile-dependent-startup-failure" if result["empty_profile"]["initialized"] else "startup-failure"
    elif not result["chatgpt_login"]:result["conclusion"]="login-unconfirmed"
    elif n["allowance"]=="available":result["conclusion"]="startup-and-allowance-ok"
    else:result["conclusion"]="started-check-allowance"
    return result


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--baseline",action="store_true",help="Label this run as the managed baseline")
    args=ap.parse_args()
    try:
        r=probe()
    except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
        r={"conclusion":"diagnostic-incomplete","exception":type(exc).__name__,"model_prompts":0}
    t=datetime.datetime.now().astimezone()
    r["time"]=t.isoformat(timespec="seconds")
    label="baseline" if args.baseline else "comparison"
    path=HERE/(label+"-"+t.strftime("%Y%m%d-%H%M%S-%f")+".json")
    raw=json.dumps(r,indent=2)+"\n"
    try:
        with path.open("x",encoding="utf-8") as f:f.write(raw)
        print("Saved",path.name)
    except OSError:
        print("Unable to save the result beside the diagnostic.")
    print(raw)


if __name__=="__main__":
    main()
