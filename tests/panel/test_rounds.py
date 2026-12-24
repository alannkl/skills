"""One frozen package sent to several open consultations at once."""
import unittest

from consult_fixture import consultations, until


def by_name(outcome):
    return {entry['consultant']: entry for entry in outcome['consultants']}


class RoundBehavior(unittest.TestCase):
    def test_consultants_answer_in_parallel_without_reply_text_on_stdout(self):
        """Given consultants that each wait for the others to start, when a round runs, then all answer the same question, and stdout lists them in order with no reply text."""
        with consultations() as c:
            names = ('astra', 'neon', 'opus')
            for name, harness in zip(names, ('codex', 'antigravity', 'claude')):
                c.open(name, harness)
            for name in names:
                c.steer(name, text=f'REPLY OF {name}', wait_for=[str(c.root / n / 'started') for n in names])
            result = c.run('round', *(c.root / n for n in names), '--question', c.file('q.md', 'SHARED QUESTION'),
                           '--attach', c.file('evidence.md', 'SHARED EVIDENCE'))
            self.assertTrue(result['ok'])
            self.assertEqual([e['consultant'] for e in result['consultants']], list(names))
            self.assertNotIn('REPLY OF', c.stdout)
            for name, entry in by_name(result).items():
                self.assertEqual((entry['ok'], entry['turn'], entry['directory']), (True, 2, str(c.root / name)))
                self.assertIn(f'REPLY OF {name}', (c.root / name / 'turns' / 't2' / 'reply.md').read_text())
                self.assertIn('SHARED QUESTION', c.prompt(name, 2))
                self.assertIn('SHARED EVIDENCE', c.prompt(name, 2))

    def test_edits_during_the_round_change_nothing(self):
        """Given consultants still running, when every input file is edited, then each prompt, the kept copy and the signed hash are those of the files as the round read them."""
        with consultations() as c:
            release = c.root / 'release'
            for name in ('a', 'b'):
                c.open(name)
                c.steer(name, wait_for=[str(release)])
            question, evidence, plan = (c.file(n, f'ORIGINAL {n}') for n in ('q.md', 'evidence.md', 'plan.md'))
            process = c.start('round', c.root / 'a', c.root / 'b', '--question', question, '--attach', evidence,
                              '--attach', plan, '--sign-off', plan)
            until(lambda: all((c.root / n / 'started').exists() for n in ('a', 'b')))
            for name in ('q.md', 'evidence.md', 'plan.md'):
                c.file(name, 'EDITED')
            release.touch()
            for name, entry in by_name(c.finish(process)).items():
                prompt = c.prompt(name, 2)
                self.assertNotIn('EDITED', prompt)
                for original in ('q.md', 'evidence.md', 'plan.md'):
                    self.assertIn(f'ORIGINAL {original}', prompt)
                with open(entry['sign_off']['copy']) as copy:
                    self.assertEqual(copy.read(), 'ORIGINAL plan.md')
            self.assertFalse(c.run('check-sign-off', plan, c.root / 'a', c.root / 'b', expect=1)['unanimous'])
            c.file('plan.md', 'ORIGINAL plan.md')
            self.assertTrue(c.run('check-sign-off', plan, c.root / 'a', c.root / 'b')['unanimous'])

    def test_failing_consultants_do_not_stop_or_hide_the_others(self):
        """Given one missing, one closed, one busy, one failing and one working consultant, when a round runs, then each has its own entry, only the working one is ok and the command exits 2."""
        with consultations() as c:
            for name in ('closed', 'busy', 'failing', 'working'):
                c.open(name)
            c.run('close', c.root / 'closed')
            c.steer('busy', wait_for=[str(c.root / 'release')])
            c.steer('failing', fail=True)
            process = c.start('ask', c.root / 'busy', '--question', c.file('q.md', 'Q'))
            until((c.root / 'busy' / 'started').exists)
            names = ('missing', 'closed', 'busy', 'failing', 'working')
            entries = by_name(c.run('round', *(c.root / n for n in names), '--question', c.root / 'q.md', expect=2))
            (c.root / 'release').touch()
            c.finish(process)
            self.assertEqual([n for n in names if entries[n]['ok']], ['working'])
            for name, error in (('missing', 'No consultation'), ('closed', 'closed'), ('busy', 'active writer'),
                                ('failing', 'log.jsonl')):
                self.assertIn(error, entries[name]['error'])
            self.assertIn('harness crashed', c.log('failing')[-1]['error'])
            self.assertFalse((c.root / 'missing').exists())
            self.assertEqual(c.manifest('closed')['turns'], 1)

    def test_shared_replies_are_the_others_latest_usable_ones(self):
        """Given a usable reply followed by a blocked one, when a round shares replies, then each consultant gets the others' latest usable reply unedited under its directory name, never a blocked one or its own."""
        with consultations() as c:
            c.open('a', text='A FIRST')
            c.ask('a', text='A LATEST\n  "kept" exactly')
            c.ask('a', text='A BLOCKED', denied=True, expect=2)
            c.open('b', text='B FIRST')
            for name in ('a', 'b'):
                c.steer(name)
            question = c.file('q.md', 'ROUND TWO')
            entries = by_name(c.run('round', c.root / 'a', c.root / 'b', '--question', question, '--share-replies'))
            self.assertEqual((entries['a']['shared_replies'], entries['b']['shared_replies']), ({'b': 1}, {'a': 2}))
            to_a, to_b = c.prompt('a', 4), c.prompt('b', 2)
            self.assertIn('B FIRST', to_a)
            self.assertNotIn('A LATEST', to_a)
            self.assertRegex(to_b, r'reply from a\b.*\nA LATEST\n  "kept" exactly\n')
            for absent in ('A FIRST', 'A BLOCKED', 'B FIRST'):
                self.assertNotIn(absent, to_b)
            c.steer('a')
            c.run('round', c.root / 'a', c.root / 'b', '--question', question)
            self.assertNotIn('B FIRST', c.prompt('a', 5))
            alone = c.run('round', c.root / 'a', '--question', question, '--share-replies')
            self.assertEqual(alone['consultants'][0]['shared_replies'], {})

    def test_own_reply_is_shared_only_after_its_session_was_replaced(self):
        """Given a consultant whose session was replaced by a turn that gave no usable reply, when a round shares replies, then it also gets its own last usable reply, and no longer once it has answered in the new session."""
        with consultations() as c:
            c.open('a', text='A OWN VIEW')
            c.open('b', text='B VIEW')
            c.ask('a', missing=True, denied=True, text='A BLOCKED', expect=2)
            for name in ('a', 'b'):
                c.steer(name, text=f'{name} SECOND')
            question = c.file('q.md', 'ROUND TWO')
            entries = by_name(c.run('round', c.root / 'a', c.root / 'b', '--question', question, '--share-replies'))
            self.assertEqual(entries['a']['shared_replies'], {'a': 1, 'b': 1})
            self.assertIn('A OWN VIEW', c.prompt('a', 3))
            c.run('round', c.root / 'a', c.root / 'b', '--question', question, '--share-replies')
            self.assertNotIn('a SECOND', c.prompt('a', 4))
            self.assertIn('b SECOND', c.prompt('a', 4))

    def test_unusable_arguments_dispatch_nothing(self):
        """Given an unreadable input or two consultants with one name, when a round starts, then it exits 2 before any turn."""
        with consultations() as c:
            c.open('a')
            question = c.file('q.md', 'Q')
            for arguments in ((c.root / 'a', '--question', c.root / 'none.md'),
                              (c.root / 'a', '--question', question, '--attach', c.root / 'none.md'),
                              (c.root / 'a', '--question', question, '--sign-off', c.root / 'none.md'),
                              (c.root / 'a', c.root / 'a', '--question', question)):
                self.assertFalse(c.run('round', *arguments, expect=2)['ok'])
            self.assertEqual(c.manifest('a')['turns'], 1)


if __name__ == '__main__':
    unittest.main()
