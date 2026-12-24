"""Sign-off on one exact file version, and the check that every consultant approved it."""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'panel' / 'scripts'))
import consult
from consult_fixture import HARNESSES, consultations, until


def by_name(outcome):
    return {entry['consultant']: entry for entry in outcome['consultants']}


class SignOffBehavior(unittest.TestCase):
    OPEN = ('--harness', 'claude', '--model', 'fixture', '--brief')

    def test_every_harness_signs_the_exact_bytes(self):
        """Given one consultant per bundled harness, when each is asked to sign a file, then all get its text, name and hash, each decision is logged with that hash and the check passes, also after closing."""
        with consultations() as c:
            for harness in HARNESSES:
                c.open(harness, harness)
                c.steer(harness, text='WHY I APPROVE')
            plan = c.file('plan.md', 'THE PLAN TEXT')
            sha256 = hashlib.sha256(b'THE PLAN TEXT').hexdigest()
            directories = [c.root / harness for harness in HARNESSES]
            result = c.run('round', *directories, '--question', c.file('q.md', 'Sign off?'), '--sign-off', plan)
            self.assertNotIn('WHY I APPROVE', c.stdout)
            for entry in result['consultants']:
                name = entry['consultant']
                self.assertEqual(entry['sign_off']['sha256'], sha256)
                self.assertEqual(Path(entry['sign_off']['copy']).read_bytes(), b'THE PLAN TEXT')
                self.assertTrue(Path(entry['sign_off']['copy']).is_relative_to(c.root / name / 'turns' / 't2'))
                for expected in ('THE PLAN TEXT', 'plan.md', sha256):
                    self.assertIn(expected, c.prompt(name, 2))
                logged = c.log(name)[-1]
                self.assertEqual((logged['sign_off']['sha256'], logged['sign_off']['decision'], logged['text']),
                                 (sha256, 'approve', 'WHY I APPROVE'))
                self.assertIn('approve', Path(entry['reply']).read_text().splitlines()[-1])
            c.run('close', directories[0])
            check = c.run('check-sign-off', plan, *directories)
            self.assertEqual((check['ok'], check['unanimous'], check['sha256']), (True, True, sha256))
            self.assertEqual([(e['consultant'], e['decision'], e['sha256'], e['reason']) for e in check['consultants']],
                             [(harness, 'approve', sha256, None) for harness in HARNESSES])

    def test_contradictory_or_malformed_decision_fails_the_turn(self):
        """Given an approval with blocking objections, an objection without any or an unknown decision, when signing, then the turn fails and is logged as an attempt without a decision."""
        with consultations() as c:
            c.open('a')
            plan = c.file('plan.md', 'PLAN')
            for controls in ({'decision': 'approve', 'objections': ['NOT YET']}, {'decision': 'object'},
                             {'decision': 'object', 'objections': [' ']}, {'decision': 'unsure'}):
                with self.subTest(**controls):
                    failed = c.ask('a', 'Sign off?', '--sign-off', plan, expect=2, **controls)
                    self.assertEqual((failed['ok'], failed['status'], failed['error_kind']), (False, 'failed', 'invalid_output'))
                    self.assertNotIn('NOT YET', c.stdout)
                    logged = c.log('a')[-1]
                    self.assertIsNone(logged['sign_off']['decision'])
                    self.assertEqual(logged['sign_off']['sha256'], failed['sign_off']['sha256'])
                    entry = c.run('check-sign-off', plan, c.root / 'a', expect=1)['consultants'][0]
                    self.assertIsNone(entry['decision'])
                    self.assertIn('attempt', entry['reason'])

    def test_later_attempts_cancel_an_approval(self):
        """Given consultants that all approved one file, when each signs it again and objects, is blocked, fails or times out, then none counts any more, while an ordinary later question leaves an approval standing."""
        with consultations() as c:
            later = {'objects': {'decision': 'object', 'objections': ['MISSING ROLLBACK']}, 'blocked': {'denied': True, 'objections': ['HALF SEEN']},
                     'fails': {'fail': True}, 'hangs': {'wait_for': [str(c.root / 'never')]}}
            names = [*later, 'stands']
            for name in names:
                c.open(name)
            plan, question = c.file('plan.md', 'PLAN'), c.file('q.md', 'Sign off?')
            c.run('round', *(c.root / n for n in names), '--question', question, '--sign-off', plan)
            self.assertTrue(c.run('check-sign-off', plan, *(c.root / n for n in names))['unanimous'])
            for name, controls in later.items():
                c.steer(name, **controls)
            again = c.run('round', *(c.root / n for n in later), '--question', question, '--sign-off', plan,
                          '--timeout', '3', expect=2)
            self.assertEqual({e['consultant']: e['status'] for e in again['consultants']},
                             {'objects': 'completed', 'blocked': 'blocked', 'fails': 'failed', 'hangs': 'timed_out'})
            self.assertNotIn('MISSING ROLLBACK', c.stdout)
            self.assertIn('MISSING ROLLBACK', (c.root / 'objects' / 'turns' / 't3' / 'reply.md').read_text())
            blocked = (c.root / 'blocked' / 'turns' / 't3' / 'reply.md').read_text()
            self.assertIn('UNAPPROVED', blocked.splitlines()[0])
            self.assertIn('HALF SEEN', blocked)
            c.ask('stands', 'An ordinary question.')
            check = c.run('check-sign-off', plan, *(c.root / n for n in names), expect=1)
            self.assertFalse(check['unanimous'])
            entries = {e['consultant']: e for e in check['consultants']}
            self.assertEqual({n: e['decision'] for n, e in entries.items()},
                             {'objects': 'object', 'blocked': None, 'fails': None, 'hangs': None, 'stands': 'approve'})
            self.assertEqual([n for n, e in entries.items() if not e['reason']], ['stands'])

    def test_a_crashed_attempt_cancels_an_approval(self):
        """Given an approval, when the host dies during a newer sign-off turn, then the approval no longer counts."""
        with consultations() as c:
            c.open('a')
            plan = c.file('plan.md', 'PLAN')
            c.ask('a', 'Sign off?', '--sign-off', plan)
            c.steer('a', wait_for=[str(c.root / 'release')])
            process = c.start('ask', c.root / 'a', '--question', c.root / 'question.md', '--sign-off', plan)
            until((c.root / 'a' / 'started').exists)
            process.kill()
            (c.root / 'release').touch()
            process.communicate(timeout=10)
            entry = c.run('check-sign-off', plan, c.root / 'a', expect=1)['consultants'][0]
            self.assertIn('unfinished', entry['reason'])

    def test_check_needs_every_consultant_on_the_file_as_it_is_now(self):
        """Given an approval, when the file changes or a listed consultant is missing, unopened, never asked or unreadable, then the check exits 1 naming each reason, changes nothing and passes again for the original bytes alone."""
        with consultations() as c:
            c.open('a')
            c.open('unasked')
            c.open('broken')
            (c.root / 'broken' / 'log.jsonl').write_text('{')
            (c.root / 'unopened').mkdir()
            plan = c.file('plan.md', 'PLAN')
            c.ask('a', 'Sign off?', '--sign-off', plan)
            before = (c.root / 'a' / 'consult.json').read_bytes()
            names = ('a', 'missing', 'unopened', 'unasked', 'broken')
            check = c.run('check-sign-off', plan, *(c.root / n for n in names), expect=1)
            reasons = {e['consultant']: e['reason'] for e in check['consultants']}
            self.assertIsNone(reasons.pop('a'))
            self.assertTrue(all(reasons.values()), reasons)
            self.assertFalse((c.root / 'missing').exists())
            c.file('plan.md', 'PLAN, EDITED')
            stale = c.run('check-sign-off', plan, c.root / 'a', expect=1)
            entry = stale['consultants'][0]
            self.assertEqual((entry['decision'], entry['sha256']), ('approve', hashlib.sha256(b'PLAN').hexdigest()))
            self.assertNotEqual(stale['sha256'], entry['sha256'])
            self.assertIn('different version', entry['reason'])
            c.file('plan.md', 'PLAN')
            self.assertTrue(c.run('check-sign-off', plan, c.root / 'a')['unanimous'])
            self.assertEqual((c.root / 'a' / 'consult.json').read_bytes(), before)

    def test_check_fails_when_a_consultant_asked_before_is_left_out(self):
        """Given a sign-off round where one of three consultants objects, when only the two approvers are checked, then the check fails and names the one left out, also after an approver is asked again alone and after a later round without that consultant; and when the dissenter approves too, then the check of all three passes."""
        with consultations() as c:
            names = ('a', 'b', 'dissenter')
            for name in names:
                c.open(name)
            c.steer('dissenter', decision='object', objections=['NO ROLLBACK'])
            plan, question = c.file('plan.md', 'PLAN'), c.file('q.md', 'Sign off?')
            approvers = [c.root / 'a', c.root / 'b']
            c.run('round', *(c.root / n for n in names), '--question', question, '--sign-off', plan)
            again = ('--question', question, '--sign-off', plan)
            for later in (['ask', approvers[0], *again], ['round', *approvers, *again], None):
                check = c.run('check-sign-off', plan, *approvers, expect=1)
                self.assertFalse(check['unanimous'])
                left_out = check['consultants'][-1]
                self.assertEqual((left_out['consultant'], left_out['decision']), ('dissenter', 'object'))
                self.assertIn('left out', left_out['reason'])
                if later:
                    c.run(*later)
            c.ask('dissenter', 'Sign off again?', '--sign-off', plan)
            self.assertTrue(c.run('check-sign-off', plan, *approvers, c.root / 'dissenter')['unanimous'])

    def test_check_counts_every_sign_off_under_one_consultation_directory(self):
        """Given consultants signed separately, when only approvers are checked, then a dissenter from another ask, from before a replacement consultant or from a round an approver was too busy for fails the check by name, while a sibling never asked and a consultation under another directory change nothing."""
        with consultations() as c:
            for name in ('one/a', 'one/b', 'one/unasked', 'two/a', 'two/b', 'two/new', 'three/a', 'three/b', 'four/x'):
                c.open(name)
            plan, question = c.file('plan.md', 'PLAN'), c.file('q.md', 'Sign off?')
            signing = ('--question', question, '--sign-off', plan)
            objecting = {'decision': 'object', 'objections': ['NO ROLLBACK']}
            for name in ('one/b', 'two/b', 'three/b'):
                c.steer(name, **objecting)
            c.run('ask', c.root / 'four/x', *signing)

            c.run('ask', c.root / 'one/a', *signing)
            self.assertTrue(c.run('check-sign-off', plan, c.root / 'one/a')['unanimous'])
            c.run('ask', c.root / 'one/b', *signing)

            c.run('round', c.root / 'two/a', c.root / 'two/b', *signing)
            c.run('ask', c.root / 'two/new', *signing)

            c.steer('three/a', wait_for=[str(c.root / 'release')])
            busy = c.start('ask', c.root / 'three/a', '--question', question)
            until((c.root / 'three/a' / 'started').exists)
            missed = c.run('round', c.root / 'three/a', c.root / 'three/b', *signing, expect=2)
            self.assertEqual(missed['consultants'][0]['status'], 'not_run')
            (c.root / 'release').touch()
            c.finish(busy)
            c.run('ask', c.root / 'three/a', *signing)

            for listed, left_out in (('one/a', {'b'}), ('two/new', {'a', 'b'}), ('three/a', {'b'})):
                with self.subTest(listed=listed):
                    check = c.run('check-sign-off', plan, c.root / listed, expect=1)
                    self.assertFalse(check['unanimous'])
                    self.assertIsNone(check['consultants'][0]['reason'])
                    self.assertEqual({e['consultant'] for e in check['consultants'][1:]}, left_out)
                    self.assertTrue(all('left out' in e['reason'] for e in check['consultants'][1:]))
            self.assertTrue(c.run('check-sign-off', plan, c.root / 'four/x')['unanimous'])

    def test_check_counts_an_unfinished_or_unreadable_sibling_that_was_asked(self):
        """Given an approver and a sibling whose sign-off turn is running, then died, then lost its readable log, when only the approver is checked, then each check fails naming the sibling."""
        with consultations() as c:
            c.open('a')
            c.open('b')
            plan = c.file('plan.md', 'PLAN')
            c.ask('a', 'Sign off?', '--sign-off', plan)
            c.steer('b', wait_for=[str(c.root / 'release')])
            process = c.start('ask', c.root / 'b', '--question', c.root / 'question.md', '--sign-off', plan)
            until((c.root / 'b' / 'started').exists)

            def left_out():
                entry = c.run('check-sign-off', plan, c.root / 'a', expect=1)['consultants'][1]
                self.assertIn('left out', entry['reason'])
                return entry['consultant']

            self.assertEqual(left_out(), 'b')
            process.kill()
            (c.root / 'release').touch()
            process.communicate(timeout=10)
            self.assertEqual(left_out(), 'b')
            for name in ('consult.json', 'log.jsonl'):
                (c.root / 'b' / name).write_text('{')
            self.assertEqual(left_out(), 'b')

    def test_a_decision_on_another_version_never_counts(self):
        """Given a consultant that answers with another version's identifier or none, when signing on any harness, then the reply is invalid, no decision is recorded and the check fails, while the prompt states the version asked for."""
        with consultations() as c:
            plan, question = c.file('plan.md', 'PLAN'), c.file('q.md', 'Sign off?')
            version = hashlib.sha256(b'PLAN').hexdigest()[:12]
            directories = [c.root / harness for harness in HARNESSES]
            for harness in HARNESSES:
                c.open(harness, harness)
            for wrong in ('0' * 12, version[:11], None):
                for harness in HARNESSES:
                    c.steer(harness, version=wrong)
                with self.subTest(version=wrong):
                    result = c.run('round', *directories, '--question', question, '--sign-off', plan, expect=2)
                    self.assertEqual([(e['status'], e['error_kind']) for e in result['consultants']],
                                     [('failed', 'invalid_output')] * len(HARNESSES))
                    check = c.run('check-sign-off', plan, *directories, expect=1)
                    self.assertEqual([e['decision'] for e in check['consultants']], [None] * len(HARNESSES))
            for harness in HARNESSES:
                self.assertIn(f'"{version}"', c.prompt(harness, 2).partition('\n\nReturn only one JSON object')[0])

    def test_a_resumed_turn_returning_the_earlier_approval_is_invalid(self):
        """Given an approval of one version, when a resumed turn on the next version objects in its text but its structured field still holds the earlier approval, then nothing is approved."""
        for harness in ('antigravity', 'claude'):
            with consultations() as c, self.subTest(harness=harness):
                c.open('a', harness)
                plan = c.file('plan.md', 'VERSION ONE')
                c.ask('a', 'Sign off?', '--sign-off', plan)
                earlier = json.loads((c.root / 'a' / 'turns' / 't2' / 'terminal.json').read_text())['structured_output']
                self.assertEqual(earlier['decision'], 'approve')
                c.file('plan.md', 'VERSION TWO')
                current = {'text': 'No.', 'decision': 'object', 'blocking_objections': ['NO ROLLBACK'],
                           'version': hashlib.sha256(b'VERSION TWO').hexdigest()[:12]}
                failed = c.ask('a', 'Sign off?', '--sign-off', plan, expect=2, raw=json.dumps(current), native=earlier)
                self.assertEqual(failed['error_kind'], 'invalid_output')
                self.assertIsNone(c.log('a')[-1]['sign_off']['decision'])
                self.assertIsNone(c.run('check-sign-off', plan, c.root / 'a', expect=1)['consultants'][0]['decision'])

    def test_an_adapter_that_enforces_no_schema_is_held_to_the_version(self):
        """Given an external adapter that ignores the schema, when its reply names another version, then the turn fails; with the right one it counts."""
        with consultations() as c:
            plugin = c.file('plugin.py', 'import asyncio, json\nfrom pathlib import Path\n'
                            'from adapters.base import Handle, Terminal\n'
                            'class Loose:\n'
                            '    def start(self, prompt, settings):\n'
                            '        async def reply():\n'
                            '            block = json.loads((Path(settings["cwd"]).parent / "fixture.json").read_text())\n'
                            '            return Terminal("s", block=block, exit_status=0, outcome="completed")\n'
                            '        return Handle(completion=asyncio.create_task(reply()))\n'
                            '    def resume(self, session, prompt, settings):\n        return self.start(prompt, settings)\n'
                            '    async def cancel(self, handle):\n        return True\n'
                            'def create_adapter():\n    return Loose()\n')
            base = ('--adapter', f'loose={plugin}')
            c.steer('a', text='hello')
            c.run(*base, 'open', c.root / 'a', '--harness', 'loose', '--model', 'm', '--brief', c.file('brief.md', 'B'))
            plan = c.file('plan.md', 'PLAN')
            for version, code in (('0' * 12, 2), (hashlib.sha256(b'PLAN').hexdigest()[:12], 0)):
                c.steer('a', text='Yes.', decision='approve', blocking_objections=[], version=version)
                c.run(*base, 'ask', c.root / 'a', '--question', c.root / 'brief.md', '--sign-off', plan, expect=code)
                self.assertEqual(c.run('check-sign-off', plan, c.root / 'a', expect=1 if code else 0)['unanimous'], not code)

    def test_check_does_not_count_a_consultant_with_an_active_writer(self):
        """Given two approvals, when one consultant is answering another question, then the check says so and creates no file; once it is done, the check passes."""
        with consultations() as c:
            for name in ('a', 'b'):
                c.open(name)
            plan, question = c.file('plan.md', 'PLAN'), c.file('q.md', 'Q')
            both = (c.root / 'a', c.root / 'b')
            c.run('round', *both, '--question', question, '--sign-off', plan)
            c.steer('b', wait_for=[str(c.root / 'release')])
            process = c.start('ask', c.root / 'b', '--question', question)
            until((c.root / 'b' / 'started').exists)
            reasons = {name: e['reason'] for name, e in by_name(c.run('check-sign-off', plan, *both, expect=1)).items()}
            self.assertIsNone(reasons['a'])
            self.assertIn('active writer', reasons['b'])
            (c.root / 'release').touch()
            c.finish(process)
            files = sorted(c.root.rglob('*'))
            self.assertTrue(c.run('check-sign-off', plan, *both)['unanimous'])
            (c.root / 'a' / '.lock').unlink()
            self.assertIn('.lock', by_name(c.run('check-sign-off', plan, *both, expect=1))['a']['reason'])
            self.assertEqual(sorted(c.root.rglob('*')), [path for path in files if path != c.root / 'a' / '.lock'])

    def check_during(self, c, meanwhile, *arguments):
        """The check's exit code and result when `meanwhile` runs just after it has read consultant a's log."""
        read_log, pending = consult.read_log, [meanwhile]

        def interrupted(root):
            entries = read_log(root)
            if root.name == 'a' and pending:
                pending.pop()()
            return entries

        out = io.StringIO()
        with patch.object(consult, 'read_log', interrupted), redirect_stdout(out):
            code = consult.main(['check-sign-off', *map(str, arguments)])
        self.assertFalse(pending)
        return code, json.loads(out.getvalue())

    def test_decisions_changing_during_the_check_never_combine(self):
        """Given a approving and b objecting, when a turns to objecting and b to approving while the check runs, then it never reports the agreement that no moment held."""
        with consultations() as c:
            for name in ('a', 'b'):
                c.open(name)
            plan, question = c.file('plan.md', 'PLAN'), c.file('q.md', 'Sign off?')
            c.steer('b', decision='object', objections=['NO'])
            c.run('round', c.root / 'a', c.root / 'b', '--question', question, '--sign-off', plan)

            def swap():
                c.steer('a', decision='object', objections=['NO'])
                c.steer('b')
                for name in ('a', 'b'):
                    c.start('ask', c.root / name, '--question', question, '--sign-off', plan).communicate(timeout=30)

            code, check = self.check_during(c, swap, plan, c.root / 'a', c.root / 'b')
            self.assertEqual((code, check['unanimous']), (1, False))

    def test_file_changing_during_the_check_fails_it(self):
        """Given an approval, when the file is edited or removed while the check runs, then the check fails and says so."""
        with consultations() as c:
            c.open('a')
            plan = c.file('plan.md', 'PLAN')
            c.ask('a', 'Sign off?', '--sign-off', plan)
            for change in (lambda: c.file('plan.md', 'EDITED'), Path(plan).unlink):
                c.file('plan.md', 'PLAN')
                code, check = self.check_during(c, change, plan, c.root / 'a')
                self.assertEqual((code, check['ok'], check['unanimous']), (1, False, False))
                self.assertIn('changed', check['reason'])

    def test_only_a_completed_clean_approval_on_record_counts(self):
        """Given a saved approval, when its record says anything but a completed approve without objections, then the check fails with a reason that repeats none of it; a record from before versions existed still counts."""
        with consultations() as c:
            c.open('a')
            plan = c.file('plan.md', 'PLAN')
            c.ask('a', 'Sign off?', '--sign-off', plan)
            log = c.root / 'a' / 'log.jsonl'
            first, saved = log.read_text().splitlines()

            def check(expect, entry):
                log.write_text(f'{first}\n{json.dumps(entry)}\n')
                return c.run('check-sign-off', plan, c.root / 'a', expect=expect)['consultants'][0]

            entry = json.loads(saved)
            sign_off = entry['sign_off']
            older = dict(entry, sign_off={k: sign_off[k] for k in ('file', 'sha256', 'copy', 'decision', 'blocking_objections')})
            self.assertIsNone(check(0, older)['reason'])
            broken = [dict(entry, **changes) for changes in (
                {'ok': False}, {'ok': 'MARKER'}, {'status': 'failed'}, {'status': None}, {'unapproved': True},
                {'sign_off': None}, {'sign_off': 'MARKER'}, {'sign_off': {}})]
            broken += [dict(entry, sign_off=dict(sign_off, **changes)) for changes in (
                {'decision': 'unsure, MARKER'}, {'decision': ['approve']}, {'decision': 'Approve'},
                {'blocking_objections': ['MARKER']}, {'blocking_objections': None}, {'blocking_objections': 'MARKER'},
                {'sha256': None}, {'roster': [1]})]
            broken += ['sign_off MARKER', ['sign_off'], {k: v for k, v in entry.items() if k != 'status'}]
            for record in broken:
                with self.subTest(record=record):
                    result = check(1, record)
                    self.assertTrue(result['reason'])
                    self.assertNotIn('MARKER', c.stdout)

    def test_a_blocked_sign_off_keeps_everything_the_consultant_said(self):
        """Given a sign-off blocked by a denied tool call, when its reply is only an incomplete structured one, or narration beside structured objections, then the unapproved file holds all of it and no decision counts."""
        version = hashlib.sha256(b'PLAN').hexdigest()[:12]
        full = {'text': 'WHY', 'decision': 'object', 'blocking_objections': ['NO ROLLBACK'], 'version': version}
        for harness in ('claude', 'antigravity'):
            for raw, native, kept in (('', {'text': 'PARTIAL VIEW'}, ('PARTIAL VIEW',)),
                                      ('I read two files.', full, ('I read two files.', 'WHY', 'NO ROLLBACK')),
                                      (json.dumps(full), full, ('NO ROLLBACK',))):
                with consultations() as c, self.subTest(harness=harness, raw=raw):
                    c.open('a', harness)
                    plan = c.file('plan.md', 'PLAN')
                    blocked = c.ask('a', 'Sign off?', '--sign-off', plan, expect=2, denied=True, raw=raw, native=native)
                    self.assertEqual((blocked['status'], blocked['unapproved']), ('blocked', True))
                    saved = Path(blocked['reply']).read_text()
                    self.assertIn('UNAPPROVED', saved.splitlines()[0])
                    for text in kept:
                        self.assertEqual(saved.count(text), 1, saved)
                    self.assertIsNone(c.log('a')[-1]['sign_off']['decision'])
                    c.run('check-sign-off', plan, c.root / 'a', expect=1)

    def test_a_replacement_stands_in_for_a_consultant_that_gave_no_decision(self):
        """Given a consultant whose sign-off failed and a chain of two replacements, when the last one approves with the rest, then the check passes and names who was replaced by whom; and it fails while a replacement has not approved or the broken one signs again and objects."""
        with consultations() as c:
            c.open('a')
            c.open('broken')
            c.steer('broken', fail=True)
            plan, question = c.file('plan.md', 'PLAN'), c.file('q.md', 'Sign off?')
            signing = ('--question', question, '--sign-off', plan)
            c.run('round', c.root / 'a', c.root / 'broken', *signing, expect=2)
            c.steer('second')
            c.run('open', c.root / 'second', *self.OPEN, c.file('b.md', 'B'), '--replaces', c.root / 'broken')
            check = c.run('check-sign-off', plan, c.root / 'a', c.root / 'second', expect=1)
            self.assertIn('no sign-off attempt', {e['consultant']: e['reason'] for e in check['consultants']}['second'])
            c.steer('second', fail=True)
            c.run('ask', c.root / 'second', *signing, expect=2)
            c.steer('third')
            c.run('open', c.root / 'third', *self.OPEN, c.root / 'b.md', '--replaces', c.root / 'second')
            c.run('ask', c.root / 'third', *signing)
            check = c.run('check-sign-off', plan, c.root / 'a', c.root / 'third')
            self.assertTrue(check['unanimous'])
            self.assertEqual({e['consultant']: e['replaced_by'] for e in check['consultants'] if 'replaced_by' in e},
                             {'broken': 'second', 'second': 'third'})
            self.assertFalse(c.run('check-sign-off', plan, c.root / 'a', expect=1)['unanimous'])
            c.ask('broken', 'Sign off?', '--sign-off', plan, decision='object', objections=['NO ROLLBACK'])
            check = c.run('check-sign-off', plan, c.root / 'a', c.root / 'third', expect=1)
            self.assertIn('objection', {e['consultant']: e['reason'] for e in check['consultants']}['broken'])

    def test_a_replacement_never_removes_an_objection(self):
        """Given consultants that objected, then stayed silent, failed a newer attempt or approved, when each is replaced, then opening the replacement is refused before anything is sent while the objection is the last decision given, and allowed after the approval."""
        with consultations() as c:
            plan = c.file('plan.md', 'PLAN')
            for name in ('silent', 'failed', 'approved'):
                c.open(name)
                c.ask(name, 'Sign off?', '--sign-off', plan, decision='object', objections=['NO ROLLBACK'])
            c.ask('failed', 'Again?', '--sign-off', plan, expect=2, fail=True)
            c.ask('approved', 'Again?', '--sign-off', plan)
            brief = c.file('b.md', 'B')
            for name in ('silent', 'failed'):
                refused = c.run('open', c.root / f'new-{name}', *self.OPEN, brief, '--replaces', c.root / name, expect=2)
                self.assertEqual(refused['status'], 'not_run')
                self.assertIn('objection', refused['error'])
                self.assertNotIn('NO ROLLBACK', c.stdout)
                self.assertFalse((c.root / f'new-{name}' / 'consult.json').exists())
            c.steer('new-approved')
            c.run('open', c.root / 'new-approved', *self.OPEN, brief, '--replaces', c.root / 'approved')

    def test_an_answer_without_a_valid_decision_blocks_replacement(self):
        """Given sign-off attempts that were blocked with text, contradictory, or timed out before any answer, each followed by a silent failure, when replaced, then only the one that never answered can be."""
        with consultations() as c:
            plan, brief = c.file('plan.md', 'PLAN'), c.file('b.md', 'B')
            cases = {'blocked': {'denied': True, 'text': 'I WOULD OBJECT'}, 'unclear': {'decision': 'object'},
                     'hung': {'wait_for': [str(c.root / 'never')]}}
            for name, controls in cases.items():
                with self.subTest(name=name):
                    c.open(name)
                    c.ask(name, 'Sign off?', '--sign-off', plan, '--timeout', '3', expect=2, **controls)
                    c.ask(name, 'Again?', '--sign-off', plan, expect=2, fail=True)
                    c.steer(f'new-{name}')
                    opened = c.run('open', c.root / f'new-{name}', *self.OPEN, brief, '--replaces', c.root / name,
                                   expect=0 if name == 'hung' else 2)
                    self.assertEqual(opened['status'], 'completed' if name == 'hung' else 'not_run')
                    self.assertNotIn('I WOULD OBJECT', c.stdout)

    def test_a_replacement_needs_a_readable_consultation_beside_it(self):
        """Given no consultation, one in another directory or one with an unreadable log, when named as replaced, then opening is refused; and when the log breaks afterwards, then the check no longer lets the replacement stand in."""
        with consultations() as c:
            brief, plan = c.file('b.md', 'B'), c.file('plan.md', 'PLAN')
            (c.root / 'elsewhere').mkdir()
            c.open('elsewhere/far')
            c.open('old')
            log = c.root / 'old' / 'log.jsonl'
            for replaced in ('missing', 'elsewhere/far', 'new'):
                refused = c.run('open', c.root / 'new', *self.OPEN, brief, '--replaces', c.root / replaced, expect=2)
                self.assertEqual(refused['status'], 'not_run')
            c.ask('old', 'Sign off?', '--sign-off', plan, expect=2, fail=True)
            c.steer('new')
            c.run('open', c.root / 'new', *self.OPEN, brief, '--replaces', c.root / 'old')
            c.run('ask', c.root / 'new', '--question', brief, '--sign-off', plan)
            self.assertTrue(c.run('check-sign-off', plan, c.root / 'new')['unanimous'])
            log.write_text('{')
            self.assertFalse(c.run('check-sign-off', plan, c.root / 'new', expect=1)['unanimous'])

    def test_check_rejects_unusable_arguments(self):
        """Given an unreadable file or one consultant listed twice, when checking, then exit 2 with an error."""
        with consultations() as c:
            c.open('a')
            plan = c.file('plan.md', 'PLAN')
            for arguments in ((c.root / 'none.md', c.root / 'a'), (plan, c.root / 'a', c.root / 'a')):
                self.assertFalse(c.run('check-sign-off', *arguments, expect=2)['ok'])


if __name__ == '__main__':
    unittest.main()
