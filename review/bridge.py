"""Forever Warrior single-review broker. The current author stays in control."""
import argparse
import contextlib
import datetime
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import stat
import sys
import uuid
import time
HOME=Path(__file__).resolve().parent
sys.path.insert(0,str(HOME))
import providers  # noqa: E402

PINS={'FW-001':'fa1c9e0ecf0327f30c06aac0285009cd470f8fc596a1a44f92367733aa5090f1',
      'FW-002':'a6ae058280c066067632ff69f70c87feff24d1e2d45c0488fcaf000ab41216be'}
def digest(b):return hashlib.sha256(b).hexdigest()
def now():return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')
class Refused(Exception):pass
def ensure(ok,msg):
    if not ok: raise Refused(msg)

def regular(path):
    info=path.lstat()
    ensure(not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT and path.resolve()==path,
           'redirected path refused')
    return info

def load(path):
    ensure(stat.S_ISREG(regular(path).st_mode),'not a regular file')
    return json.loads(path.read_text(encoding='utf8'))

def save(path,obj):
    # Write, flush, then publish by a no-replace rename on Windows.
    regular(path.parent)
    pending=path.with_name('.'+uuid.uuid4().hex+'.pending')
    with pending.open('xb') as f:
        f.write((json.dumps(obj,ensure_ascii=False,indent=2)+'\n').encode())
        f.flush()
        os.fsync(f.fileno())
    pending.rename(path)

@contextlib.contextmanager
def exclusive(base,wait=0):
    regular(base)
    name=base/'broker.lock'
    if os.path.lexists(name):regular(name)
    with name.open('a+b') as fh:
        fh.seek(0)
        deadline=time.monotonic()+wait
        while True:
            try:
                msvcrt.locking(fh.fileno(),msvcrt.LK_NBLCK,1)
                break
            except OSError:
                if time.monotonic()>=deadline:
                    raise Refused('broker busy, no second invocation') from None
                time.sleep(.02)
        try:yield
        finally:
            fh.seek(0)
            msvcrt.locking(fh.fileno(),msvcrt.LK_UNLCK,1)

def safe(text):
    ensure(isinstance(text,str) and 0<len(text.encode())<=5000,'empty or oversized text')
    ensure(not any(ord(c)<32 and c not in '\n\r\t' for c in text),'control characters')
    ensure(not re.search(r'(?i)([A-Z]:[\\/]|\\\\|/users/|/home/|\.credentials|wcl_credentials|https?://|'
                         r'\b(?:api[_ -]?key|password|access[_ -]?token|authorization)\s*[:=]|'
                         r'Bearer\s+\S+|sk-[a-z0-9_-]{10,}|[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}|'
                         r'\b\d{5,}#\d|-----BEGIN [^-]*PRIVATE KEY|(?:^|\s)[A-Za-z0-9_-]{36,}(?:\s|$))',text),
           'potential private data, use a curated short packet')
    return text

def packet(home,key,author):
    ensure(re.fullmatch(r'FW-[0-9]{3,8}',key),'invalid ID')
    ensure(author in ('codex','claude'),'invalid author')
    reviewer='claude' if author=='codex' else 'codex'
    path=home/'packets'/(key+'.md')
    regular(path.parent)
    info=regular(path)
    ensure(stat.S_ISREG(info.st_mode) and info.st_size<=5000,'packet must be a short file')
    raw=path.read_bytes()
    sha=digest(raw)
    if key in PINS: ensure(sha==PINS[key],'pinned packet changed')
    body=safe(raw.decode('utf8'))
    line=re.search(r'(?m)^Review ID (FW-\d+)\. Reply ID (FW-\d+)\. Challenge code (FWR-[0-9A-F]{4,24})\. Origin (Codex|Claude)\. Reviewer (Claude|Codex)\. One response only\.\s*$',body)
    ensure(line and line[1]==line[2]==key and line[4].lower()==author and line[5].lower()==reviewer,
           'ID or direction mismatch')
    ensure(body.count('Review ID ')==1 and body.count('Challenge code ')==1,'duplicate envelope')
    ensure(key+' '+line[3] in body,'missing return challenge')
    meta=dict(id=key,sha256=sha,author=author,reviewer=reviewer,challenge=line[3],attempt=1)
    return meta,raw

def validate(req,text):
    ensure(isinstance(text,str),'no text reply')
    text=safe(text.strip('\r\n')).replace('\r\n','\n')
    lines=text.splitlines()
    ensure(lines[0]==req['id']+' '+req['challenge'],'wrong response ID or challenge')
    body=[l.strip() for l in lines[1:] if l.strip()]
    ensure(len(body)>=2 and body[0] in ('Proceed','Revise','Block'),'verdict or body missing')
    ensure(8<=len(text.split())<(160 if req['id']=='FW-002' else 250),'invalid word count')
    ensure(len(re.findall(r'(?m)^FW-\d+ FWR-',text))==1,'multiple reply headers')
    return dict(reply=text,verdict=body[0],reply_sha256=digest(text.encode()))

def verify_binding(req,obj):
    ensure(all(obj.get(k)==v for k,v in req.items()),'stale revision or direction')
    return obj

