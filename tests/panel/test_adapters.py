"""Panel subprocess bridge, lifecycle, recovery, and progress acceptance tests."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'panel' / 'scripts'))
from adapters import production_adapters
from adapters.base import atomic_json
from adapters.spawn import SpawnAgentAdapter, _VERIFIED_RUNNERS, find_spawn_agent_runner
import progress
from records import Records

PACKAGE = Path(__file__).resolve().parents[2] / 'panel'
EXECUTABLE = str(Path(__file__).resolve().with_name('harness_fixture.py'))


def settings(root, attempt='turn', harness=None):
    value = {'model': 'fixture', 'effort': 'high', 'cwd': root,
             'attempt_dir': str(Path(root) / attempt), 'executable': EXECUTABLE}
    if harness == 'cursor':
        del value['effort']  # Cursor takes effort in the model ID
    return value


class AdapterBehavior(unittest.TestCase):
    def run_scenario(self, scenario):
        with tempfile.TemporaryDirectory() as root:
            asyncio.run(scenario(root))

    def test_missing_session_is_distinct_from_other_failures(self):
        """Given a failed native resume, when its diagnostic identifies the requested session as missing, then report session_unavailable; other errors and successful content must not trigger replacement."""
        async def scenario(root):
            for name, adapter in production_adapters().items():
                detected = name != 'cursor'
                for message, expected in [('RESUME_MISSING', 'session_unavailable' if detected else 'failed'),
                                          ('RESUME_WRONG_ID', 'failed'), ('RESUME_TRANSIENT', 'failed'),
                                          ('RESUME_BLOCKED', 'blocked'), ('RESUME_WITH_ACTIVITY', 'failed')]:
                    result = await adapter.resume('known-session', message, settings(root, name + message, name)).completion
                    self.assertEqual(result.outcome, expected, result.error)
                    self.assertEqual(result.session_id, 'known-session')
                    self.assertEqual(adapter.recover(Path(root) / (name + message)).outcome, expected)
                diagnostic = ('No conversation found with session ID: known-session' if name == 'claude' else
                              'error: conversation "known-session" not found' if name == 'antigravity' else
                              'Error: no rollout found for thread id known-session')
                result = await adapter.resume('known-session', diagnostic, settings(root, name + '-success', name)).completion
                self.assertEqual(result.outcome, 'completed', 'Success text is not a resume diagnostic')
        self.run_scenario(scenario)

    def test_schema_enforced_envelope_and_codex_data_conversion(self):
        """Given a phase schema with an open data object, when dispatched through the bridge, then Claude receives it intact, Codex receives a strict copy with data as a string, and Codex output decodes data back into a JSON object."""
        schema = {'type': 'object', 'properties': {'participant_id': {'type': 'string', 'enum': ['a']}, 'kind': {'type': 'string', 'enum': ['contribution']}, 'text': {'type': 'string'}, 'messages': {'type': 'array'}, 'data': {'type': 'object'}},
                  'required': ['participant_id', 'kind', 'text', 'messages', 'data'], 'additionalProperties': False}
        panel_prompt = 'PANEL_INPUT\n' + json.dumps({'participant_id': 'a', 'phase': 'initial', 'roster': [{'id': 'a'}]})

        async def scenario(root):
            adapters = production_adapters()
            claude_dir = Path(root, 'claude')
            r_claude = await adapters['claude'].start(panel_prompt, dict(settings(root, 'claude', 'claude'), schema=schema)).completion
            self.assertEqual(r_claude.outcome, 'completed', r_claude.error)
            c_argv = json.loads((claude_dir / 'command.json').read_text())['argv']
            self.assertEqual(json.loads(c_argv[c_argv.index('--json-schema') + 1]), schema)

            codex_dir = Path(root, 'codex')
            r_codex = await adapters['codex'].start(panel_prompt, dict(settings(root, 'codex', 'codex'), schema=schema)).completion
            self.assertEqual(r_codex.outcome, 'completed', r_codex.error)
            x_argv = json.loads((codex_dir / 'command.json').read_text())['argv']
            written = json.loads(Path(x_argv[x_argv.index('--output-schema') + 1]).read_text())
            self.assertEqual(written['properties']['data']['type'], 'string')
            self.assertEqual(written['required'], schema['required'])
            self.assertEqual(schema['properties']['data'], {'type': 'object'}, "the caller's schema is not mutated")

            # Verify decoding of Codex's string-encoded data field (valid and invalid).
            decoded = adapters['codex']._to_terminal({
                'protocol_version': 1, 'harness': 'codex', 'outcome': 'completed', 'session_id': 's', 'exit_status': 0,
                'text': '{"text": "ok", "data": "{\\"k\\": 1}"}', 'error': '', 'usage': {},
                'structured_output': {'text': 'ok', 'data': '{"k": 1}'},
            })
            self.assertEqual((decoded.outcome, decoded.block['data']), ('completed', {'k': 1}))
            bad = adapters['codex']._to_terminal({
                'protocol_version': 1, 'harness': 'codex', 'outcome': 'completed', 'session_id': 's', 'exit_status': 0,
                'text': '{"text": "ok", "data": "not json"}', 'error': '', 'usage': {},
                'structured_output': {'text': 'ok', 'data': 'not json'},
            })
            self.assertNotEqual(bad.outcome, 'completed')
        self.run_scenario(scenario)

    def test_subprocess_start_resume(self):
        """Given executable harness fixtures, when started and resumed, then return immediate handles, capture outputs and reuse each distinct session."""
        async def scenario(root):
            for name, adapter in production_adapters().items():
                first = adapter.start('remember marker', settings(root, name + '-first', name))
                self.assertIsNotNone(first.completion)
                self.assertFalse(first.completion.done())
                result = await asyncio.wait_for(first.completion, 5)
                self.assertEqual(result.outcome, 'completed', result.error)
                resumed = adapter.resume(result.session_id, 'repeat marker', settings(root, name + '-resume', name))
                response = await asyncio.wait_for(resumed.completion, 5)
                self.assertEqual(response.outcome, 'completed', response.error)
                self.assertEqual(result.session_id, response.session_id)
                self.assertEqual(response.block, {'text': 'repeat marker'})
                self.assertTrue(Path(root, name + '-resume', 'stdout').is_file())
                command = json.loads(Path(root, name + '-resume', 'command.json').read_text())
                self.assertEqual(command['cwd'], root)
        self.run_scenario(scenario)

    def test_claude_reports_pending_subagent(self):
        """Given a Claude stream, when the participant has launched a subagent whose result has not returned, then delegated work is pending until the result arrives."""
        call = {'type': 'assistant', 'parent_tool_use_id': None, 'message': {'content': [{'type': 'tool_use', 'id': 'toolu_1', 'name': 'Agent'}]}}
        child = {'type': 'assistant', 'parent_tool_use_id': 'toolu_1', 'message': {'content': [{'type': 'tool_use', 'id': 'toolu_2', 'name': 'Read'}]}}
        child_result = {'type': 'user', 'parent_tool_use_id': 'toolu_1', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_2'}]}}
        result = {'type': 'user', 'parent_tool_use_id': None, 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_1'}]}}
        with tempfile.TemporaryDirectory() as root:
            adapter, stdout = production_adapters()['claude'], Path(root, 'stdout')
            self.assertFalse(adapter.delegated_work_pending(root))
            for events, pending in (([call], True), ([call, child, child_result], True), ([call, child, child_result, result], False)):
                stdout.write_text(''.join(json.dumps(e) + '\n' for e in events))
                self.assertEqual(adapter.delegated_work_pending(root), pending)

    def test_invalid_cache_ttl_is_rejected(self):
        """Given a cache lifetime Claude Code does not accept, when the roster is validated, then the panel refuses to start."""
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from engine import validate_roster
        adapters = production_adapters()
        preset = json.loads((PACKAGE / 'presets' / 'independent-discussion.json').read_text())
        roster = {'drafter': 'a', 'participants': [{'id': 'a', 'role': 'member', 'harness': 'claude',
                                                    'settings': {'model': 'm', 'prompt_cache_ttl': '2h'}}]}
        with self.assertRaisesRegex(ValueError, 'prompt_cache_ttl'):
            validate_roster(roster, adapters, preset)
        roster['participants'][0]['settings']['prompt_cache_ttl'] = '1h'
        validate_roster(roster, adapters, preset)

    def test_process_group_cancel(self):
        """Given a running process with a child, when cancelled, then stop the wrapper, harness, and descendant before confirming inactive."""
        async def scenario(root):
            adapter = production_adapters()['codex']
            handle = adapter.start('WAIT_WITH_CHILD', settings(root))
            stdout = Path(root, 'turn', 'stdout')
            limit = time.monotonic() + 5
            while not stdout.exists() or not stdout.read_text().strip():
                self.assertLess(time.monotonic(), limit)
                await asyncio.sleep(0.01)
            pids = json.loads(stdout.read_text())
            self.assertTrue(await adapter.cancel(handle))
            self.assertTrue(handle.completion.done())
            self.assertIsNotNone(handle.process.returncode)
            for pid in pids.values():
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)
        self.run_scenario(scenario)

    def test_cancel_before_launch(self):
        """Given a handle whose process has not started, when immediately cancelled, then no child can escape the cancellation."""
        async def scenario(root):
            adapter = production_adapters()['claude']
            handle = adapter.start('must not escape cancellation', settings(root))
            self.assertTrue(await adapter.cancel(handle))
            self.assertTrue(handle.completion.done())
            self.assertIsNone(handle.process)
            self.assertNotEqual(handle.completion.result().outcome, 'completed')
        self.run_scenario(scenario)

    def test_recover_raw_output_and_legacy_terminal(self):
        """Given persisted raw output and confirmed exit without normalized output, when recovered, then accept the valid terminal without execution; legacy Terminal JSON also recovers."""
        async def scenario(root):
            adapter = production_adapters()['codex']
            result = await adapter.start('persisted result', settings(root)).completion
            Path(root, 'turn', 'terminal.json').unlink()
            recovered = adapter.recover(Path(root) / 'turn')
            self.assertEqual(recovered.outcome, 'completed')
            self.assertEqual(recovered.session_id, result.session_id)
            self.assertEqual(recovered.block, {'text': 'persisted result'})
            Path(root, 'turn', 'exit.json').unlink()
            self.assertEqual(adapter.recover(Path(root) / 'turn').outcome, 'indeterminate')

            # Legacy v3/v4 Terminal format (raw_text + block, no protocol_version)
            legacy = Path(root, 'legacy')
            legacy.mkdir()
            atomic_json(legacy / 'terminal.json', {
                'session_id': 'old-sid', 'raw_text': '{"text": "old"}',
                'block': {'text': 'old'}, 'exit_status': 0, 'usage': {'in': 1}, 'outcome': 'completed', 'error': '',
            })
            old = adapter.recover(legacy)
            self.assertEqual((old.outcome, old.session_id, old.block), ('completed', 'old-sid', {'text': 'old'}))
        self.run_scenario(scenario)

    def test_confirmed_model_and_permission_notices_reach_the_terminal(self):
        """Given a result envelope with a confirmed model and permission notices, completed or blocked, when read, then both are kept with a blocked reply; an envelope without them still loads and a mistyped one is indeterminate."""
        adapter = production_adapters()['claude']
        envelope = {'protocol_version': 1, 'harness': 'claude', 'outcome': 'completed', 'session_id': 's', 'exit_status': 0,
                    'text': '{"text":"ok"}', 'structured_output': {'text': 'ok'}, 'error': '', 'usage': {}}
        old = adapter._to_terminal(envelope)
        self.assertEqual((old.outcome, old.model, old.permission_notices), ('completed', None, []))
        reported = {'model': 'claude-opus-5-6', 'permission_notices': ['Read: denied']}
        for outcome in ('completed', 'blocked'):
            terminal = adapter._to_terminal(dict(envelope, outcome=outcome, **reported))
            self.assertEqual((terminal.outcome, terminal.model, terminal.permission_notices, terminal.block),
                             (outcome, 'claude-opus-5-6', ['Read: denied'], {'text': 'ok'}))
        for wrong in ({'model': 5}, {'permission_notices': 'Read'}, {'permission_notices': [5]}):
            self.assertEqual(adapter._to_terminal(dict(envelope, **wrong)).outcome, 'indeterminate')

    def test_wrapper_crash_or_malformed_output_is_indeterminate(self):
        """Given a broken wrapper script or invalid result envelope, when invoked, then report indeterminate so engine never retries blindly."""
        adapter = production_adapters()['claude']
        for bad_envelope in (
            {},
            {'protocol_version': True, 'harness': 'claude', 'outcome': 'completed', 'session_id': 's', 'exit_status': 0, 'text': '{"text":"ok"}', 'structured_output': {'text': 'ok'}, 'error': '', 'usage': {}},
            {'protocol_version': 2, 'harness': 'claude', 'outcome': 'completed', 'session_id': 's', 'exit_status': 0, 'text': '{"text":"ok"}', 'structured_output': {'text': 'ok'}, 'error': '', 'usage': {}},
            {'protocol_version': 1, 'harness': 'codex', 'outcome': 'completed', 'session_id': 's', 'exit_status': 0, 'text': '{"text":"ok"}', 'structured_output': {'text': 'ok'}, 'error': '', 'usage': {}},
            {'protocol_version': 1, 'harness': 'claude', 'outcome': 'completed', 'session_id': 's', 'exit_status': 1, 'text': '{"text":"ok"}', 'structured_output': {'text': 'ok'}, 'error': '', 'usage': {}},
            {'protocol_version': 1, 'harness': 'claude', 'outcome': 'completed', 'session_id': None, 'exit_status': 0, 'text': '{"text":"ok"}', 'structured_output': {'text': 'ok'}, 'error': '', 'usage': {}},
            {'protocol_version': 1, 'harness': 'claude', 'outcome': 'completed', 'session_id': 's', 'exit_status': 0, 'text': '', 'structured_output': None, 'error': '', 'usage': {}},
            {'protocol_version': 1, 'harness': 'claude', 'outcome': 'completed', 'session_id': 's', 'exit_status': 0, 'text': '{"text":"ok"}', 'error': '', 'usage': {}},
            {'protocol_version': 1, 'harness': 'claude', 'outcome': 'completed', 'session_id': 's', 'exit_status': 0, 'text': '{"text":"ok"}', 'structured_output': {'text': 'ok'}, 'error': '', 'usage': {}, 'confirmed_inactive': False},
        ):
            self.assertEqual(adapter._to_terminal(bad_envelope).outcome, 'indeterminate', bad_envelope)

        async def scenario(root):
            for body in ('print("not-valid-json")\nsys.exit(1)\n', 'print("{}")\nsys.exit(0)\n'):
                fake_skill = Path(root, f'fake-spawn-{abs(hash(body))}')
                (fake_skill / 'scripts').mkdir(parents=True)
                runner = fake_skill / 'scripts' / 'run.py'
                runner.write_text(
                    'import json, sys\n'
                    'if "--protocol-version" in sys.argv:\n'
                    '    print(json.dumps({"protocol_version": 1, "harnesses": ["claude"]}))\n'
                    '    sys.exit(0)\n'
                    + body
                )
                _VERIFIED_RUNNERS.pop(str(runner), None)
                broken = SpawnAgentAdapter('claude', spawn_agent_dir=str(fake_skill))
                result = await broken.start('hi', settings(root, f'broken-{abs(hash(body))}', 'claude')).completion
                self.assertEqual(result.outcome, 'indeterminate')
        self.run_scenario(scenario)

    def test_bridge_cleans_up_surviving_descendant_and_preserves_quota_evidence(self):
        """Given a harness that leaves a child process behind on exit 0, the bridge cleans it up; quota_exhausted evidence is preserved and not auto-retried."""
        async def scenario(root):
            pid_file = Path(root, 'bg.pid')
            spawner = Path(root, 'bg.py')
            spawner.write_text(
                '#!/usr/bin/env python3\n'
                'import json, subprocess, sys\n'
                'if sys.argv[1:4] == ["mcp", "list", "--json"]:\n'
                '    print("[]"); sys.exit(0)\n'
                'child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])\n'
                f'open({str(pid_file)!r}, "w").write(str(child.pid))\n'
                'print(json.dumps({"type": "thread.started", "thread_id": "s-bg"}))\n'
                'print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps({"text": "ok"})}}))\n'
                'print(json.dumps({"type": "turn.completed", "usage": {}}))\n'
            )
            spawner.chmod(0o755)
            adapter = production_adapters()['codex']
            res = await adapter.start('hi', dict(settings(root, 'bg', 'codex'), executable=str(spawner))).completion
            self.assertEqual(res.outcome, 'completed', res.error)
            self.assertTrue(res.confirmed_inactive)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(pid_file.read_text()), 0)

            quota = adapter._to_terminal({
                'protocol_version': 1, 'harness': 'codex', 'outcome': 'failed', 'session_id': 's1', 'exit_status': 1,
                'text': '', 'structured_output': None, 'usage': {}, 'error': 'Usage limit reached',
                'error_kind': 'quota_exhausted', 'had_activity': False, 'confirmed_inactive': True,
            })
            self.assertEqual((quota.outcome, quota.error_kind, quota.had_activity), ('failed', 'quota_exhausted', False))

            # Simulated supervisor cleanup failure persists indeterminate so recovery cannot upgrade it to completed.
            fail_dir = Path(root, 'cleanup-fail')
            async def stuck_term(_handle):
                return False
            with patch('adapters.spawn._group_is_dead', return_value=False), patch.object(adapter, '_terminate', side_effect=stuck_term):
                failed = await adapter.start('hi', dict(settings(root, 'cleanup-fail', 'codex'))).completion
            self.assertEqual(failed.outcome, 'indeterminate')
            self.assertIs(failed.confirmed_inactive, False)
            self.assertEqual(adapter.recover(fail_dir).outcome, 'indeterminate')
        self.run_scenario(scenario)

    def test_large_output_drains_without_deadlock(self):
        """Given an invocation returning output well above typical 64KB pipe buffers, when invoked across the bridge, then it completes cleanly."""
        async def scenario(root):
            big_text = 'x' * 160_000
            adapter = production_adapters()['claude']
            result = await asyncio.wait_for(adapter.start(big_text, settings(root, 'big', 'claude')).completion, 10)
            self.assertEqual(result.outcome, 'completed', result.error)
            self.assertEqual(result.block, {'text': big_text})
        self.run_scenario(scenario)

    def test_spawn_agent_discovery_incompatibility_and_stop_independence(self):
        """Invalid explicit overrides fail immediately without fallback; incompatible protocols fail fast; --stop needs no spawn-agent."""
        with tempfile.TemporaryDirectory() as root:
            missing = Path(root, 'does-not-exist')
            with self.assertRaisesRegex(ValueError, 'spawn-agent runner not found'):
                find_spawn_agent_runner(str(missing))
            with patch.dict(os.environ, {'SPAWN_AGENT_DIR': str(missing)}):
                with self.assertRaisesRegex(ValueError, 'SPAWN_AGENT_DIR'):
                    find_spawn_agent_runner()

            bad_skill = Path(root, 'bad-proto')
            (bad_skill / 'scripts').mkdir(parents=True)
            bad_runner = bad_skill / 'scripts' / 'run.py'
            bad_runner.write_text('import json; print(json.dumps({"protocol_version": 99, "harnesses": ["claude"]}))\n')
            _VERIFIED_RUNNERS.pop(str(bad_runner), None)
            with self.assertRaisesRegex(ValueError, 'protocol version'):
                find_spawn_agent_runner(str(bad_skill), harness='claude')

            # Create a completed panel, then verify --stop succeeds even with SPAWN_AGENT_DIR invalid,
            # while --reopen fails preflight BEFORE mutating manifest.json.
            Path(root, 'brief.md').write_text('Design')
            Path(root, 'followup.md').write_text('Follow up')
            roster = {'drafter': 'a', 'leader': 'a', 'participants':
                      [{'id': pid, 'role': 'member', 'harness': harness, 'settings': {'model': 'fixture', 'executable': EXECUTABLE}}
                       for pid, harness in [('a', 'claude'), ('b', 'codex')]]}
            atomic_json(Path(root, 'roster.json'), roster)
            run_dir = Path(root, 'run')
            panel_cmd = [sys.executable, str(PACKAGE / 'scripts' / 'panel.py')]
            first = subprocess.run(panel_cmd + ['leader-members', str(Path(root, 'brief.md')), str(Path(root, 'roster.json')), '--run-dir', str(run_dir)],
                                   text=True, capture_output=True, timeout=20)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            env_bad = dict(os.environ, SPAWN_AGENT_DIR=str(missing))
            stopped = subprocess.run(panel_cmd + ['--stop', str(run_dir)], text=True, capture_output=True, timeout=10, env=env_bad)
            self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
            before_manifest = (run_dir / 'manifest.json').read_bytes()
            reopened = subprocess.run(panel_cmd + ['--reopen', str(run_dir), '--follow-up', str(Path(root, 'followup.md'))],
                                      text=True, capture_output=True, timeout=10, env=env_bad)
            self.assertEqual(reopened.returncode, 2)
            self.assertEqual((run_dir / 'manifest.json').read_bytes(), before_manifest, 'preflight failure must not mutate manifest')

    def test_progress_cursor_and_antigravity_rendering(self):
        encoded = lambda e: json.dumps(e)
        thinking = []
        msg = lambda text: {'type': 'assistant', 'session_id': 's1', 'message': {'content': [{'type': 'text', 'text': text}]}}
        tool = {'type': 'tool_call', 'subtype': 'completed', 'session_id': 's1', 'tool_call': {'readToolCall': {'args': {}, 'result': {'success': {}}}}}
        shown_cursor = [found for line in (
            encoded({'type': 'thinking', 'subtype': 'delta', 'text': 'Weighing '}),
            encoded({'type': 'thinking', 'subtype': 'delta', 'text': 'it'}),
            encoded({'type': 'thinking', 'subtype': 'completed'}),
            encoded(msg('I will read it.')),
            encoded(tool),
            encoded(msg('{"text":"ok"}')),
        ) for found in progress.render(line, thinking)]
        self.assertEqual(shown_cursor, [('reasoning', 'Weighing it'), ('message', 'I will read it.'), ('message', 'ok')])

        response = []
        shown_agy = [found for line in (
            encoded({'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'state': 'ACTIVE', 'text_delta': '{"text": '}}),
            encoded({'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'state': 'DONE', 'text_delta': '"ok"}\n'}}),
        ) for found in progress.render(line, [], response)]
        self.assertEqual(shown_agy, [('message', 'ok')])

    def test_cli(self):
        """Given a disposable three-member roster using executable fixtures, when invoked through the CLI, then all presets print artifact paths and correct exit codes."""
        for name in ('independent-discussion', 'leader-members', 'flat-peers'):
            with tempfile.TemporaryDirectory() as root:
                source = Path(root, 'source')
                source.mkdir()
                Path(source, 'evidence.txt').write_text('Task evidence')
                Path(root, 'brief.md').write_text('Design a panel')
                roster = {'source': 'source', 'drafter': 'a', 'leader': 'a', 'participants':
                          [{'id': pid, 'role': 'designer', 'harness': harness, 'settings': {'model': 'fixture', 'executable': EXECUTABLE}}
                           for pid, harness in [('a', 'claude'), ('b', 'codex'), ('c', 'codex')]]}
                atomic_json(Path(root, 'roster.json'), roster)
                command = [sys.executable, str(PACKAGE / 'scripts' / 'panel.py'), name,
                           str(Path(root, 'brief.md')), str(Path(root, 'roster.json')), '--run-dir', str(Path(root, 'run'))]
                proc = subprocess.run(command, text=True, capture_output=True, timeout=20)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                report = json.loads(proc.stdout)
                self.assertEqual(report['outcome'], 'agreed')
                self.assertTrue(Path(report['candidate']).is_file())
                self.assertTrue(Path(report['report']).is_file())
                self.assertEqual(len(report['reviews']), 3)

    def test_progress_reasoning_and_messages(self):
        """Given a completed run with both harnesses, when progress is printed, then each turn's reasoning and unwrapped messages appear in turn order and tool activity does not."""
        with tempfile.TemporaryDirectory() as root:
            Path(root, 'brief.md').write_text('Design a panel')
            roster = {'drafter': 'a', 'leader': 'a', 'participants':
                      [{'id': pid, 'role': 'member', 'harness': harness, 'settings': {'model': 'fixture', 'executable': EXECUTABLE}}
                       for pid, harness in [('a', 'claude'), ('b', 'codex')]]}
            atomic_json(Path(root, 'roster.json'), roster)
            run = subprocess.run([sys.executable, str(PACKAGE / 'scripts' / 'panel.py'), 'leader-members', str(Path(root, 'brief.md')),
                                  str(Path(root, 'roster.json')), '--run-dir', str(Path(root, 'run'))], text=True, capture_output=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            shown = subprocess.run([sys.executable, str(PACKAGE / 'scripts' / 'progress.py'), str(Path(root, 'run'))],
                                   text=True, capture_output=True, timeout=15)
            self.assertEqual(shown.returncode, 0, shown.stderr)
            self.assertIn('[a t1-1 reasoning]\nWeighing the brief\n', shown.stdout)
            self.assertIn('[a t1-1 message]\nBounded design proposal\n', shown.stdout)
            self.assertIn('[b t3-1 reasoning]\nWeighing the brief\n', shown.stdout)
            self.assertIn('[b t3-1 message]\nBounded design proposal\n', shown.stdout)
            self.assertRegex(shown.stdout, r'\[a t5-1 message\]\napprove b1-r1 [0-9a-f]{64}\n- All criteria addressed\n')
            self.assertNotIn('tool_use', shown.stdout)
            self.assertNotIn('command_execution', shown.stdout)
            self.assertNotIn('{"', shown.stdout)
            turns = [int(line.split()[1][1:].split('-')[0]) for line in shown.stdout.splitlines() if line.startswith('[')]
            self.assertEqual(turns, sorted(turns))

    def test_progress_current_discussion(self):
        """Given a continued run, when progress is printed, then only turns dispatched in the current discussion appear by default, every discussion appears with --all, headers carry the attempt, and a rendered review keeps its revision and content hash."""
        with tempfile.TemporaryDirectory() as root:
            Path(root, 'brief.md').write_text('Design a panel')
            Path(root, 'followup.md').write_text('Refine it')
            roster = {'drafter': 'a', 'leader': 'a', 'participants':
                      [{'id': pid, 'role': 'member', 'harness': harness, 'settings': {'model': 'fixture', 'executable': EXECUTABLE}}
                       for pid, harness in [('a', 'claude'), ('b', 'codex')]]}
            atomic_json(Path(root, 'roster.json'), roster)
            panel = [sys.executable, str(PACKAGE / 'scripts' / 'panel.py')]
            first = subprocess.run(panel + ['leader-members', str(Path(root, 'brief.md')), str(Path(root, 'roster.json')), '--run-dir', str(Path(root, 'run'))],
                                   text=True, capture_output=True, timeout=20)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            second = subprocess.run(panel + ['--continue', str(Path(root, 'run')), '--follow-up', str(Path(root, 'followup.md'))],
                                    text=True, capture_output=True, timeout=20)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            prog = [sys.executable, str(PACKAGE / 'scripts' / 'progress.py'), str(Path(root, 'run'))]
            current = subprocess.run(prog, text=True, capture_output=True, timeout=15).stdout
            self.assertNotIn('[a t1-1', current, 'the first discussion is not replayed')
            self.assertIn('[a t7-1 message]\n', current)
            self.assertRegex(current, r'approve b2-r1 [0-9a-f]{64}\n')
            everything = subprocess.run(prog + ['--all'], text=True, capture_output=True, timeout=15).stdout
            self.assertIn('[a t1-1 message]\n', everything)
            self.assertIn('[a t7-1 message]\n', everything)

    def test_progress_follow_exits_on_finished_run(self):
        """Given a run that finished before the follower attached, when followed, then it prints what exists and exits instead of waiting."""
        with tempfile.TemporaryDirectory() as root:
            attempt = Path(root, 'run', 'participants', 'a', 't1-1')
            attempt.mkdir(parents=True)
            (attempt / 'stdout').write_text(json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'done'}}) + '\n')
            atomic_json(Path(root, 'run', 'manifest.json'), {'status': 'agreed'})
            shown = subprocess.run([sys.executable, str(PACKAGE / 'scripts' / 'progress.py'), str(Path(root, 'run')), '--follow'],
                                   text=True, capture_output=True, timeout=5)
            self.assertEqual((shown.returncode, shown.stdout), (0, '[a t1-1 message]\ndone\n\n'))

    def test_progress_follow(self):
        """Given a live run, when followed, then complete lines print as they land, a torn line waits, and the follower exits once the report is written."""
        with tempfile.TemporaryDirectory() as root:
            attempt = Path(root, 'run', 'participants', 'a', 't1-1')
            attempt.mkdir(parents=True)
            stdout = attempt / 'stdout'
            event = lambda kind, text: json.dumps({'type': 'item.completed', 'item': {'type': kind, 'text': text}})
            stdout.write_text(event('reasoning', 'first') + '\n' + event('agent_message', 'torn'))
            atomic_json(Path(root, 'run', 'manifest.json'), {'status': 'running'})
            follower = subprocess.Popen([sys.executable, str(PACKAGE / 'scripts' / 'progress.py'), str(Path(root, 'run')), '--follow'],
                                        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                time.sleep(1)
                self.assertIsNone(follower.poll())
                with stdout.open('a') as handle:
                    handle.write('\n' + event('agent_message', '{"text": "second"}') + '\n')
                time.sleep(1)
                atomic_json(Path(root, 'run', 'manifest.json'), {'status': 'agreed'})
                out, err = follower.communicate(timeout=5)
            finally:
                follower.kill()
            self.assertEqual(follower.returncode, 0, err)
            self.assertEqual(out, '[a t1-1 reasoning]\nfirst\n\n[a t1-1 message]\ntorn\n\n[a t1-1 message]\nsecond\n\n')

    def test_single_writer(self):
        """Given an active runner, when another writer attempts recovery, then reject it without changing authoritative records."""
        with tempfile.TemporaryDirectory() as root:
            records = Records(Path(root) / 'run')
            records.append('run_start', 'setup')
            before = records.log.read_bytes()
            with self.assertRaisesRegex(ValueError, 'active writer'):
                Records(records.root, existing=True)
            self.assertEqual(records.log.read_bytes(), before)
            records.close()
