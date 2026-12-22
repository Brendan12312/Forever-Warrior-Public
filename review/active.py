"""Hand a packet to an already running reviewer. Only local files are polled."""
from pathlib import Path
import argparse
import json
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parent))
import bridge as b

def read_open(home,key,who):
    author={'codex':'claude','claude':'codex'}[who]
    req,raw=b.packet(home,key,author)
    job=home/'jobs'/key
    b.regular(job)
    claim=b.verify_binding(req,b.load(job/'request.json'))
    b.ensure(claim['mode'] in ('active','mailbox') and claim['packet']==raw.decode(),'different delivery mode or input')
    b.ensure(not any((job/x).exists() for x in ['stopped.json','validated.json','inbound.json','answer.json']),
             'no open request')
    return claim

def answer(home,key,who,sha256,text):
    b.ensure(b.re.fullmatch('FW-[0-9]{3,8}',key),'invalid ID')
    job=home/'jobs'/key
    with b.exclusive(job,wait=2):
        claim=read_open(home,key,who)
        b.ensure(claim['sha256']==sha256,'stale reviewer selection')
        value=b.validate(claim,text)
        b.save(job/'inbound.json',{**claim,**value,'stage':'reviewer-submitted','at':b.now()})
    if claim['mode']=='mailbox':
        retrieve(home,key,claim['author'])
    return {'id':key,'sha256':sha256,'delivered_to_mailbox':True}

def queue_once(home,key,author,selected):
    """Durable handoff for a reviewer who might be offline. No provider operation."""
    req,raw=b.packet(home,key,author)
    job=home/'jobs'/key
    with b.exclusive(home/'jobs'):
        if job.exists():
            b.regular(job)
            old=b.verify_binding(req,b.load(job/'request.json'))
            b.ensure(old['packet']==raw.decode() and old['mode']=='mailbox','existing job belongs to a different route')
        else:
            b.ensure(selected,'packet must be explicitly selected')
            job.mkdir()
            b.save(job/'request.json',{**req,'stage':'queued','at':b.now(),'mode':'mailbox',
                'packet':raw.decode(),'automatic_retries':0})
    return retrieve(home,key,author)

def retrieve(home,key,author):
    req,raw=b.packet(home,key,author)
    job=home/'jobs'/key
    b.regular(job)
    with b.exclusive(job,wait=2):
        old=b.verify_binding(req,b.load(job/'request.json'))
        b.ensure(old['mode']=='mailbox' and old['packet']==raw.decode(),'wrong mailbox request')
        b.ensure(not (job/'stopped.json').exists(),'blocked job')
        if not (job/'inbound.json').exists():
            b.ensure(not (job/'validated.json').exists(),'missing inbound record')
            return {**req,'stage':'queued','new_invocations':0}
        inbound=b.load(job/'inbound.json')
        b.ensure(inbound['packet']==old['packet'] and inbound['mode']=='mailbox','stale inbound')
        value=b.complete(home,job,req,inbound)
        if not (job/'answer.json').exists():
            b.save(job/'answer.json',{**req,**value,'at':b.now(),'stage':'answer-received'})
        b.ensure(b.complete(home,job,req,b.load(job/'answer.json'))==value,'answer mismatch')
        if not (job/'validated.json').exists():
            b.save(job/'validated.json',{**req,'at':b.now(),'stage':'validated','mode':'mailbox',
                                         'reply_sha256':value['reply_sha256']})
        record=b.verify_binding(req,b.load(job/'validated.json'))
        b.ensure(record['reply_sha256']==value['reply_sha256'] and record['stage']=='validated','receipt mismatch')
        return {**record,**value,'new_invocations':0}

def send(home,key,author,seconds,approved):
    def prepare(reviewer):
        def wait(raw):
            job=home/'jobs'/key
            claim=b.load(job/'request.json')
            until=time.monotonic()+seconds
            while True:
                if (job/'inbound.json').is_file():
                    got=b.load(job/'inbound.json')
                    for field in ('id','sha256','challenge','author','reviewer','attempt','packet','mode'):
                        b.ensure(got.get(field)==claim[field],'wrong inbound revision')
                    b.ensure(got['reply_sha256']==b.digest(got['reply'].encode()),'corrupt inbound reply')
                    return got['reply']
                if time.monotonic()>=until: raise TimeoutError
                time.sleep(.35)
        return 'active-reviewer',wait
    return b.review(home,key,author,prepare,'active',approved)

def pickup(home,who,seconds):
    # This loop is bounded. No model or provider call while waiting.
    end=time.monotonic()+seconds
    while True:
        for name in sorted((home/'jobs').glob('FW-*/request.json')):
            key=name.parent.name
            if not b.re.fullmatch('FW-[0-9]{3,8}',key):continue
            b.regular(name.parent)
            row=b.load(name)
            if row.get('mode') not in ('active','mailbox') or row.get('reviewer')!=who:continue
            try:return read_open(home,key,who)
            except b.Refused:continue
        if time.monotonic()>=end:return {'status':'no pending active requests'}
        time.sleep(.35)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('operation',choices=('offer','pickup','answer'))
    ap.add_argument('id',nargs='?')
    ap.add_argument('--as',dest='who',choices=('codex','claude'),required=True)
    ap.add_argument('--sha256')
    ap.add_argument('--wait',type=int,default=0)
    ap.add_argument('--selected-sanitised',action='store_true')
    a=ap.parse_args()
    b.ensure(0<=a.wait<=600,'wait must be from 0 to 600 seconds')
    if a.operation=='pickup':
        value=pickup(b.HOME,a.who,a.wait)
    else:
        b.ensure(a.id is not None,'ID required')
        if a.operation=='offer':
            value=send(b.HOME,a.id,a.who,a.wait or 180,a.selected_sanitised)
        else:
            value=answer(b.HOME,a.id,a.who,a.sha256,sys.stdin.read(5001))
    print(json.dumps(value))

if __name__=='__main__':
    try:main()
    except b.Refused as exc:
        print(json.dumps({'status':'stopped','reason':str(exc)}))
        raise SystemExit(2) from None
