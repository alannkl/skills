"""What a consultation turn prints, saves and carries into later turns."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'panel' / 'scripts'))
from consult_fixture import HARNESSES, consultations
from records import pin_model


class ConsultRecords(unittest.TestCase):
    def test_reply_goes_to_its_file_and_never_to_stdout(self):
        """Given a usable reply and a harness warning, when a turn ends, then stdout names the files, usage and notices without the reply, reply.md holds it exactly and the log keeps it."""
        with consultations() as c:
            opened = c.open('a', text='THE REPLY\nsecond line', warn='permission denied for one optional tool')
            self.assertNotIn('THE REPLY', c.stdout)
            self.assertEqual({k: opened[k] for k in ('ok', 'status', 'turn', 'error', 'error_kind')},
                             {'ok': True, 'status': 'completed', 'turn': 1, 'error': '', 'error_kind': None})
            self.assertEqual(opened['reply'], str(c.root / 'a' / 'turns' / 't1' / 'reply.md'))
            self.assertEqual(Path(opened['reply']).read_text().rstrip('\n'), 'THE REPLY\nsecond line')
            self.assertEqual(opened['usage']['tokens'], {'input_tokens': 10})
            self.assertEqual(opened['permission_notices'], ['permission denied for one optional tool'])
            entry = c.log('a')[0]
            self.assertEqual(entry['text'], 'THE REPLY\nsecond line')
            self.assertEqual(entry['permission_notices'], opened['permission_notices'])
            c.ask('a', text='ANOTHER REPLY')
            self.assertNotIn('ANOTHER REPLY', c.stdout)
            c.run('close', c.root / 'a')
            c.steer('a', text='REOPENED REPLY')
            reopened = c.run('reopen', c.root / 'a', '--question', c.root / 'question.md')
            self.assertNotIn('REOPENED REPLY', c.stdout)
            self.assertIn('REOPENED REPLY', Path(reopened['reply']).read_text())

    def test_failed_turn_has_no_reply_file(self):
        """Given a harness that exits without a reply, when asked, then the turn fails with its error and no reply path."""
        with consultations() as c:
            c.open('a')
            failed = c.ask('a', fail=True, expect=2)
            self.assertEqual((failed['ok'], failed['status'], failed['reply']), (False, 'failed', None))
            self.assertIn('harness crashed', failed['error'])
            self.assertEqual(failed['error_kind'], 'harness_error')
            self.assertFalse((c.root / 'a' / 'turns' / 't2' / 'reply.md').exists())

    def test_blocked_opening_keeps_its_session_and_unapproved_text(self):
        """Given an opening blocked by a denied tool call, when asked again on any harness, then the first turn failed with its text marked unapproved and the second resumes the session that holds the brief."""
        for harness in HARNESSES:
            with consultations() as c, self.subTest(harness=harness):
                blocked = c.open('a', harness, text='PARTIAL VIEW', denied=True, expect=2)
                self.assertEqual((blocked['ok'], blocked['status'], blocked['error_kind'], blocked['unapproved']),
                                 (False, 'blocked', 'permission_denied', True))
                self.assertTrue(blocked['permission_notices'])
                self.assertNotIn('PARTIAL VIEW', c.stdout)
                first, _, rest = Path(blocked['reply']).read_text().partition('\n')
                self.assertIn('UNAPPROVED', first)
                self.assertIn('PARTIAL VIEW', rest)
                entry = c.log('a')[0]
                self.assertEqual((entry['ok'], entry['unapproved'], entry['text']), (False, True, 'PARTIAL VIEW'))
                session = c.manifest('a')['session_id']
                self.assertTrue(session)
                answered = c.ask('a', text='FULL VIEW')
                self.assertNotIn('unapproved', answered)
                self.assertIn(session, c.argv('a', 2))
                self.assertNotIn('--session-id', c.argv('a', 2))
                self.assertEqual(c.manifest('a')['session_id'], session)

    def test_replacement_history_keeps_the_unapproved_marker(self):
        """Given a blocked opening and a usable second turn, when the session is lost, then the fresh session's history marks only the blocked reply as unapproved."""
        with consultations() as c:
            c.open('a', text='PARTIAL VIEW', denied=True, expect=2)
            c.ask('a', text='FULL VIEW')
            replaced = c.ask('a', missing=True)
            self.assertIn('replacement', replaced)
            history = json.loads(c.prompt('a', '3/fresh').split('retained as evidence:\n')[1])
            self.assertEqual([(h['reply'], h.get('unapproved', False)) for h in history],
                             [('PARTIAL VIEW', True), ('FULL VIEW', False)])

    def test_claude_alias_stays_on_the_model_that_opened_the_session(self):
        """Given an alias confirmed as one exact ID at opening, usable or blocked, when the alias later means a newer model, then later turns and a replacement session still request the first ID and the manifest keeps the requested name."""
        for denied in (False, True):
            with consultations() as c, self.subTest(denied=denied):
                c.open('a', model='opus', resolves={'opus': 'claude-opus-5-6'}, denied=denied, expect=2 if denied else 0)
                moved = {'opus': 'claude-opus-5-9'}
                c.ask('a', resolves=moved)
                c.ask('a', resolves=moved, missing=True)
                models = [argv[argv.index('--model') + 1] for argv in (c.argv('a', 1), c.argv('a', 2), c.argv('a', '3/fresh'))]
                self.assertEqual(models, ['opus', 'claude-opus-5-6', 'claude-opus-5-6'])
                manifest = c.manifest('a')
                self.assertEqual((manifest['settings']['model'], manifest['pinned_model']), ('opus', 'claude-opus-5-6'))

    def test_only_a_claude_alias_is_pinned(self):
        """Given a requested name and a confirmed ID, when pinning, then only a Claude alias is replaced, its context tag survives and the first pin holds."""
        for harness, requested, confirmed, expected in (
                ('claude', 'opus', 'claude-opus-5-6', 'claude-opus-5-6'),
                ('claude', 'opus[1m]', 'claude-opus-5-6[1m]', 'claude-opus-5-6[1m]'),
                ('claude', 'opus[1m]', 'claude-opus-5-6', 'claude-opus-5-6[1m]'),
                ('claude', 'opus', None, None),
                ('claude', 'claude-opus-5-5', 'claude-opus-5-6', None),
                ('claude', 'us.anthropic.claude-opus-5-5-v1:0', 'claude-opus-5-6', None),
                ('codex', 'astra', 'gpt-6-astra', None),
                ('cursor', 'composer', 'composer-2.5', None)):
            with self.subTest(harness=harness, requested=requested, confirmed=confirmed):
                record = {'harness': harness, 'settings': {'model': requested}}
                pin_model(record, confirmed)
                self.assertEqual(record.get('pinned_model'), expected)
                self.assertEqual(record['settings'], {'model': requested})
                pin_model(record, 'claude-opus-9')
                if expected:
                    self.assertEqual(record['pinned_model'], expected)

    def test_records_from_before_these_fields_still_work(self):
        """Given a manifest, log and terminal record without the newer fields, when asked and then replaced, then the alias is pinned from the next turn and the old reply reaches the new session."""
        with consultations() as c:
            c.open('a', model='opus', text='OLD REPLY')
            manifest = c.manifest('a')
            manifest.pop('pinned_model', None)
            (c.root / 'a' / 'consult.json').write_text(json.dumps(manifest))
            entry = c.log('a')[0]
            old = {k: entry[k] for k in ('turn', 'question', 'attempt', 'ok', 'text', 'usage')}
            (c.root / 'a' / 'log.jsonl').write_text(json.dumps(old) + '\n')
            path = c.root / 'a' / 'turns' / 't1' / 'terminal.json'
            terminal = json.loads(path.read_text())
            del terminal['model'], terminal['permission_notices']
            path.write_text(json.dumps(terminal))
            (c.root / 'a' / 'turns' / 't1' / 'reply.md').unlink()
            check = c.run('check-sign-off', c.root / 'brief.md', c.root / 'a', expect=1)
            self.assertIn('no sign-off', check['consultants'][0]['reason'])
            c.ask('a', resolves={'opus': 'claude-opus-5-6'})
            self.assertEqual(c.manifest('a')['pinned_model'], 'claude-opus-5-6')
            c.ask('a', missing=True)
            self.assertIn('OLD REPLY', c.prompt('a', '3/fresh'))


if __name__ == '__main__':
    unittest.main()
