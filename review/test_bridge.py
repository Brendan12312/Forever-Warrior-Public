"""Offline tests only. No model command is launched."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import subprocess

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import bridge as b  # noqa: E402
import providers  # noqa: E402

class Checks(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(prefix='fw-review-test-')
        self.addCleanup(t.cleanup)
        # Windows runners may use a short alias for the temporary directory.
        self.home=Path(t.name).resolve(strict=True)
        (self.home/'jobs').mkdir()
        (self.home/'packets').mkdir()
        self.ready=patch.object(providers,'codex_readiness',return_value='preflight-incomplete')
        self.check=self.ready.start()
        self.addCleanup(self.ready.stop)
        self.calls=[]
        self.key='FW-901'
        self.p=self.home/'packets'/(self.key+'.md')
        self.text=(ROOT/'fixtures/packets/FW-001.md').read_text(encoding='utf8').replace('FW-001',self.key)
        self.p.write_bytes(self.text.encode())
        self.reply=self.key+' FWR-7316\nRevise\nDo not reuse a stale answer. Test a changed request. Match the revision.'
        self.job=self.home/'jobs'/self.key
    def send(self,raw):
        self.calls.append(raw)
        return self.reply
    def go(self):
        return b.review(self.home,self.key,'codex',lambda who:('test',self.send),'mock',True)
    def test_both_pinned_packets_and_synthetic_reverse(self):
        for k,who in [('FW-001','codex'),('FW-002','claude')]:
            r,raw=b.packet(ROOT/'fixtures',k,who)
            (self.home/'packets'/(k+'.md')).write_bytes(raw)
            self.reply=k+' '+r['challenge']+'\nProceed\nOne test for a mismatch. Block stale answers before reading them.'
            x=b.review(self.home,k,who,lambda name:('test',self.send),'mock',True)
            self.assertEqual(x['verdict'],'Proceed')
            self.assertEqual(self.calls[-1],raw)
        self.assertEqual(len(self.calls),2)
    def test_noncanonical_job_path_is_refused(self):
        actual=self.home/'jobs'
        alias=self.home/'packets'/'..'/'jobs'
        self.assertEqual(alias.resolve(strict=True),actual)
        b.regular(actual)
        with self.assertRaisesRegex(b.Refused,'redirected path'):
            b.regular(alias)
    def test_duplicate(self):
        self.assertEqual(self.go()['new_invocations'],1)
        self.assertEqual(self.go()['new_invocations'],0)
        self.assertEqual(len(self.calls),1)
    def test_wrong_id(self):
        self.reply=self.reply.replace(self.key,'FW-902')
        with self.assertRaises(b.Refused):self.go()
        self.assertFalse((self.job/'validated.json').exists())
    def test_wrong_challenge(self):
        self.reply=self.reply.replace('7316','7317')
        with self.assertRaises(b.Refused):self.go()
    def test_changed_packet(self):
        self.go()
        self.p.write_bytes((self.text+'\nnew').encode())
        with self.assertRaises(b.Refused):self.go()
        self.assertEqual(len(self.calls),1)
    def test_mutation_during_review(self):
        def change(raw):
            self.p.write_bytes((self.text+'\nchanged').encode())
            return self.reply
        self.send=change
        with self.assertRaises(b.Refused):self.go()
        self.assertFalse((self.job/'validated.json').exists())
    def test_no_automatic_retry_after_timeout(self):
        def timeout(raw):
            self.calls.append(raw)
            raise TimeoutError
        self.send=timeout
        with self.assertRaises(b.Refused):self.go()
        with self.assertRaises(b.Refused):self.go()
        self.assertEqual(len(self.calls),1)
        self.assertEqual(b.load(self.job/'stopped.json')['reason'],'timeout-uncertain')
    def test_interrupted_delivery_can_recover(self):
        self.go()
        (self.job/'validated.json').unlink()
        self.assertEqual(self.go()['delivery'],'recovered')
        self.assertEqual(len(self.calls),1)
    def test_ambiguous_dispatch(self):
        self.job.mkdir()
        with self.assertRaises(b.Refused):self.go()
        self.assertFalse(self.calls)
    def test_concurrent_claim(self):
        with b.exclusive(self.home/'jobs'):
            with self.assertRaises(b.Refused):self.go()
        self.assertFalse(self.calls)
    def test_reject_tampered_answer(self):
        self.go()
        p=self.job/'answer.json'
        obj=b.load(p)
        obj['reply']+=' modified'
        p.write_text(json.dumps(obj),encoding='utf8')
        with self.assertRaises(b.Refused):self.go()
    def test_reject_mock_as_live(self):
        self.go()
        with self.assertRaises(b.Refused):
            b.review(self.home,self.key,'codex',lambda _:self.fail(),'live',True)
    def test_reject_sensitive_examples(self):
        for s in ('api_key=example','person@example.invalid','C:\\example','https://example.invalid'):
            with self.assertRaises(b.Refused):b.safe(s)
    def test_no_self_review(self):
        with self.assertRaises(b.Refused):b.packet(self.home,self.key,'claude')
    def test_no_implicit_dispatch(self):
        with self.assertRaises(b.Refused):b.review(self.home,self.key,'codex',lambda _:self.fail(),'mock')
    def test_cli_parsers(self):
        def result(o):return subprocess.CompletedProcess([],0,o.encode(),b'')
        a=json.dumps(dict(subtype='success',num_turns=1,result=self.reply))
        self.assertEqual(providers.parse('claude',result(a)),self.reply)
        e=[dict(type='item.completed',item={'type':'agent_message','text':self.reply}),dict(type='turn.completed')]
        s='\n'.join(map(json.dumps,e))
        self.assertEqual(providers.parse('codex',result(s)),self.reply)
        with self.assertRaises(providers.Unavailable):providers.parse('codex',result(s.replace('agent_message','command_execution')))

    def test_decision_coverage(self):
        findings='Finding: x\nFinding: y'
        with self.assertRaises(b.Refused):b.decisions('F1 | accept | Clear reason for this.',findings)
        answers=b.decisions('F1 | accept | Clear reason for this.\nF2 | reject | The scope is different.',findings)
        self.assertEqual([False,True],[x['open_issue'] for x in answers])
    def test_active_reverse_and_ack(self):
        import active
        import pilot_author
        import threading
        self.enterContext(patch.object(pilot_author,'print',create=True))
        seen=[]
        def fake_ask(user):
            seen.append(user)
            if len(seen)==1:return 'In a synthetic case I propose a receipt for each finding. How can we test whether this is useful?'
            return 'F1 | accept | The receipt must retain the original reason.'
        done=[]
        thread=threading.Thread(target=lambda:done.append(pilot_author.exchange(self.home,fake_ask,4)))
        thread.start()
        claim=active.pickup(self.home,'codex',3)
        self.assertEqual(claim.get('id'),'FW-003')
        text='FW-003 FWR-93CA\nRevise\nFinding: Retain the reason.\nTest: Check the old record.\nNext: Add history.'
        with self.assertRaises(b.Refused):active.answer(self.home,'FW-003','codex','wrong',text)
        active.answer(self.home,'FW-003','codex',claim['sha256'],text)
        thread.join(5)
        self.assertTrue(done and text in seen[-1])
        self.assertEqual(active.send(self.home,'FW-003','claude',1,True)['new_invocations'],0)
        self.assertNotIn('id',active.pickup(self.home,'codex',0))
    def test_unlabelled_reason_rejected(self):
        with self.assertRaises(b.Refused):b.decisions('okay','Finding: test')
    def test_no_route_on_timeout(self):
        import active
        with self.assertRaises(b.Refused):active.send(self.home,self.key,'codex',0,True)
        self.assertNotIn('id',active.pickup(self.home,'claude',0))
        with self.assertRaises(b.Refused):active.send(self.home,self.key,'codex',0,True)

    def queue_packet(self):
        import flow
        self.p.write_bytes(self.text.replace('Origin Codex. Reviewer Claude.', 'Origin Claude. Reviewer Codex.').encode())
        info=flow.author(self.home,self.key,'claude',True,0)
        self.assertEqual(info['stage'],'queued')
        return info
    def test_offline_mailbox_and_disposition(self):
        import flow
        import active
        info=self.queue_packet()
        req=active.pickup(self.home,'codex',0)
        self.assertEqual(req['sha256'],info['sha256'])
        self.assertEqual(flow.author(self.home,self.key,'claude',True,0),info)
        active.answer(self.home,self.key,'codex',info['sha256'],self.reply)
        cached=flow.author(self.home,self.key,'claude',False,0)
        self.assertEqual(cached['reply'],self.reply)
        self.assertEqual(cached['new_invocations'],0)
        self.assertEqual(flow.status(self.home)['jobs'][0]['stage'],'needs-author-decision')
        b.respond(self.home,self.key,'claude','F1 | reject | The proposed case conflicts with an earlier decision.')
        self.assertEqual(flow.status(self.home)['jobs'][0]['open_issues'],['F1'])
        with self.assertRaises(b.Refused):active.answer(self.home,self.key,'codex',info['sha256'],self.reply)
    def test_mailbox_receipt_interrupted(self):
        import flow
        import active
        info=self.queue_packet()
        active.answer(self.home,self.key,'codex',info['sha256'],self.reply)
        (self.job/'validated.json').unlink()
        (self.job/'answer.json').unlink()
        r=flow.author(self.home,self.key,'claude',False,0)
        self.assertEqual(r['reply'],self.reply)
        self.assertEqual(r['new_invocations'],0)
    def test_stale_pending_offer(self):
        import active
        info=self.queue_packet()
        self.p.write_bytes(self.p.read_bytes()+b'\nmodified')
        with self.assertRaises(b.Refused):active.answer(self.home,self.key,'codex',info['sha256'],self.reply)
    def test_wait_for_other_author(self):
        import active
        import flow
        import threading
        info=self.queue_packet()
        t=threading.Thread(target=lambda:active.answer(self.home,self.key,'codex',info['sha256'],self.reply))
        t.start()
        try:r=flow.author(self.home,self.key,'claude',False,3)
        finally:t.join(5)
        self.assertEqual(r['stage'],'validated')
        self.assertEqual(r['reply'],self.reply)

    def test_fresh_codex_route_and_no_reprobe(self):
        import flow
        self.p.write_bytes(self.text.replace('Origin Codex. Reviewer Claude.', 'Origin Claude. Reviewer Codex.').encode())
        self.check.return_value='ready'
        with patch.object(providers,'prepare',return_value=('fake',self.send)) as p:
            response=flow.author(self.home,self.key,'claude',True,0)
            self.assertEqual(response['mode'],'live')
            self.check.return_value='preflight-incomplete'
            self.assertEqual(flow.author(self.home,self.key,'claude',True,0)['new_invocations'],0)
            p.assert_called_once_with('codex')
            self.check.assert_called_once()
    def test_existing_inbox_job_stays_pending_when_context_changes(self):
        import flow
        old=self.queue_packet()
        self.check.return_value='ready'
        self.assertEqual(flow.author(self.home,self.key,'claude',True,0),old)
        self.check.assert_called_once()
    def test_refuse_ambiguous_redispatch(self):
        import flow
        self.p.write_bytes(self.text.replace('Origin Codex. Reviewer Claude.', 'Origin Claude. Reviewer Codex.').encode())
        self.check.return_value='ready'
        def fail(raw):raise providers.Unavailable('timeout-uncertain')
        with patch.object(providers,'prepare',return_value=('fake',fail)) as p:
            with self.assertRaises(b.Refused):flow.author(self.home,self.key,'claude',True,0)
            self.check.return_value='preflight-incomplete'
            with self.assertRaises(b.Refused):flow.author(self.home,self.key,'claude',True,0)
            p.assert_called_once()
            self.check.assert_called_once()
    def test_alias_warning_is_not_a_fatal_error(self):
        stderr=b'WARNING: PATH aliases: Access is denied. (os error 5)\nError: unrelated startup fault'
        with self.assertRaisesRegex(providers.Unavailable,'cli-no-valid-response'):
            providers.parse('codex',subprocess.CompletedProcess([],1,b'',stderr))
        with self.assertRaisesRegex(providers.Unavailable,'windows-access-denied'):
            providers.parse('codex',subprocess.CompletedProcess([],1,b'',stderr+b'\nError: Access is denied. (os error 5)'))


class AdapterTests(unittest.TestCase):
    """No credentials, external programs or network connections."""
    def process(self, out, errors=b''):
        import io
        from unittest.mock import Mock
        return Mock(stdin=io.BytesIO(), stdout=io.BytesIO(out), stderr=io.BytesIO(errors), returncode=0)

    def preflight(self, messages, probe=True):
        from diagnostics import check_codex as diag
        raw = b'noise\n' + b''.join(json.dumps(x).encode() + b'\n' for x in messages)
        fake = self.process(raw, b'WARNING: PATH aliases: Access is denied.\n')
        with patch.object(diag.subprocess, 'Popen', return_value=fake):
            result = diag.handshake('fixture', None, {}, [], probe)
        self.assertTrue(result['alias_warning'])
        self.assertIsNone(result['fatal'])
        return result

    def test_limit_states(self):
        for limits, expected in [
                ({'primary': {'usedPercent': 0}}, 'available'),
                ({'primary': {'usedPercent': 23}, 'secondary': {'usedPercent': 100}}, 'limit-reported'),
                ({'rateLimitReachedType': 'limit'}, 'limit-reported'),
                ({'primary': {}}, 'no-window-returned'),
                ({'primary': {'usedPercent': 'unknown'}}, 'no-window-returned'),
                ({'primary': {'usedPercent': True}}, 'no-window-returned'),
                ({'secondary': {'usedPercent': -1}}, 'no-window-returned'),
                ({}, 'no-window-returned')]:
            result = self.preflight([{'id': 1, 'result': {}}, {'id': 2, 'result': {'rateLimits': limits}}])
            self.assertEqual(result['allowance'], expected)

    def test_failed_handshake(self):
        self.assertEqual(self.preflight([])['startup'], 'ended-before-initialize')
        self.assertEqual(self.preflight([{'id': 1, 'error': 'test'}])['startup'], 'init-rejected')
        ok = {'id': 1, 'result': {}}
        self.assertEqual(self.preflight([ok], False)['allowance'], 'not-queried')
        denied = {'id': 2, 'error': 'unauthorized'}
        self.assertEqual(self.preflight([ok, denied])['allowance'], 'unconfirmed-sign-in-rejected')

    def test_offline_guard(self):
        from diagnostics import check_codex as diag
        with patch.dict(providers.os.environ, {'FW_OFFLINE_TEST': '1'}):
            self.assertEqual(diag.probe()['conclusion'], 'offline-only')
            self.assertEqual(providers.codex_readiness(), 'preflight-unavailable')
            with self.assertRaises(providers.Unavailable):
                providers.environment()
        self.assertEqual(diag.classify('fatal: os error 5')['fatal'], 'windows-access-denied')

    def test_readiness_bound_to_executable_and_allowance(self):
        from diagnostics import check_codex as diag
        sample = Path(__file__).resolve()
        ready = dict(initialized=True, allowance='available', exit=0)
        info = dict(chatgpt_login=True, normal=ready, binary_sha256=providers.file_hash(sample))
        with (patch.object(providers, 'environment', return_value={}),
              patch.object(providers, 'executable', return_value=sample),
              patch.object(diag, 'probe', return_value=info)):
            self.assertEqual(providers.codex_readiness(), 'ready')
            for change in [dict(exit=1), dict(forced_stop=True), dict(allowance='no-window-returned'),
                           dict(fatal='forbidden'), dict(initialized=False)]:
                info['normal'] = dict(ready, **change)
                self.assertEqual(providers.codex_readiness(), 'preflight-incomplete')
            info.update(normal=ready, binary_sha256='wrong')
            self.assertEqual(providers.codex_readiness(), 'preflight-incomplete')

    def test_routing_cli_flags_and_observed_identity(self):
        target = {"model":"opus","effort":"max"}
        init = {"type":"system","subtype":"init","model":"claude-opus-5-5"}
        message = {"type":"assistant","message":{"model":init["model"],"content":[{"type":"text"}]}}
        result = {"type":"result","modelUsage":{init["model"]:{}}, "result":"fixture",
                  "stop_reason":"end_turn","num_turns":1,"subtype":"success"}
        def done(first, second, third):
            data = "\n".join(json.dumps(i) for i in (first,second,third)).encode()
            return subprocess.CompletedProcess([],0,data,b"")
        for first, second, third in [(dict(init,model="claude-sonnet-5"),message,result),
                      (init,dict(message,message=dict(message["message"],model="other")),result),
                      (init,message,dict(result,modelUsage={})),
                      (init,message,dict(result,effort="low")),
                      (init,message,dict(result,stop_reason="max_tokens")),
                      (init,dict(message,message=dict(message["message"],content=[{"type":"tool_use"}])),result)]:
            with self.assertRaises(providers.Unavailable):
                providers.routed_response(done(first, second, third),target)
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(providers.tempfile,"gettempdir",return_value=str(Path(folder).resolve())),
              patch.object(providers.tempfile,"mkdtemp",return_value=str(Path(folder).resolve())),
              patch.object(providers,"check",return_value=("stub",{},"fixture")),
              patch.object(providers,"command",return_value=done(init,message,result)) as call):
            reply,evidence = providers.prepare_routed(target)(b"fixture")
            args = call.call_args.args[0]
            self.assertEqual(args[args.index("--model")+1],"opus")
            self.assertEqual(args[args.index("--effort")+1],"max")
            self.assertNotIn("--fallback-model",args)
            self.assertEqual(reply,"fixture")
            self.assertIsNone(evidence["effort_observed"])
            self.assertEqual(evidence["model_observed"],init["model"])
            with self.assertRaises(providers.Unavailable):
                providers.prepare_routed(dict(target,effort="low"))

    def test_restricted_commands(self):
        c = providers.arguments('codex', Path('.'))
        self.assertEqual(c[c.index('--sandbox')+1], 'read-only')
        self.assertIn('--ephemeral', c)
        self.assertIn('web_search="disabled"', c)
        a = providers.arguments('claude', Path('.'))
        self.assertEqual(a[a.index('--tools')+1], '')
        self.assertEqual(a[a.index('--max-turns')+1], '1')
        self.assertIn('--no-chrome', a)

    def test_launch_failure_classification(self):
        for failure, reason in [(subprocess.TimeoutExpired('fake', 1), 'timeout-uncertain'),
                                (OSError(5, 'test'), 'launcher-os-error')]:
            with (patch.object(subprocess, 'run', side_effect=failure) as runner,
                  self.assertRaisesRegex(providers.Unavailable, reason)):
                providers.command(['fixture'], None, {})
            runner.assert_called_once()

    def test_subscription_required(self):
        def response(payload):
            return subprocess.CompletedProcess([], 0, payload, b'')
        version = response(b'fixture 1.2.3')
        auth = dict(loggedIn=True, authMethod='claude.ai', apiProvider='firstParty', subscriptionType='pro')
        with (patch.object(providers, 'executable', return_value='fixture'),
              patch.object(providers, 'environment', return_value={})):
            for actor, payload, valid in [
                    ('claude', json.dumps(auth).encode(), True),
                    ('claude', json.dumps(dict(auth, loggedIn=False)).encode(), False),
                    ('claude', b'not json', False),
                    ('codex', b'logged in using ChatGPT', True),
                    ('codex', b'not logged in', False)]:
                with patch.object(providers, 'command', side_effect=[version, response(payload)]):
                    if valid:
                        self.assertEqual(providers.check(actor, None)[2], '1.2.3')
                    else:
                        with self.assertRaises(providers.Unavailable):
                            providers.check(actor, None)

    def test_author_rejects_permission_request(self):
        import pilot_author
        for denials in [[], ['denied']]:
            event = dict(type='result', subtype='success', result='Synthetic response', permission_denials=denials)
            fake = self.process(json.dumps(event).encode() + b'\n')
            with patch.object(subprocess, 'Popen', return_value=fake):
                session = pilot_author.Author(None, {}, ['fixture'])
                try:
                    if denials:
                        with self.assertRaises(b.Refused):
                            session.ask('fixture')
                    else:
                        self.assertEqual(session.ask('fixture'), 'Synthetic response')
                finally:
                    session.close()
            fake.wait.assert_called_once()

    def test_one_completed_response_only(self):
        message = dict(type='item.completed', item=dict(type='agent_message', text='fixture'))
        done = dict(type='turn.completed')
        def parse(events):
            data = b'\n'.join(json.dumps(e).encode() for e in events)
            return providers.parse('codex', subprocess.CompletedProcess([], 0, data, b''))
        self.assertEqual(parse([message, done]), 'fixture')
        for events in [[done], [message], [message, message, done], [dict(item=dict(type='tool')), done]]:
            with self.assertRaises(providers.Unavailable):
                parse(events)
        reply = dict(subtype='success', result='fixture', num_turns=1)
        for turns in [1, 2]:
            completed = subprocess.CompletedProcess([], 0, json.dumps(dict(reply, num_turns=turns)).encode(), b'')
            if turns == 1:
                self.assertEqual(providers.parse('claude', completed), 'fixture')
            else:
                with self.assertRaises(providers.Unavailable):
                    providers.parse('claude', completed)

if __name__=='__main__':unittest.main()
