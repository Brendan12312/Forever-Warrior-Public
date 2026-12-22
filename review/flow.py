"""One local entry point for authors and active reviewers."""
import argparse
import json
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parent))
import bridge as b
import active

def status(home):
    rows=[]
    for job in sorted((home/'jobs').glob('FW-*')):
        if not b.re.fullmatch('FW-[0-9]{3,8}',job.name):continue
        b.regular(job)
        status={'id':job.name,'stage':'unresolved'}
        if (job/'request.json').is_file():
            claim=b.load(job/'request.json')
            req,raw=b.packet(home,job.name,claim['author'])
            b.verify_binding(req,claim)
            b.ensure(claim['packet']==raw.decode(),'changed source')
            status.update(author=req['author'],reviewer=req['reviewer'],mode=claim['mode'],sha256=req['sha256'])
            if (job/'stopped.json').is_file():
                stop=b.verify_binding(req,b.load(job/'stopped.json'))
                status.update(stage='stopped',reason=stop['reason'],automatic_retry=False)
            elif (job/'validated.json').is_file():
                answer=b.complete(home,job,req,b.load(job/'answer.json'))
                receipt=b.verify_binding(req,b.load(job/'validated.json'))
                b.ensure(receipt['stage']=='validated' and receipt['reply_sha256']==answer['reply_sha256'],'invalid receipt')
                status.update(stage='needs-author-decision',verdict=answer['verdict'],reply_sha256=answer['reply_sha256'])
                if (job/'decision.json').is_file():
                    d=b.verify_binding(req,b.load(job/'decision.json'))
                    b.ensure(d['reply_sha256']==answer['reply_sha256'],'stale author decision')
                    lines='\n'.join(' | '.join((x['finding'],x['action'],x['reason'])) for x in d['findings'])
                    b.ensure(b.decisions(lines,answer['reply'])==d['findings'],'disposition mismatch')
                    opened=[f['finding'] for f in d['findings'] if f['open_issue']]
                    b.ensure(opened==d['open_issues'],'open item mismatch')
                    status.update(stage='open-issues' if opened else 'decided',open_issues=opened)
            elif (job/'inbound.json').is_file() or (job/'answer.json').is_file():
                status['stage']='check-saved-answer'
            else:status['stage']=claim['stage']
        rows.append(status)
    return {'jobs':rows,'new_invocations':0}

def author(home,key,who,selected,wait):
    req,raw=b.packet(home,key,who)
    job=home/'jobs'/key
    if job.exists():
        b.regular(job)
        b.ensure((job/'request.json').exists(),'unresolved claim, no resubmission')
        prev=b.verify_binding(req,b.load(job/'request.json'))
        route=prev['mode']
    else:
        b.ensure(selected,'no request on record')
        # Only a NEW explicitly selected packet can trigger the preflight.
        # Never fail over after a dispatch attempt. Its delivery could be uncertain.
        route='live' if who=='codex' or b.providers.codex_readiness()=='ready' else 'mailbox'
        b.ensure(b.packet(home,key,who)==(req,raw),'packet changed during route selection')
    if route=='live':
        return b.review(home,key,who,b.providers.prepare,'live',selected)
    if route=='active':
        return active.send(home,key,who,1,False)
    b.ensure(route=='mailbox','unknown route')
    result=active.queue_once(home,key,who,selected)
    until=time.monotonic()+wait
    while result['stage']=='queued' and time.monotonic()<until:
        if (job/'inbound.json').exists():
            result=active.retrieve(home,key,who)
            break
        time.sleep(.4)
    return result

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('op',choices=('submit','read','pickup','answer','decide','status'))
    ap.add_argument('id',nargs='?')
    ap.add_argument('--as',dest='who',choices=('codex','claude'))
    ap.add_argument('--sha256')
    ap.add_argument('--wait',type=int,default=0)
    ap.add_argument('--selected-sanitised',action='store_true')
    a=ap.parse_args()
    b.ensure(0<=a.wait<=600,'local wait exceeds allowed limit')
    if a.op!='status':b.ensure(a.who,'role is required')
    if a.op not in ('status','pickup'):b.ensure(a.id,'ID is required')
    if a.op=='status':result=status(b.HOME)
    elif a.op=='pickup':result=active.pickup(b.HOME,a.who,a.wait)
    elif a.op=='answer':result=active.answer(b.HOME,a.id,a.who,a.sha256,sys.stdin.read(5001))
    elif a.op=='decide':result=b.respond(b.HOME,a.id,a.who)
    else:
        if a.op=='submit':
            b.ensure(a.selected_sanitised,'only a selected sanitised packet may be submitted')
        result=author(b.HOME,a.id,a.who,a.op=='submit',a.wait)
    print(json.dumps(result,ensure_ascii=True))
if __name__=='__main__':
    try:main()
    except (b.Refused,b.providers.Unavailable) as exc:
        print(json.dumps(dict(status='stopped',reason=str(exc),automatic_retry=False)))
        raise SystemExit(2) from None
    except Exception as exc:
        print(json.dumps(dict(status='stopped',reason=type(exc).__name__,automatic_retry=False)))
        raise SystemExit(3) from None
