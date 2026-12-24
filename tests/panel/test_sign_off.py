"""Sign-off on one exact file version, and the check that every consultant approved it."""
import hashlib
import json
from pathlib import Path
import unittest

from consult_fixture import HARNESSES, consultations, until


class SignOffBehavior(unittest.TestCase):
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

    def test_check_rejects_unusable_arguments(self):
        """Given an unreadable file or one consultant listed twice, when checking, then exit 2 with an error."""
        with consultations() as c:
            c.open('a')
            plan = c.file('plan.md', 'PLAN')
            for arguments in ((c.root / 'none.md', c.root / 'a'), (plan, c.root / 'a', c.root / 'a')):
                self.assertFalse(c.run('check-sign-off', *arguments, expect=2)['ok'])


if __name__ == '__main__':
    unittest.main()
