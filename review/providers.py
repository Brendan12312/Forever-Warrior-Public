"""Subscription CLI adapters. No API keys, browser control, user config edits or retry loops."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

class Unavailable(RuntimeError):
    pass

def environment():
    if os.environ.get('CI') or os.environ.get('FW_OFFLINE_TEST'):
        raise Unavailable('live providers disabled during verification')
    env=os.environ.copy()
    billing=('ANTHROPIC_API_KEY','ANTHROPIC_AUTH_TOKEN','ANTHROPIC_BASE_URL','CLAUDE_CODE_OAUTH_TOKEN',
             'CLAUDE_CODE_USE_BEDROCK','CLAUDE_CODE_USE_VERTEX','CLAUDE_CODE_USE_FOUNDRY',
             'OPENAI_API_KEY','OPENAI_BASE_URL','CODEX_API_KEY','CODEX_HOME','CLAUDE_CONFIG_DIR')
    if any(k in env for k in billing):
        raise Unavailable('unexpected-auth-or-provider-override')
    env.update(DISABLE_AUTOUPDATER='1',DISABLE_TELEMETRY='1',DISABLE_ERROR_REPORTING='1',
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1',CLAUDE_CODE_MAX_RETRIES='0',
               CLAUDE_CODE_DISABLE_AUTO_MEMORY='1',CLAUDE_CODE_DISABLE_BACKGROUND_TASKS='1',
               CLAUDE_CODE_SKIP_PROMPT_HISTORY='1',CLAUDE_CODE_MAX_OUTPUT_TOKENS='1800',
               NO_COLOR='1')
    return env

def executable(provider):
    npm=Path(os.environ['APPDATA'])/'npm/node_modules'
    if provider=='claude':
        p=npm/'@anthropic-ai/claude-code/bin/claude.exe'
    else:
        base=npm/'@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc'
        p=base/'bin/codex.exe'
    if not p.is_file() or p.resolve()!=p:
        raise Unavailable('expected-local-cli-missing')
    return p

def command(args,cwd,env,timeout=15,data=None):
    try:
        return subprocess.run([str(x) for x in args],cwd=cwd,env=env,input=data if data is not None else b'',
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,check=False,shell=False)
    except subprocess.TimeoutExpired:
        raise Unavailable('timeout-uncertain') from None
    except OSError as exc:
        raise Unavailable('launcher-os-error-'+str(exc.errno)) from None

def decode(raw):
    return raw.decode('utf8','replace')

def check(provider,work):
    binary=executable(provider)
    env=environment()
    cli=command([binary,'--version'],work,env)
    version=re.search(r'\b\d+\.\d+\.\d+\b',decode(cli.stdout))
    if cli.returncode or not version:
        raise Unavailable('cli-version-unavailable')
    if provider=='claude':
        r=command([binary,'--safe-mode','--restricted','auth','status','--json'],work,env)
        try:
            a=json.loads(r.stdout)
        except ValueError:
            raise Unavailable('claude-status-unavailable') from None
        if (r.returncode or a.get('authMethod')!='claude.ai' or a.get('apiProvider')!='firstParty'
            or a.get('loggedIn') is not True or a.get('subscriptionType') not in {'pro','max','ultra'}):
            raise Unavailable('claude-subscription-not-confirmed')
    elif provider=='codex':
        r=command([binary,'login','status'],work,env)
        if r.returncode or not re.search(r'logged in (using|with) chatgpt',decode(r.stdout+r.stderr),re.I):
            raise Unavailable('codex-chatgpt-login-not-confirmed')
    else:
        raise Unavailable('invalid-recipient')
    return binary,env,version.group()

def arguments(provider,work,family='sonnet',effort='low'):
    if provider=='claude':
        return ['--print','--safe-mode','--restricted','--strict-mcp-config','--no-chrome',
                '--disable-slash-commands','--tools','','--permission-mode','dontAsk',
                '--permission-prompts','none','--no-session-persistence','--output-format','json',
                '--max-turns','1','--max-budget-usd','0.30','--model',family]+(['--effort',effort] if effort else [])
    opts=['-a','never','exec','--skip-git-repo-check','--sandbox','read-only','--ephemeral',
          '--ignore-user-config','--json','--color','never']
    for feature in ('apps','browser_use','computer_use','in_app_browser','shell_tool','unified_exec',
                    'hooks','plugins','multi_agent','skill_mcp_dependency_install','code_mode_host',
                    'daemon_auto_start','unbounded_connection_retries'):
        opts+=['--disable',feature]
    for setting in ('web_search="disabled"','project_doc_max_bytes=0','model_reasoning_effort="low"',
                    'history.persistence="none"','check_for_update_on_startup=false','analytics.enabled=false',
                    'sqlite_home='+json.dumps(work.as_posix()),'log_dir='+json.dumps(work.as_posix())):
        opts+=['-c',setting]
    return opts+['-']

def classify(text):
    t=text.lower()
    for label,phrases in (
        ('invalid-cli-flags',('unknown option','unknown feature','unexpected argument','unrecognized option','invalid value','cannot be used with','unknown argument')),
        ('usage-limit',('rate_limit','rate limit','usage limit','credit balance','hit your limit','insufficient_quota','billing_error','usage credits')),
        ('sign-in-unavailable',('authentication_failed','invalid_grant','not logged in','unauthorized','failed to authenticate','please run /login','refresh token','401 unauthorized')),
        ('provider-http-403',('403 forbidden','status code 403','403 {','403 error','403 request','http 403')),
        ('service-connection',('connection error','unable to connect','error sending request','unable to reach','failed to connect','certificate','econnrefused','network error','fetch failed')),
        ('windows-access-denied',('access is denied','os error 5','eperm','eacces','permission denied')),
        ('budget-cap',('error_max_budget_usd',)),
        ('invalid-model',('model_not_found','model is not supported','invalid model')),
        ('provider-error',('api error','server_error','internal error'))):
        if any(x in t for x in phrases):return label
    return 'cli-no-valid-response'

def parse(provider,r):
    out=decode(r.stdout)
    diag=decode(r.stderr)
    if provider=='codex':
        # The alias warning also occurs when commands succeed. Only classify non-warning lines.
        diag='\n'.join(l for l in diag.splitlines() if not l.strip().lower().startswith('warning:'))
    if provider=='claude':
        try:
            obj=json.loads(out)
        except ValueError:
            obj={}
        if r.returncode or obj.get('is_error') or obj.get('subtype')!='success':
            raise Unavailable(classify(str(obj.get('subtype',''))+' '+str(obj.get('result',''))+' '+diag+' '+out[:300]))
        if obj.get('num_turns')!=1 or obj.get('permission_denials'):
            raise Unavailable('unexpected-turn-or-permission')
        return obj['result']
    events=[]
    for l in out.splitlines():
        if l.strip():
            try: events.append(json.loads(l))
            except ValueError:raise Unavailable('unknown-cli-event') from None
    replies=[]
    for e in events:
        item=e.get('item',{})
        if item and item.get('type') not in {'agent_message','reasoning','plan'}:
            raise Unavailable('unexpected-tool-event')
        if e.get('type')=='item.completed' and item.get('type')=='agent_message':
            replies.append(item.get('text'))
    if r.returncode or len(replies)!=1 or not any(e.get('type')=='turn.completed' for e in events):
        raise Unavailable(classify(out+' '+diag))
    return replies[0]

def prepare(provider):
    base=Path(tempfile.gettempdir())
    if base.resolve()!=base:raise Unavailable('redirected-temp-root')
    work=Path(tempfile.mkdtemp(prefix='fw-review-',dir=base))
    binary,env,version=check(provider,work)
    env.update(TEMP=str(work),TMP=str(work),CODEX_SQLITE_HOME=str(work))
    args=[binary,*arguments(provider,work)]
    def invoke(packet):
        done=command(args,work,env,timeout=100,data=packet)
        return parse(provider,done)
    return version,invoke

def routed_response(done, target):
    """Inspect provider metadata, never use model names from generated text."""
    try:
        events = [json.loads(row) for row in done.stdout.splitlines() if row.strip()]
        starts = [e for e in events if e.get("type") == "system" and e.get("subtype") == "init"]
        results = [e for e in events if e.get("type") == "result"]
        messages = [e["message"] for e in events if e.get("type") == "assistant"]
        if len(results) != 1 or len(starts) != 1 or not messages or done.returncode:
            raise Unavailable(classify(decode(done.stdout + done.stderr)))
        init, result = starts[0], results[0]
        model = init["model"]
        observed = {m["model"] for m in messages}
        if (not re.fullmatch(r"claude-" + target["model"] + r"-[0-9][0-9-]*", model)
                or observed != {model} or set(result["modelUsage"]) != {model}):
            raise Unavailable("unexpected-claude-model")
        if (any(c.get("type") not in ("text", "thinking", "redacted_thinking")
                for m in messages for c in m["content"])
                or any(e.get("type") == "user" for e in events)):
            raise Unavailable("unexpected-tool-event")
        if (result.get("is_error") or result.get("subtype") != "success"
                or result.get("num_turns") != 1 or result.get("permission_denials")
                or result.get("stop_reason") != "end_turn"):
            raise Unavailable("invalid-completion")
        efforts = {e[k] for e in [init, *messages, result]
                   for k in ("effort", "effortLevel", "reasoning_effort") if e.get(k)}
        if efforts and target["effort"] and efforts != {target["effort"]}:
            raise Unavailable("unexpected-claude-effort")
        return result["result"], {"requested": target, "model_observed": model,
                                  "effort_observed": next(iter(efforts)) if len(efforts) == 1 else None}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise Unavailable("incomplete-claude-metadata") from None


def prepare_routed(target):
    family, effort = target["model"], target["effort"]
    allowed = {("haiku", None), ("sonnet", "medium"), ("sonnet", "high"),
               ("opus", "xhigh"), ("opus", "max")}
    if (family, effort) not in allowed:
        raise Unavailable("invalid-route")
    base = Path(tempfile.gettempdir())
    if base.resolve() != base:
        raise Unavailable("redirected-temp-root")
    work = Path(tempfile.mkdtemp(prefix="fw-route-", dir=base))
    binary, env, version = check("claude", work)
    if any(k.startswith(("ANTHROPIC_DEFAULT_", "ANTHROPIC_MODEL", "CLAUDE_CODE_EFFORT_LEVEL",
                         "CLAUDE_CODE_SUBAGENT_MODEL")) for k in env):
        raise Unavailable("model-override")
    env.update(TEMP=str(work), TMP=str(work))
    argv = [binary, *arguments("claude", work, family, effort), "--verbose"]
    argv[argv.index("--output-format")+1] = "stream-json"

    def invoke(packet):
        done = command(argv, work, env, timeout=300, data=packet)
        reply, evidence = routed_response(done, target)
        return reply, dict(evidence, cli_version=version)
    return invoke


def codex_readiness():
    """Check the current launcher's own context. Never rely on a stored comparison."""
    from diagnostics import check_codex
    try:
        environment()
        binary=executable('codex')
        info=check_codex.probe()
        usual=info.get('normal',{})
        if (info.get('chatgpt_login') is True and usual.get('initialized') is True
            and usual.get('allowance')=='available' and usual.get('exit')==0
            and not usual.get('fatal') and not usual.get('forced_stop')
            and info.get('binary_sha256')==file_hash(binary)):
            return 'ready'
        return 'preflight-incomplete'
    except (OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired,Unavailable):
        return 'preflight-unavailable'

def file_hash(path):
    import hashlib
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()
