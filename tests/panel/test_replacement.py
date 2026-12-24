"""A stand-in that signs off for a consultant that broke, and the objections no replacement may lose."""
import json
import unittest

from consult_fixture import by_name, check_during, consultations


class ReplacementBehavior(unittest.TestCase):
    OPEN = ('--harness', 'claude', '--model', 'fixture', '--brief')

    def test_a_replacement_stands_in_for_a_consultant_that_gave_no_decision(self):
        """Given a consultant whose sign-off failed and a chain of replacements, one of which failed at its opening, when the last one approves with the rest, then the check passes and names who was replaced by whom; and it fails while a replacement has not approved or the broken one signs again and objects."""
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
            c.steer('mid', fail=True)
            c.run('open', c.root / 'mid', *self.OPEN, c.root / 'b.md', '--replaces', c.root / 'second', expect=2)
            c.steer('third')
            c.run('open', c.root / 'third', *self.OPEN, c.root / 'b.md', '--replaces', c.root / 'mid')
            c.run('ask', c.root / 'third', *signing)
            check = c.run('check-sign-off', plan, c.root / 'a', c.root / 'third')
            self.assertTrue(check['unanimous'])
            self.assertEqual({e['consultant']: e['replaced_by'] for e in check['consultants'] if 'replaced_by' in e},
                             {'broken': 'second', 'second': 'mid', 'mid': 'third'})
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

    def replace(self, c, name, allowed):
        c.steer(f'new-{name}')
        opened = c.run('open', c.root / f'new-{name}', *self.OPEN, c.file('b.md', 'B'), '--replaces', c.root / name,
                       expect=0 if allowed else 2)
        self.assertEqual(opened['status'], 'completed' if allowed else 'not_run')
        self.assertNotIn('NO ROLLBACK', c.stdout)

    def test_anything_a_consultant_said_blocks_its_replacement(self):
        """Given sign-off attempts that gave no valid decision, when the consultant had said something, whatever error ended the turn and whatever a later silent failure adds, then it cannot be replaced."""
        said = {'decision': 'object', 'objections': ['NO ROLLBACK under the rate limit']}
        cases = {
            'blocked': ('claude', dict(said, denied=True)), 'contradictory': ('claude', {'decision': 'object'}),
            'exits': ('claude', dict(said, exit=1)), 'hangs': ('claude', dict(said, stall=4)),
            'codex-hangs': ('codex', dict(said, stall=4)), 'cursor-hangs': ('cursor', dict(said, stall=8)),
            'agy-hangs': ('antigravity', dict(said, stall=5)),
            'native-only': ('claude', {'raw': '', 'native': {'text': 'x', 'decision': 'object', 'blocking_objections': ['NO ROLLBACK']}}),
        }
        with consultations() as c:
            plan, question = c.file('plan.md', 'PLAN'), c.file('q.md', 'Sign off?')
            for name, (harness, controls) in cases.items():
                c.open(name, harness)
                c.steer(name, **controls)
            c.run('round', *(c.root / n for n in cases), '--question', question, '--sign-off', plan, '--timeout', '3', expect=2)
            c.ask('exits', 'Again?', '--sign-off', plan, expect=2, fail=True)
            for name in cases:
                with self.subTest(name=name):
                    self.assertTrue(c.log(name)[1]['replied'])
                    self.replace(c, name, allowed=False)

    def test_a_consultant_that_said_nothing_can_be_replaced(self):
        """Given sign-off attempts ended by a usage limit, a crash, a hang before any output and one after only reasoning and tool use, when replaced, then each stand-in opens, and its approval covers the one it replaces."""
        cases = {'limited': {'quota': True}, 'crashed': {'fail': True}, 'silent': {'wait_for': ['/nonexistent/never']},
                 'working': {'stall': 3}}
        with consultations() as c:
            plan, question = c.file('plan.md', 'PLAN'), c.file('q.md', 'Sign off?')
            for name, controls in cases.items():
                c.open(name)
                c.steer(name, **controls)
            signing = ('--question', question, '--sign-off', plan)
            c.run('round', *(c.root / n for n in cases), *signing, '--timeout', '3', expect=2)
            for name in cases:
                with self.subTest(name=name):
                    self.assertFalse(c.log(name)[1]['replied'])
                    self.replace(c, name, allowed=True)
            stand_ins = [c.root / f'new-{name}' for name in cases]
            c.run('round', *stand_ins, *signing)
            check = c.run('check-sign-off', plan, *stand_ins)
            self.assertEqual({e['consultant']: e['replaced_by'] for e in check['consultants'] if 'replaced_by' in e},
                             {name: f'new-{name}' for name in cases})

    def replaced(self, c, *names):
        """Consultants that said nothing when asked to sign, each with a stand-in that approved. Returns the stand-ins."""
        plan, question = c.file('plan.md', 'PLAN'), c.file('q.md', 'Sign off?')
        for name in names:
            c.open(name)
            c.ask(name, 'Sign off?', '--sign-off', plan, expect=2, fail=True)
            self.replace(c, name, allowed=True)
            c.run('ask', c.root / f'new-{name}', '--question', question, '--sign-off', plan)
        return [c.root / f'new-{name}' for name in names]

    def test_a_replacement_keeps_everyone_its_predecessor_signed_with(self):
        """Given a round across two directories where one consultant said nothing and the other objected, when the first is replaced and only its stand-in is checked, then the objecting one is still named and the check fails."""
        with consultations() as c:
            for directory in ('x', 'y'):
                (c.root / directory).mkdir()
            c.open('x/quiet')
            c.open('y/dissenter')
            c.steer('x/quiet', fail=True)
            c.steer('y/dissenter', decision='object', objections=['NO ROLLBACK'])
            plan, question = c.file('plan.md', 'PLAN'), c.file('q.md', 'Sign off?')
            signing = ('--question', question, '--sign-off', plan)
            c.run('round', c.root / 'x/quiet', c.root / 'y/dissenter', *signing, expect=2)
            c.steer('x/new')
            c.run('open', c.root / 'x/new', *self.OPEN, c.file('b.md', 'B'), '--replaces', c.root / 'x/quiet')
            c.run('ask', c.root / 'x/new', *signing)
            check = c.run('check-sign-off', plan, c.root / 'x/new', expect=1)
            self.assertIn('left out', by_name(check)['dissenter']['reason'])

    def test_a_replaced_consultant_with_a_missing_or_damaged_record_fails_the_check(self):
        """Given a replaced consultant, when its manifest disappears, or a manifest holds no object or a damaged reference, then the check fails with JSON that names it."""
        with consultations() as c:
            stand_in, = self.replaced(c, 'old')
            plan = c.root / 'plan.md'
            self.assertTrue(c.run('check-sign-off', plan, stand_in)['unanimous'])
            manifest = c.root / 'old' / 'consult.json'
            saved = manifest.read_bytes()
            manifest.unlink()
            self.assertIn('unusable', by_name(c.run('check-sign-off', plan, stand_in, expect=1))['old']['reason'])
            manifest.write_bytes(saved)
            own = stand_in / 'consult.json'
            for damaged in ('[]', 'null', json.dumps(dict(json.loads(own.read_text()), replaces=7))):
                kept = own.read_bytes()
                own.write_text(damaged)
                with self.subTest(damaged=damaged[:10]):
                    self.assertIn('unusable', by_name(c.run('check-sign-off', plan, stand_in, expect=1))['new-old']['reason'])
                own.write_bytes(kept)

    def test_a_damaged_link_in_a_chain_fails_the_check(self):
        """Given a chain whose first consultant objected later and lost its manifest, when the middle one's record of whom it replaces is damaged too, then the check fails and names the middle one, so the lost objection cannot pass unseen."""
        with consultations() as c:
            middle, = self.replaced(c, 'old')
            plan = c.root / 'plan.md'
            c.ask('new-old', 'Again?', '--sign-off', plan)
            self.replace(c, 'new-old', allowed=True)
            last = c.root / 'new-new-old'
            c.run('ask', last, '--question', c.root / 'question.md', '--sign-off', plan)
            self.assertTrue(c.run('check-sign-off', plan, last)['unanimous'])
            c.ask('old', 'Again?', '--sign-off', plan, decision='object', objections=['NO ROLLBACK'])
            (c.root / 'old' / 'consult.json').unlink()
            manifest = middle / 'consult.json'
            manifest.write_text(json.dumps(dict(json.loads(manifest.read_text()), replaces=7)))
            self.assertIn('unusable', by_name(c.run('check-sign-off', plan, last, expect=1))['new-old']['reason'])

    def test_replaced_consultants_changing_during_the_check_never_combine(self):
        """Given two replaced consultants, one silent and one objecting since, when they swap while the check runs, then it never reports an agreement that no moment held."""
        with consultations() as c:
            stand_ins = self.replaced(c, 'a', 'b')
            plan = c.root / 'plan.md'
            c.ask('b', 'Again?', '--sign-off', plan, decision='object', objections=['NO ROLLBACK'])

            def swap():
                for name, controls in (('a', {'decision': 'object', 'objections': ['NO ROLLBACK']}), ('b', {})):
                    c.steer(name, **controls)
                    process = c.start('ask', c.root / name, '--question', c.root / 'question.md', '--sign-off', plan)
                    process.communicate(timeout=20)

            code, check = check_during(c, swap, plan, *stand_ins)
            self.assertEqual((code, check['unanimous']), (1, False))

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


if __name__ == '__main__':
    unittest.main()