def complete(home,job,req,record):
    # Re-read even on replay. Never silently accept changes during inspection.
    current,_=packet(home,req['id'],req['author'])
    ensure(current==req,'packet changed while awaiting review')
    verify_binding(req,record)
    response=validate(req,record.get('reply'))
    ensure(all(record.get(k)==v for k,v in response.items()),'reply fingerprint changed')
    return response

def review(home,key,author,prepare,mode,approved=False):
    jobs=home/'jobs'
    with exclusive(jobs):
        req,raw=packet(home,key,author)
        job=jobs/key
        claim=job/'request.json'
        candidate=job/'answer.json'
        final=job/'validated.json'
        if job.exists():
            regular(job)
            ensure(claim.is_file(),'unfinished claim, reconcile without retry')
            old=verify_binding(req,load(claim))
            ensure(old['mode']==mode and old.get('packet')==raw.decode(),'source or mode changed')
            if final.exists():
                ready=verify_binding(req,load(final))
                answer=complete(home,job,req,load(candidate))
                ensure(ready['stage']=='validated' and ready['reply_sha256']==answer['reply_sha256'],
                       'inconsistent validation record')
                return {**ready,**answer,'new_invocations':0,'delivery':'cached'}
            ensure(not (job/'stopped.json').exists(),'stopped job, automatic retry prohibited')
            ensure(candidate.exists(),'unresolved dispatch, no retry')
            answer=complete(home,job,req,load(candidate))
            count=0
            delivery='recovered'
        else:
            ensure(approved,'author must explicitly select a sanitised packet')
            version,invoke=prepare(req['reviewer'])
            ensure(packet(home,key,author)==(req,raw),'packet changed on preflight')
            job.mkdir()
            save(claim,{**req,'stage':'dispatch-reserved','mode':mode,'at':now(),'cli_version':version,
                        'packet':raw.decode(),'automatic_retries':0})
            try:
                text=invoke(raw)
                answer=validate(req,text)
                staged={**req,**answer,'stage':'answer-received','at':now()}
                save(candidate,staged)
                answer=complete(home,job,req,load(candidate))
            except (providers.Unavailable,Refused,TimeoutError) as ex:
                reason='timeout-uncertain' if isinstance(ex,TimeoutError) else str(ex)
                save(job/'stopped.json',{**req,'stage':'stopped','at':now(),'reason':reason,
                                        'delivery':'unconfirmed','automatic_retry':False})
                raise Refused(reason) from None
            delivery='fresh'
            count=1
        ready={**req,'stage':'validated','mode':mode,'at':now(),'reply_sha256':answer['reply_sha256']}
        save(final,ready)
        return {**ready,**answer,'new_invocations':count,'delivery':delivery}

def decisions(text,reply):
    # One row per explicitly labelled finding. A single unlabeled pilot reply is one finding.
    matches=re.findall(r'(?im)^\s*(?:[-*]\s+)?(?:\*\*)?(?:finding(?:\s+\d+)?|F\d+)(?:\*\*)?\s*[:.-]',reply)
    count=max(1,len(matches))
    lines=[x for x in safe(text).splitlines() if x.strip()]
    ensure(len(lines)==count,'one disposition per finding required')
    result=[]
    for i,line in enumerate(lines,1):
        parts=[x.strip() for x in line.split('|',2)]
        ensure(len(parts)==3 and parts[0]=='F'+str(i) and parts[1] in {'accept','reject'} and len(parts[2])>=12,
               'expected F1 | accept or reject | specific reason')
        result.append(dict(finding=parts[0],action=parts[1],reason=parts[2],open_issue=parts[1]=='reject'))
    return result

def respond(home,key,author,note=None):
    with exclusive(home/'jobs'):
        req,_=packet(home,key,author)
        job=home/'jobs'/key
        regular(job)
        a=complete(home,job,req,load(job/'answer.json'))
        summary=verify_binding(req,load(job/'validated.json'))
        ensure(summary.get('stage')=='validated' and a['reply_sha256']==summary['reply_sha256'],'unvalidated')
        rows=decisions(sys.stdin.read(5001).strip() if note is None else note,a['reply'])
        save(job/'decision.json',{**req,'stage':'author-decision','at':now(),
                                  'reply_sha256':a['reply_sha256'],'findings':rows,'open_issues':[r['finding'] for r in rows if r['open_issue']]})
        return {'id':key,'stage':'author-decision','new_invocations':0}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=('review','read','decide'))
    ap.add_argument('id')
    ap.add_argument('--author',choices=('codex','claude'),required=True)
    ap.add_argument('--selected-sanitised',action='store_true')
    arg=ap.parse_args()
    if arg.action=='decide':
        result=respond(HOME,arg.id,arg.author)
    else:
        result=review(HOME,arg.id,arg.author,providers.prepare,'live',
                      arg.action=='review' and arg.selected_sanitised)
    print(json.dumps(result,ensure_ascii=True))

if __name__=='__main__':
    try:main()
    except (Refused,providers.Unavailable) as e:
        print(json.dumps({'status':'stopped','reason':str(e)}))
        raise SystemExit(2) from None
    except Exception as e:
        print(json.dumps({'status':'stopped','reason':type(e).__name__,'retry':False}))
        raise SystemExit(3) from None
