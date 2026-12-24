"""Persistent-panel behavior, pinned before implementation."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_panel
from test_panel import Fixture, preset, PACKAGE
from task_fixture import TaskFixture, repository, implement
from fakes import FakeAdapter
from engine import Panel, StopRun
from conversation import continue_panel, stop_panel
from recovery import recover_run
from records import Records
from adapters.base import Terminal, atomic_json


def saved(root):
    return json.loads((Path(root) / 'run' / 'manifest.json').read_text())


class ContinuationBehavior(unittest.TestCase):
    run_scenario = test_panel.PanelBehavior.run_scenario

    def test_reopen_preserves_sessions_and_prior_results(self):
        """Stopped panels retain participants, history, workspaces and prior results and require fresh approval."""
        for name in ('independent-discussion', 'leader-members', 'flat-peers'):
            async def scenario(root):
                f = Fixture(root, name)
                first = await f.run()
                prior = {Path(first[k]): Path(first[k]).read_bytes() for k in ('candidate', 'discussion_report')}
                original = saved(root)
                stop_panel(Path(root) / 'run')
                adapter = FakeAdapter()
                panel = continue_panel(Path(root) / 'run', 'Decision while stopped: retain the API.', {'fake': adapter}, reopen=True)
                result = await panel.run()
                self.assertEqual(result['outcome'], 'agreed')
                self.assertEqual(result['discussion'], 2)
                self.assertEqual(adapter.sessions, 0)
                for pid, person in original['participants'].items():
                    own = [v for v in adapter.inputs if v['participant_id'] == pid]
                    self.assertEqual({v['session'] for v in own}, {person['session_id']})
                    self.assertEqual(own[0]['prior_briefs'][0]['text'], 'Design a bounded runner')
                    self.assertTrue(any(e['kind'] == 'review' for e in own[0]['events']))
                    self.assertEqual(own[0]['working_directory'], original['workspaces']['working_directories'][pid])
                self.assertEqual(set(result['reviews']), set(original['required_approvers']))
                self.assertTrue(all(v['revision'] == 'b2-r1' for v in result['reviews'].values()))
                self.assertEqual(saved(root)['roster'], original['roster'])
                self.assertEqual(saved(root)['execution'], original['execution'])
                for path, content in prior.items():
                    self.assertEqual(path.read_bytes(), content)
                with self.assertRaisesRegex(ValueError, 'already active'):
                    continue_panel(Path(root) / 'run', 'Duplicate reopen', {'fake': adapter}, reopen=True)
            with self.subTest(preset=name):
                self.run_scenario(scenario)

    def test_claude_alias_stays_pinned_across_turns_and_followups(self):
        """Given Claude participants on an alias, when the alias later means a newer model, then later turns and follow-ups, fresh sessions included, request the first confirmed ID, shown in the report; another harness's model is never replaced."""
        for harness, pinned in (('claude', 'claude-opus-5-6'), ('codex', None)):
            async def scenario(root):
                def build(adapter):
                    f = Fixture(root)
                    f.panel.records.close()
                    roster = json.loads(json.dumps(f.roster))
                    for person in roster['participants']:
                        person.update(harness=harness, settings={'model': 'opus'})
                    return Panel(preset('independent-discussion'), 'Design', roster, Path(root) / 'pinned', {harness: adapter},
                                 idle_seconds=2, run_seconds=30, max_cycles=2)
                adapter = FakeAdapter()
                adapter.confirms = 'claude-opus-5-6'
                expected = {'requested': 'opus', 'pinned': pinned}
                report = await build(adapter).run()
                self.assertEqual(report['outcome'], 'agreed')
                self.assertEqual(report['models'], {pid: expected for pid in ('ada', 'bert', 'cy')})
                self.assertEqual({v['model'] for v in adapter.inputs if v['phase'] == 'initial'}, {'opus'})
                self.assertEqual({v['model'] for v in adapter.inputs if v['phase'] != 'initial'}, {pinned or 'opus'})
                for fresh in (False, True):
                    later = FakeAdapter()
                    later.confirms = 'claude-opus-5-9'
                    panel = continue_panel(Path(root) / 'pinned', 'Follow up', {harness: later}, fresh_sessions=fresh)
                    report = await panel.run()
                    self.assertEqual({v['model'] for v in later.inputs}, {pinned or 'opus'})
                    self.assertEqual(report['models']['ada'], expected)
                person = json.loads((Path(root) / 'pinned' / 'manifest.json').read_text())['participants']['ada']
                self.assertEqual((person['settings']['model'], person.get('pinned_model')), ('opus', pinned))
            with self.subTest(harness=harness):
                self.run_scenario(scenario)

    def test_records_without_model_or_notices_continue(self):
        """Given a finished panel saved before confirmed models and notices, when continued and when recovered, then both work with an empty notice list."""
        for recover in (False, True):
            async def scenario(root):
                await Fixture(root).run()
                run_dir = Path(root) / 'run'
                events = [json.loads(line) for line in (run_dir / 'events.jsonl').read_text().splitlines()]
                for event in events:
                    if event['kind'] == 'terminal_result':
                        del event['data']['result']['model'], event['data']['result']['permission_notices']
                (run_dir / 'events.jsonl').write_text(''.join(json.dumps(event) + '\n' for event in events))
                adapter = FakeAdapter()
                if recover:
                    atomic_json(run_dir / 'manifest.json', dict(saved(root), status='running'))
                    report = recover_run(run_dir, {'fake': adapter})
                    self.assertEqual(adapter.inputs, [])
                else:
                    report = await continue_panel(run_dir, 'Follow up', {'fake': adapter}).run()
                    self.assertEqual(report['outcome'], 'agreed')
                self.assertEqual(report['permission_notices'], [])
            with self.subTest(recover=recover):
                self.run_scenario(scenario)

    def test_reopen_keeps_continuation_guards(self):
        """Unavailable identity, changed evidence, unfinished work and uncertainty refuse reopening without dispatch."""
        for case in ('missing-session', 'source', 'candidate', 'running', 'report', 'uncertain', 'dispatch', 'writer'):
            async def scenario(root):
                f = Fixture(root)
                first = await f.run()
                run_dir = Path(root) / 'run'
                stop_panel(run_dir)
                manifest = saved(root)
                lock = None
                if case == 'missing-session':
                    manifest['participants']['ada']['session_id'] = None
                elif case == 'source':
                    path = Path(manifest['source']) / 'contract.txt'
                    path.chmod(0o644)
                    path.write_text('Changed evidence')
                elif case == 'candidate':
                    path = Path(first['candidate'])
                    path.chmod(0o644)
                    path.write_text('Changed result')
                elif case == 'running':
                    manifest['status'] = 'running'
                elif case == 'report':
                    (run_dir / 'report.json').unlink()
                elif case in ('uncertain', 'dispatch'):
                    records = Records(run_dir, existing=True)
                    if case == 'uncertain':
                        records.append('cancel', 'initial', confirmed_inactive=False)
                    else:
                        records.append('dispatch', 'initial', participant='ada', turn_id='t999')
                    records.close()
                else:
                    lock = Records(run_dir, existing=True)
                atomic_json(run_dir / 'manifest.json', manifest)
                before = (run_dir / 'manifest.json').read_bytes()
                events = (run_dir / 'events.jsonl').read_bytes()
                adapter = FakeAdapter()
                try:
                    with self.assertRaises(ValueError):
                        continue_panel(run_dir, 'Reopen safely', {'fake': adapter}, reopen=True)
                finally:
                    if lock:
                        lock.close()
                self.assertEqual(adapter.inputs, [])
                self.assertEqual((run_dir / 'manifest.json').read_bytes(), before)
                self.assertEqual((run_dir / 'events.jsonl').read_bytes(), events)
            with self.subTest(case=case):
                self.run_scenario(scenario)

    def test_terminal_resume_failure_starts_fresh_with_visible_history(self):
        """Definitive session loss replaces only that participant and restores permitted context, never private peer contributions."""
        class MissingSession(FakeAdapter):
            def __init__(self, missing):
                super().__init__()
                self.missing = missing

            def resume(self, session_id, input, settings):
                handle = super().resume(session_id, input, settings)
                if session_id == self.missing:
                    original = handle.completion
                    async def missing():
                        await original
                        return Terminal(session_id, exit_status=1, outcome='session_unavailable', error='Session expired')
                    handle.completion = test_panel.asyncio.create_task(missing())
                return handle

        async def scenario(root):
            f = Fixture(root)
            first = await f.run()
            before = saved(root)
            old = before['participants']['ada']['session_id']
            stop_panel(Path(root) / 'run')
            adapter = MissingSession(old)
            panel = continue_panel(Path(root) / 'run', 'Reopen with the previous decision.', {'fake': adapter}, reopen=True)
            result = await panel.run()
            self.assertEqual(result['outcome'], 'agreed')
            self.assertEqual(adapter.sessions, 1)
            after = saved(root)
            new = after['participants']['ada']['session_id']
            self.assertNotEqual(new, old)
            self.assertEqual(after['participants']['ada']['retired_sessions'], [old])
            for pid in ('bert', 'cy'):
                self.assertEqual(after['participants'][pid]['session_id'], before['participants'][pid]['session_id'])
            fresh = next(v for v in adapter.inputs if v['session'] == new)
            self.assertIn('previous decision', fresh['brief'])
            self.assertTrue(any(e['kind'] == 'review' for e in fresh['events']))
            self.assertTrue(all(e['data'].get('brief_revision', 1) < 2 for e in fresh['events']))
            self.assertEqual(fresh['working_directory'], before['workspaces']['working_directories']['ada'])
            self.assertEqual(result['session_replacements'][0]['previous_session'], old)
            self.assertEqual(result['session_replacements'][0]['new_session'], new)
            self.assertEqual(set(result['reviews']), {'ada', 'bert', 'cy'})
            self.assertTrue(Path(first['discussion_report']).exists())
        self.run_scenario(scenario)

    def test_fresh_sessions_supply_history_by_reference(self):
        """Given a finished discussion, when continued with fresh sessions, then every participant starts a new session, gets no prior events inline, and can read its own visible history from a file."""
        async def scenario(root):
            f = Fixture(root)
            await f.run()
            before = saved(root)
            adapter = FakeAdapter()
            panel = continue_panel(Path(root) / 'run', 'Answer the follow-up.', {'fake': adapter}, fresh_sessions=True)
            report = await panel.run()
            self.assertEqual(report['outcome'], 'agreed', report['reason'])
            self.assertEqual(adapter.sessions, 3)
            after = saved(root)
            for pid in ('ada', 'bert', 'cy'):
                old = before['participants'][pid]['session_id']
                self.assertEqual(after['participants'][pid]['retired_sessions'], [old])
                self.assertNotEqual(after['participants'][pid]['session_id'], old)
                first = next(p for p in adapter.inputs if p['participant_id'] == pid)
                self.assertTrue(all(e['data'].get('brief_revision') == 2 for e in first['events']))
                self.assertEqual(first['prior_briefs'], [])
                history_file = Path(first['history_file'])
                self.assertEqual(history_file.parent, Path(root).resolve() / 'run' / 'participants' / pid / 'scratch')
                self.assertIn(str(history_file.parent), first['read_directories'])
                history = json.loads(history_file.read_text())
                self.assertEqual([b['text'] for b in history['prior_briefs']], ['Design a bounded runner'])
                self.assertTrue(any(e['kind'] == 'review' for e in history['events']))
                self.assertTrue(all(pid in e['visibility'] or 'all' in e['visibility'] for e in history['events']))
            self.assertEqual({r['participant'] for r in report['session_replacements']}, {'ada', 'bert', 'cy'})
            again = FakeAdapter()
            report = await continue_panel(Path(root) / 'run', 'One more question.', {'fake': again}).run()
            self.assertEqual(report['outcome'], 'agreed', report['reason'])
            self.assertEqual(again.sessions, 0, 'A plain follow-up resumes the new sessions')
            self.assertTrue(all(p['history_file'] is None for p in again.inputs))
            self.assertEqual([b['text'] for b in again.inputs[0]['prior_briefs']], ['Design a bounded runner', 'Answer the follow-up.'])
        self.run_scenario(scenario)

    def test_interrupted_fresh_start_can_continue(self):
        """Given a fresh-session follow-up interrupted before any participant started, when recovered and continued, then the pending participants start fresh instead of blocking, and no empty session is retired."""
        async def scenario(root):
            f = Fixture(root)
            await f.run()
            before = saved(root)
            panel = continue_panel(Path(root) / 'run', 'Interrupted follow-up.', {'fake': FakeAdapter()}, fresh_sessions=True)
            panel.records.close()
            recovered = recover_run(Path(root) / 'run', {'fake': FakeAdapter()})
            self.assertEqual(recovered['outcome'], 'incomplete')
            adapter = FakeAdapter()
            report = await continue_panel(Path(root) / 'run', 'Try again.', {'fake': adapter}).run()
            self.assertEqual(report['outcome'], 'agreed', report['reason'])
            self.assertEqual(adapter.sessions, 3)
            after = saved(root)
            for pid in ('ada', 'bert', 'cy'):
                self.assertEqual(after['participants'][pid]['retired_sessions'], [before['participants'][pid]['session_id']])
                first = next(p for p in adapter.inputs if p['participant_id'] == pid)
                self.assertTrue(first['history_file'].endswith('history-d3.json'))
                self.assertTrue(all(e['data'].get('brief_revision') == 3 for e in first['events']))
        self.run_scenario(scenario)

    def test_lost_fresh_session_keeps_history_by_reference(self):
        """Given a fresh session lost mid-discussion, when the runner replaces it, then earlier discussions stay in the history file and only the current discussion is replayed inline."""
        class LoseOnce(FakeAdapter):
            lost = None

            def resume(self, session_id, input, settings):
                handle = super().resume(session_id, input, settings)
                if self.lost is None and json.loads(input.split('PANEL_INPUT\n')[1])['participant_id'] == 'ada':
                    self.lost = session_id
                    original = handle.completion
                    async def missing():
                        await original
                        return Terminal(session_id, exit_status=1, outcome='session_unavailable', error='Session expired')
                    handle.completion = test_panel.asyncio.create_task(missing())
                return handle

        async def scenario(root):
            f = Fixture(root)
            await f.run()
            adapter = LoseOnce()
            report = await continue_panel(Path(root) / 'run', 'Fresh follow-up.', {'fake': adapter}, fresh_sessions=True).run()
            self.assertEqual(report['outcome'], 'agreed', report['reason'])
            self.assertIsNotNone(adapter.lost)
            replacement = next(p for p in adapter.inputs if p['participant_id'] == 'ada' and p['session'] != adapter.lost)
            self.assertTrue(replacement['history_file'])
            self.assertTrue(replacement['events'])
            self.assertTrue(all(e['data'].get('brief_revision') == 2 for e in replacement['events']))
        self.run_scenario(scenario)

    def test_fresh_sessions_flag_requires_a_followup(self):
        """Given --fresh-sessions without --continue or --reopen, when the CLI runs, then it refuses before launching anything."""
        result = subprocess.run([sys.executable, str(PACKAGE / 'scripts' / 'panel.py'), '--fresh-sessions', '--stop', '/nonexistent'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('--fresh-sessions', json.loads(result.stdout)['error'])

    def test_crash_during_report_publication(self):
        """Given a follow-up crash while publishing its report, when continuing or recovering, then never archive the previous answer as the new one or lose its original report."""
        for target in ('discussion-2.json', 'report.json'):
            async def scenario(root):
                f = Fixture(root)
                first = await f.run()
                prior = Path(first['discussion_report']).read_bytes()
                adapter = FakeAdapter()
                panel = continue_panel(Path(root) / 'run', 'Follow-up whose report publication fails', {'fake': adapter})
                def crash(path, value):
                    if Path(path).name == target:
                        raise OSError('Crash while publishing report')
                    return atomic_json(path, value)
                with patch('engine.atomic_json', crash):
                    with self.assertRaisesRegex(OSError, 'publishing'):
                        await panel.run()
                panel.records.close()
                with self.assertRaisesRegex(ValueError, 'recover'):
                    unexpected = continue_panel(Path(root) / 'run', 'Next question', {'fake': adapter})
                    unexpected.records.close()
                before = len(adapter.inputs)
                recovered = recover_run(Path(root) / 'run', {'fake': adapter})
                self.assertEqual(recovered['discussion'], 2)
                self.assertEqual(recovered['outcome'], 'agreed' if target == 'report.json' else 'incomplete')
                self.assertIn('b2-r1', recovered['candidate'])
                self.assertTrue(all(r['revision'] == 'b2-r1' for r in recovered['reviews'].values()))
                self.assertEqual(Path(first['discussion_report']).read_bytes(), prior)
                self.assertEqual(recover_run(Path(root) / 'run', {'fake': adapter}), recovered)
                self.assertEqual(len(adapter.inputs), before)
            with self.subTest(target=target):
                self.run_scenario(scenario)

    def test_followups_keep_sessions_and_shared_history(self):
        """Given three participants in each preset, when two follow-ups arrive after answers, then the same sessions see prior discussion and user decisions and approve each new answer."""
        for name in ('independent-discussion', 'leader-members', 'flat-peers'):
            async def scenario(root):
                f = Fixture(root, name)
                first = await f.run()
                self.assertEqual(first['outcome'], 'agreed')
                sessions = {pid: p['session_id'] for pid, p in saved(root)['participants'].items()}
                all_inputs = list(f.adapter.inputs)
                briefs = ['Design a bounded runner']
                for number, question in enumerate(('Keep the document generic. Explain the tradeoff.', 'Use that decision to recommend skill changes.'), 2):
                    adapter = FakeAdapter()
                    panel = continue_panel(Path(root) / 'run', question, {'fake': adapter})
                    report = await panel.run()
                    self.assertEqual(report['outcome'], 'agreed', report['reason'])
                    self.assertEqual(report['discussion'], number)
                    self.assertEqual(report['conversation'], 'active')
                    self.assertEqual(adapter.sessions, 0, 'A follow-up must only resume saved sessions')
                    self.assertEqual(set(report['reviews']), set(sessions))
                    for pid, session in sessions.items():
                        own = [p for p in adapter.inputs if p['participant_id'] == pid]
                        self.assertEqual({p['session'] for p in own}, {session})
                        self.assertEqual(own[0]['brief'], question)
                        self.assertEqual([b['text'] for b in own[0]['prior_briefs']], briefs)
                        prior_reviews = [e for e in own[0]['events'] if e['kind'] == 'review']
                        self.assertEqual({e['sender'] for e in prior_reviews}, set(sessions))
                        self.assertTrue(all(e['data']['brief_revision'] < own[0]['brief_revision'] for e in prior_reviews))
                        if name == 'independent-discussion':
                            self.assertFalse(any(e['data'].get('brief_revision') == number for e in own[0]['events']))
                    briefs.append(question)
                    all_inputs.extend(adapter.inputs)
                for pid in sessions:
                    delivered = [e['id'] for p in all_inputs if p['participant_id'] == pid for e in p['events']]
                    self.assertEqual(len(delivered), len(set(delivered)), 'Acknowledged events must not be redelivered')
            with self.subTest(preset=name):
                self.run_scenario(scenario)

    def test_each_answer_has_fresh_limits_and_immutable_approval(self):
        """Given an approved answer and elapsed idle time, when following up, then fresh limits apply, old approvals cannot approve the new answer, and the prior report and result stay unchanged."""
        async def scenario(root):
            offset = 0
            clock = SimpleNamespace(monotonic=lambda: time.monotonic() + offset)
            with patch('engine.time', clock):
                f = Fixture(root, max_cycles=1)
                first = await f.run()
                prior = {Path(first[key]): Path(first[key]).read_bytes() for key in ('candidate', 'discussion_report')}
                stale = first['reviews']['cy']
                adapter = FakeAdapter(lambda p: dict(stale) if p['phase'] == 'review' and p['participant_id'] == 'cy' else None)
                offset = 100000
                panel = continue_panel(Path(root) / 'run', 'A different question needing new approval', {'fake': adapter})
                second = await panel.run()
            self.assertEqual(second['outcome'], 'incomplete')
            self.assertFalse(second['approved'])
            self.assertEqual(second['required_approvers'], ['ada', 'bert', 'cy'])
            self.assertEqual(second['reviews']['ada']['revision'], 'b2-r1')
            self.assertNotIn('cy', second['reviews'])
            self.assertIn('stale', second['failures'][0]['error'])
            self.assertNotEqual(first['candidate'], second['candidate'])
            for path, content in prior.items():
                self.assertEqual(path.read_bytes(), content)
            self.assertEqual(len(second['usage']), len(adapter.inputs))
        self.run_scenario(scenario)

    def test_followup_changes_limits(self):
        """Given a saved panel, when a follow-up passes new limits, then they replace the saved ones, the round cap follows the cycle cap, invalid values are rejected, and the discussion records the limits in force."""
        async def scenario(root):
            f = Fixture(root)
            self.assertEqual((await f.run())['outcome'], 'agreed')
            self.assertEqual(saved(root)['limits']['idle_seconds'], 2)
            with self.assertRaisesRegex(ValueError, 'deadlines'):
                continue_panel(Path(root) / 'run', 'Question', {'fake': FakeAdapter()}, limits={'idle_seconds': -1})
            adapter = FakeAdapter()
            panel = continue_panel(Path(root) / 'run', 'Question', {'fake': adapter}, limits={'idle_seconds': 7, 'max_cycles': 1, 'run_seconds': None})
            self.assertEqual((panel.idle_seconds, panel.max_cycles, panel.max_rounds), (7, 1, 5))
            report = await panel.run()
            self.assertEqual(report['outcome'], 'agreed')
            limits = saved(root)['limits']
            self.assertEqual((limits['idle_seconds'], limits['max_cycles'], limits['max_rounds'], limits['run_seconds']), (7, 1, 5, 30))
            start = next(e for e in panel.records.events if e['kind'] == 'discussion_start' and e['data']['discussion'] == 2)
            self.assertEqual(start['data']['limits'], limits)
            unchanged = continue_panel(Path(root) / 'run', 'Again', {'fake': FakeAdapter()})
            self.assertEqual(unchanged.idle_seconds, 7)
            unchanged.records.close()
        self.run_scenario(scenario)

    def test_adapter_windows_survive_followup(self):
        """Given a panel saved without an explicit idle limit, when continued without one, then adapters keep their own windows; a numeric limit passed once stays saved for later follow-ups."""
        async def scenario(root):
            f = Fixture(root, idle_seconds=None)
            self.assertEqual((await f.run())['outcome'], 'agreed')
            self.assertIsNone(saved(root)['limits']['idle_seconds'])
            panel = continue_panel(Path(root) / 'run', 'Question', {'fake': FakeAdapter()})
            self.assertIsNone(panel.idle_seconds)
            self.assertEqual((await panel.run())['outcome'], 'agreed')
            self.assertIsNone(saved(root)['limits']['idle_seconds'])
            panel = continue_panel(Path(root) / 'run', 'Again', {'fake': FakeAdapter()}, limits={'idle_seconds': 7})
            self.assertEqual((await panel.run())['outcome'], 'agreed')
            later = continue_panel(Path(root) / 'run', 'Once more', {'fake': FakeAdapter()})
            self.assertEqual(later.idle_seconds, 7)
            later.records.close()
        self.run_scenario(scenario)

    def test_saved_turn_cap_becomes_idle_window(self):
        """Given a panel saved with a per-turn cap, when continued, then that cap becomes its idle window unless a new one is passed."""
        async def scenario(root):
            f = Fixture(root)
            self.assertEqual((await f.run())['outcome'], 'agreed')
            manifest = saved(root)
            manifest['limits']['turn_seconds'] = manifest['limits'].pop('idle_seconds')
            atomic_json(Path(root) / 'run' / 'manifest.json', manifest)
            panel = continue_panel(Path(root) / 'run', 'Question', {'fake': FakeAdapter()})
            self.assertEqual(panel.idle_seconds, 2)
            self.assertEqual((await panel.run())['outcome'], 'agreed')
            self.assertEqual(saved(root)['limits'].get('idle_seconds'), 2)
            self.assertNotIn('turn_seconds', saved(root)['limits'])
        self.run_scenario(scenario)

    def test_working_copies_survive_followup(self):
        """Given approved edits in isolated workspaces, when following up, then participants retain their workspaces and files while the caller checkout stays unchanged."""
        async def scenario(root):
            repo = repository(Path(root))
            f = TaskFixture(root, 'implementation', behavior=implement, repo=repo,
                            execution={'workspace': 'edit', 'checks': [[sys.executable, 'verify.py']]})
            first = await f.run()
            self.assertEqual(first['outcome'], 'agreed')
            directories = dict(f.panel.workspaces.directories)
            contents = {pid: (Path(cwd) / 'solution.py').read_bytes() for pid, cwd in directories.items()}
            adapter = FakeAdapter()
            panel = continue_panel(Path(root) / 'run', 'Explain the implemented change and retain it.', {'fake': adapter})
            second = await panel.run()
            self.assertEqual(second['outcome'], 'agreed', second['reason'])
            self.assertTrue(second['verification']['passed'])
            for p in adapter.inputs:
                self.assertEqual(p['working_directory'], directories[p['participant_id']])
            for pid, cwd in directories.items():
                self.assertEqual((Path(cwd) / 'solution.py').read_bytes(), contents[pid])
            self.assertEqual((repo / 'solution.py').read_text(), 'def value():\n    return 0\n')
            self.assertEqual(Path(first['artifacts']['patch']).read_bytes(), Path(second['artifacts']['patch']).read_bytes())
        self.run_scenario(scenario)

    def test_stop_prevents_dispatch_and_reset_starts_fresh(self):
        """Given an idle panel, when stopped for stop or solo, then continuation launches nobody; an explicit new panel has fresh sessions and preserves the old records."""
        async def scenario(root):
            f = Fixture(root)
            first = await f.run()
            report_bytes = Path(first['discussion_report']).read_bytes()
            first_sessions = {p['session_id'] for p in saved(root)['participants'].values()}
            stopped = stop_panel(Path(root) / 'run')
            self.assertEqual(stopped['conversation'], 'stopped')
            before = (Path(root) / 'run' / 'events.jsonl').read_bytes()
            self.assertEqual(stop_panel(Path(root) / 'run'), stopped)
            self.assertEqual((Path(root) / 'run' / 'events.jsonl').read_bytes(), before)
            adapter = FakeAdapter()
            with self.assertRaisesRegex(ValueError, 'stopped'):
                continue_panel(Path(root) / 'run', 'Another question', {'fake': adapter})
            self.assertEqual(adapter.inputs, [])
            fresh = Panel(preset('independent-discussion'), 'Explicit reset', f.roster, Path(root) / 'reset', {'fake': adapter})
            self.assertEqual((await fresh.run())['outcome'], 'agreed')
            self.assertTrue(first_sessions.isdisjoint({p['session_id'] for p in fresh.people.values()}))
            self.assertEqual(Path(first['discussion_report']).read_bytes(), report_bytes)
        self.run_scenario(scenario)

    def test_active_or_uncertain_panel_cannot_continue(self):
        """Given an active writer, unrecovered crash, or indeterminate invocation, when continuing, then reject before dispatch and preserve required participants and prior evidence."""
        async def scenario(root):
            f = Fixture(root)
            adapter = FakeAdapter()
            with self.assertRaisesRegex(ValueError, 'active writer'):
                continue_panel(Path(root) / 'run', 'Follow up', {'fake': adapter})
            f.panel.records.close()
            with self.assertRaisesRegex(ValueError, 'recover'):
                continue_panel(Path(root) / 'run', 'Follow up', {'fake': adapter})
            self.assertEqual(adapter.inputs, [])
        self.run_scenario(scenario)
        async def uncertain(root):
            f = Fixture(root)
            first = await f.run()
            before = Path(first['discussion_report']).read_bytes()
            adapter = FakeAdapter(lambda p: 'uncertain')
            panel = continue_panel(Path(root) / 'run', 'Possible effects with unknown completion', {'fake': adapter})
            self.assertEqual((await panel.run())['outcome'], 'incomplete')
            next_adapter = FakeAdapter()
            with self.assertRaisesRegex(ValueError, 'Indeterminate'):
                continue_panel(Path(root) / 'run', 'Try again', {'fake': next_adapter})
            self.assertEqual(next_adapter.inputs, [])
            self.assertEqual(saved(root)['required_approvers'], ['ada', 'bert', 'cy'])
            self.assertEqual(Path(first['discussion_report']).read_bytes(), before)
        self.run_scenario(uncertain)

    def test_resume_failure_does_not_replace_participant(self):
        """Given saved participants, when resume fails or returns a different session, then return incomplete without starting replacements or changing saved identities."""
        class WrongSession(FakeAdapter):
            def resume(self, session_id, input, settings):
                return self.launch(session_id + '-replacement', input, settings)
        for adapter in (FakeAdapter(lambda p: 'fail'), WrongSession()):
            async def scenario(root):
                f = Fixture(root)
                await f.run()
                sessions = {pid: p['session_id'] for pid, p in saved(root)['participants'].items()}
                panel = continue_panel(Path(root) / 'run', 'Follow up', {'fake': adapter})
                report = await panel.run()
                self.assertEqual(report['outcome'], 'incomplete')
                self.assertEqual(adapter.sessions, 0)
                self.assertEqual({pid: p['session_id'] for pid, p in saved(root)['participants'].items()}, sessions)
                self.assertEqual(report['required_approvers'], ['ada', 'bert', 'cy'])
            self.run_scenario(scenario)

    def test_recovery_only_reconciles_current_discussion(self):
        """Given a crash during a follow-up, when recovering repeatedly, then retain previous reports, reconcile only the current discussion once, and never reuse old approval."""
        async def scenario(root):
            f = Fixture(root)
            first = await f.run()
            first_bytes = Path(first['discussion_report']).read_bytes()
            adapter = FakeAdapter()
            panel = continue_panel(Path(root) / 'run', 'Follow up before crash', {'fake': adapter})
            original = panel.records.append
            def crash(kind, *args, **kwargs):
                if kind == 'message':
                    raise OSError('Crash after durable terminal before message')
                return original(kind, *args, **kwargs)
            panel.records.append = crash
            with self.assertRaises(StopRun):
                await panel.round('initial', panel.ids, 'Discuss follow-up', private=True)
            panel.records.close()
            before = len(adapter.inputs)
            recovered = recover_run(Path(root) / 'run', {'fake': adapter})
            self.assertEqual(recovered['outcome'], 'incomplete')
            self.assertEqual(recovered['discussion'], 2)
            self.assertIsNone(recovered['candidate'])
            self.assertEqual(recovered['reviews'], {})
            self.assertEqual(len(recovered['usage']), 3)
            self.assertEqual(recover_run(Path(root) / 'run', {'fake': adapter}), recovered)
            self.assertEqual(len(adapter.inputs), before)
            self.assertEqual(Path(first['discussion_report']).read_bytes(), first_bytes)
            resumed = continue_panel(Path(root) / 'run', 'Continue after reconciled crash', {'fake': adapter})
            self.assertEqual((await resumed.run())['outcome'], 'agreed')
        self.run_scenario(scenario)

    def test_legacy_completed_panel_continues_explicitly(self):
        """Given a completed version-3 panel, when explicitly continuing, then retain its sessions and original report while adding a new discussion."""
        async def scenario(root):
            f = Fixture(root)
            first = await f.run()
            manifest = saved(root)
            manifest['version'] = 3
            for key in ('discussion', 'discussion_start', 'conversation'):
                manifest.pop(key)
            atomic_json(Path(root) / 'run' / 'manifest.json', manifest)
            Path(first['discussion_report']).unlink()
            for key in ('discussion', 'conversation', 'discussion_report'):
                first.pop(key)
            atomic_json(Path(root) / 'run' / 'report.json', first)
            old_bytes = (Path(root) / 'run' / 'report.json').read_bytes()
            adapter = FakeAdapter()
            panel = continue_panel(Path(root) / 'run', 'Continue the old panel', {'fake': adapter})
            self.assertEqual((await panel.run())['outcome'], 'agreed')
            self.assertEqual(adapter.sessions, 0)
            self.assertEqual((Path(root) / 'run' / 'reports' / 'discussion-1.json').read_bytes(), old_bytes)
            self.assertEqual(saved(root)['version'], 4)
        self.run_scenario(scenario)

    def test_cli_reopen_requires_followup_and_preserves_sessions(self):
        """Given a panel run through the CLI, when continuing in another process and then stopping, then preserve sessions, deliver follow-up context, and reject later continuation without model calls."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plugin = root / 'adapter.py'
            plugin.write_text('import sys\nsys.path.insert(0, ' + repr(str(Path(__file__).resolve().parent)) + ')\nfrom fakes import FakeAdapter\ndef create_adapter():\n    return FakeAdapter()\n')
            roster = {'drafter': 'a', 'participants': [{'id': pid, 'role': 'Contributor', 'harness': 'fixture', 'settings': {'model': 'fixture'}} for pid in ('a', 'b', 'c')]}
            (root / 'roster.json').write_text(json.dumps(roster))
            (root / 'brief.md').write_text('Initial question')
            (root / 'followup.md').write_text('Keep the explanation generic.')
            base = [sys.executable, str(PACKAGE / 'scripts' / 'panel.py')]
            registration = ['--adapter', 'fixture=' + str(plugin)]
            def command(*args, expect=0):
                result = subprocess.run(base + list(args) + registration, capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, expect, result.stdout + result.stderr)
                return json.loads(result.stdout)
            first = command('independent-discussion', str(root / 'brief.md'), str(root / 'roster.json'), '--run-dir', str(root / 'run'))
            sessions = {pid: p['session_id'] for pid, p in saved(root)['participants'].items()}
            second = command('--continue', str(root / 'run'), '--follow-up', str(root / 'followup.md'))
            self.assertEqual(second['discussion'], 2)
            self.assertEqual({pid: p['session_id'] for pid, p in saved(root)['participants'].items()}, sessions)
            prompts = [p.read_text() for p in (root / 'run' / 'participants').glob('*/*/input.txt')]
            self.assertTrue(any('Keep the explanation generic.' in p and 'Initial question' in p for p in prompts))
            third = command('--continue', str(root / 'run'), '--follow-up', str(root / 'followup.md'), '--run-seconds', '20')
            self.assertEqual((third['discussion'], saved(root)['limits']['run_seconds']), (3, 20))
            fourth = command('--continue', str(root / 'run'), '--follow-up', str(root / 'followup.md'), '--unbounded')
            self.assertEqual((fourth['discussion'], saved(root)['limits']['run_seconds']), (4, None))
            fifth = command('--continue', str(root / 'run'), '--follow-up', str(root / 'followup.md'), '--run-seconds', '25')
            self.assertEqual((fifth['discussion'], saved(root)['limits']['run_seconds']), (5, 25))
            self.assertIn('unbounded', command('--continue', str(root / 'run'), '--follow-up', str(root / 'followup.md'), '--unbounded', '--run-seconds', '9', expect=2)['error'])
            failed = command('--continue', str(root / 'run'), '--follow-up', str(root / 'followup.md'), '--run-dir', str(root / 'replacement'), expect=2)
            self.assertIn('retain', failed['error'])
            self.assertIn('limits', command('--recover', str(root / 'run'), '--run-seconds', '20', expect=2)['error'])
            self.assertEqual(command('--stop', str(root / 'run'))['conversation'], 'stopped')
            events = (root / 'run' / 'events.jsonl').read_bytes()
            command('--continue', str(root / 'run'), '--follow-up', str(root / 'followup.md'), expect=2)
            self.assertEqual((root / 'run' / 'events.jsonl').read_bytes(), events)
            self.assertTrue(Path(first['candidate']).exists())
            self.assertIn('follow-up', command('--reopen', str(root / 'run'), expect=2)['error'])
            self.assertIn('retain', command('--reopen', str(root / 'run'), '--follow-up', str(root / 'followup.md'),
                                          '--run-dir', str(root / 'replacement'), expect=2)['error'])
            reopened = command('--reopen', str(root / 'run'), '--follow-up', str(root / 'followup.md'), '--run-seconds', '40')
            self.assertEqual((reopened['discussion'], reopened['conversation']), (6, 'active'))
            self.assertEqual(saved(root)['limits']['run_seconds'], 40)
            self.assertEqual({pid: p['session_id'] for pid, p in saved(root)['participants'].items()}, sessions)
            self.assertEqual(command('--continue', str(root / 'run'), '--follow-up', str(root / 'followup.md'))['discussion'], 7)
