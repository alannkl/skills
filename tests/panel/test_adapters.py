"""Adapter acceptance scenarios, fixed before subprocess fixtures."""
import unittest
import asyncio
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'panel' / 'scripts'))
from adapters import production_adapters
from adapters.base import atomic_json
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
    def test_missing_session_is_distinct_from_other_failures(self):
        """Given a failed native resume, when its diagnostic identifies the requested session as missing, then report session_unavailable; other errors and successful content must not trigger replacement."""
        async def scenario(root):
            for name, adapter in production_adapters().items():
                # Cursor emits no missing-session diagnostic, so a missing session stays a plain failure.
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

    def run_scenario(self, scenario):
        with tempfile.TemporaryDirectory() as root:
            asyncio.run(scenario(root))

    def test_terminal_validation(self):
        """Given valid and malformed native output, when normalized, then only a terminal success with structured JSON is completed."""

        adapters = production_adapters()
        valid_claude = {'type': 'result', 'subtype': 'success', 'session_id': 's1', 'is_error': False,
                        'result': '{"text":"ok"}', 'usage': {'input_tokens': 2}}
        valid_codex = [{'type': 'thread.started', 'thread_id': 's1'},
                       {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '{"text":"ok"}'}},
                       {'type': 'turn.completed', 'usage': {'input_tokens': 2}}]
        encoded = lambda events: '\n'.join(json.dumps(e) for e in events)
        self.assertEqual(adapters['claude'].parse(json.dumps(valid_claude), 0, 's1').outcome, 'completed')
        streamed = [{'type': 'system', 'subtype': 'init'}, {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'draft'}]}}, valid_claude]
        self.assertEqual(adapters['claude'].parse(encoded(streamed), 0, 's1').outcome, 'completed')
        flushed = dict(valid_claude, result='')
        self.assertEqual(adapters['claude'].parse(encoded([flushed] + streamed), 0, 's1').outcome, 'completed', 'the last result event is terminal')
        self.assertNotEqual(adapters['claude'].parse(encoded(streamed + [flushed]), 0, 's1').outcome, 'completed')
        self.assertNotEqual(adapters['claude'].parse(encoded(streamed[:-1]), 0, 's1').outcome, 'completed')
        self.assertEqual(adapters['codex'].parse(encoded(valid_codex), 0, None).outcome, 'completed')
        for adapter in adapters.values():
            for raw in ('not-json', '[]', '{}', 'null'):
                self.assertNotEqual(adapter.parse(raw, 0, 's1').outcome, 'completed')
        for change in ({'subtype': 'error_max_turns'}, {'is_error': True}, {'session_id': 's2'}, {'result': 'prose'}, {'permission_denials': [{'tool_name': 'Read'}]}):
            result = adapters['claude'].parse(json.dumps(dict(valid_claude, **change)), 0, 's1')
            self.assertNotEqual(result.outcome, 'completed')
            if 'permission_denials' in change:
                self.assertEqual(result.outcome, 'blocked')
        for events in (valid_codex[:-1], valid_codex + [{'type': 'error'}], valid_codex + [valid_codex[-1]],
                       valid_codex + [{'type': 'turn.failed'}]):
            self.assertNotEqual(adapters['codex'].parse(encoded(events), 0, 's1').outcome, 'completed')
        self.assertNotEqual(adapters['codex'].parse(encoded(valid_codex), 9, 's1').outcome, 'completed')
        self.assertNotEqual(adapters['codex'].parse(encoded(valid_codex), 0, 'different').outcome, 'completed')


    def test_explicit_resume_settings(self):
        """Given a recorded session and settings, when resumed, then model, effort, cwd and permissions persist without start-only flags or credential changes."""

        for name, adapter in production_adapters().items():
            first, session = adapter.command(None, settings('/tmp', harness=name))
            resumed, _ = adapter.command(session or 'known-session', settings('/tmp', harness=name))
            self.assertEqual(first[first.index('--model') + 1], 'fixture')
            self.assertEqual(resumed[resumed.index('--model') + 1], 'fixture')
            self.assertFalse(any('bypass' in x for x in first + resumed))
            if name == 'codex':
                self.assertIn('--cd', first)
                self.assertNotIn('--cd', resumed)
                self.assertNotIn('--sandbox', resumed)
                self.assertIn('sandbox_mode="read-only"', resumed)
                self.assertIn('model_reasoning_effort="high"', resumed)
                self.assertIn('approval_policy="never"', resumed)
                self.assertEqual(resumed[-2], 'known-session')
            elif name == 'antigravity':
                self.assertEqual(resumed[resumed.index('--conversation') + 1], 'known-session')
                self.assertEqual(resumed[resumed.index('--input-format') + 1], 'text')
                self.assertEqual(resumed[resumed.index('--effort') + 1], 'high')
                self.assertNotIn('--mode', resumed)
                self.assertNotIn('--dangerously-skip-permissions', resumed)
                perms = json.loads(resumed[resumed.index('--settings') + 1])['permissions']
                self.assertIn('write_file(*)', perms['deny'])
                self.assertIn('command(*)', perms['deny'])
            elif name == 'cursor':
                self.assertEqual(resumed[resumed.index('--resume') + 1], 'known-session')
                self.assertEqual(resumed[resumed.index('--mode') + 1], 'ask')
                self.assertEqual(resumed[resumed.index('--workspace') + 1], '/tmp')
                self.assertNotIn('--stream-partial-output', resumed, 'text deltas would arrive as fragmentary assistant events')
                self.assertNotIn('--force', resumed)
            else:
                self.assertEqual(resumed[resumed.index('--permission-mode') + 1], 'auto')
                self.assertIn('--resume', resumed)
                self.assertIn('--include-partial-messages', resumed, 'thinking deltas keep the idle bound honest')
                self.assertIn('Read,Grep,Glob,Skill,Agent', resumed)
                self.assertNotIn('--bare', resumed)

    def test_claude_grants_global_skill_roots(self):
        """Given installed user-level skills, when a Claude participant or consultant starts or resumes, then every existing skill root is granted with --add-dir after the declared read directories, without duplicates, so installed skills and their reference files are readable by rule."""

        from adapters.claude import skill_roots
        with tempfile.TemporaryDirectory() as home:
            for root in ('.claude/skills', '.agents/skills'):
                Path(home, root).mkdir(parents=True)
            self.assertEqual(skill_roots(home), [str(Path(home, '.claude/skills')), str(Path(home, '.agents/skills'))])
            Path(home, '.agents/skills').rmdir()
            self.assertEqual(skill_roots(home), [str(Path(home, '.claude/skills'))])
        with patch('adapters.claude.skill_roots', return_value=['/skills/a', '/skills/b']):
            adapter = production_adapters()['claude']
            for session_id in (None, 'known-session'):
                for extra in ({}, {'read_dirs': ['/evidence', '/skills/b']}):
                    command, _ = adapter.command(session_id, dict(settings('/tmp'), **extra))
                    start = command.index('--add-dir') + 1
                    end = next(i for i in range(start, len(command)) if command[i].startswith('--'))
                    self.assertEqual(command[start:end], extra.get('read_dirs', []) + [r for r in ['/skills/a', '/skills/b'] if r not in extra.get('read_dirs', [])])


    def test_schema_enforced_envelope(self):
        """Given a phase schema, when each adapter launches, then Claude passes it inline, Codex writes a strict copy with data as a string, and Codex output decodes that string back into an object."""

        schema = {'type': 'object', 'properties': {'participant_id': {'type': 'string', 'enum': ['a']}, 'text': {'type': 'string'}, 'data': {'type': 'object'}},
                  'required': ['participant_id', 'text', 'data'], 'additionalProperties': False}
        with tempfile.TemporaryDirectory() as root:
            adapters = production_adapters()
            claude, _ = adapters['claude'].command(None, dict(settings(root), schema=schema))
            self.assertEqual(json.loads(claude[claude.index('--json-schema') + 1]), schema)
            codex, _ = adapters['codex'].command(None, dict(settings(root), schema=schema))
            written = json.loads(Path(codex[codex.index('--output-schema') + 1]).read_text())
            self.assertEqual(written['properties']['data']['type'], 'string')
            self.assertEqual(written['required'], schema['required'])
            self.assertEqual(schema['properties']['data'], {'type': 'object'}, 'the caller\'s schema is not mutated')
            self.assertEqual(codex[-1], '-')
            events = lambda text: '\n'.join(json.dumps(e) for e in [{'type': 'thread.started', 'thread_id': 's'},
                      {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': text}}, {'type': 'turn.completed'}])
            decoded = adapters['codex'].parse(events('{"text": "ok", "data": "{\\"k\\": 1}"}'), 0, 's')
            self.assertEqual((decoded.outcome, decoded.block['data']), ('completed', {'k': 1}))
            self.assertNotEqual(adapters['codex'].parse(events('{"text": "ok", "data": "not json"}'), 0, 's').outcome, 'completed')


    def test_cursor_launch_and_terminal_contract(self):
        """Given Cursor's print mode, when a consultant or participant launches, then the prompt and schema travel on stdin, read-only runs use ask mode, full tools use --force with the scratch directory, web-off fails before launch, and only a successful result with the expected session completes, taking the final assistant message as the reply."""

        adapter = production_adapters()['cursor']
        base = {'model': 'grok-4.7-high', 'cwd': '/tmp/work'}
        command, session = adapter.command(None, dict(base, capabilities={'web': True}, read_dirs=['/evidence']))
        self.assertIsNone(session)
        self.assertEqual(command[command.index('--mode') + 1], 'ask')
        self.assertEqual(command[command.index('--add-dir') + 1], '/evidence')
        self.assertEqual(command[-1], '/evidence', 'no prompt argument; the prompt arrives on stdin')
        full = {'web': True, 'full_tools': True}
        command, _ = adapter.command('s1', dict(base, capabilities=full, scratch_dir='/tmp/scratch'))
        self.assertIn('--force', command)
        self.assertNotIn('--mode', command)
        self.assertEqual(command[command.index('--add-dir') + 1], '/tmp/scratch')
        for call in (adapter.check, lambda s: adapter.command(None, s)):
            with self.assertRaises(ValueError):
                call(dict(base, capabilities={'web': False}))

        async def schema_on_stdin(root):
            schema = {'type': 'object', 'properties': {'text': {'type': 'string'}}, 'required': ['text']}
            await adapter.start('question', dict(settings(root, 'schema', 'cursor'), schema=schema)).completion
            sent = Path(root, 'schema', 'input.txt').read_text()
            self.assertTrue(sent.startswith('question'))
            self.assertIn(json.dumps(schema), sent)
        self.run_scenario(schema_on_stdin)

        encoded = lambda *events: '\n'.join(json.dumps(e) for e in events)
        message = lambda text: {'type': 'assistant', 'session_id': 's1', 'message': {'content': [{'type': 'text', 'text': text}]}}
        tool = lambda result: {'type': 'tool_call', 'subtype': 'completed', 'session_id': 's1',
                               'tool_call': {'readToolCall': {'args': {}, 'result': result}}}
        valid = {'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'I will read it.{"text":"ok"}', 'session_id': 's1'}
        narrated = (message('I will read it.'), tool({'success': {}}), message('{"text":"ok"}'))
        self.assertEqual(adapter.parse(encoded(*narrated, valid), 0, None).block, {'text': 'ok'},
                         'narration before a tool call stays out of the reply')
        self.assertEqual(adapter.parse(encoded(*narrated, valid), 0, 's1').outcome, 'completed')
        self.assertEqual(adapter.parse(encoded(dict(valid, result='{"text":"ok"}')), 0, 's1').block, {'text': 'ok'},
                         'without assistant events the result text is the reply')
        split = (*narrated[:2], message('{"text":'), message(''), message('"ok"}'))
        self.assertEqual(adapter.parse(encoded(*split, valid), 0, 's1').block, {'text': 'ok'},
                         'a reply split across events after the last tool call is joined; empty events add nothing')
        self.assertEqual(adapter.parse(encoded(message('```json\n{"text":"ok"}\n```'), valid), 0, 's1').outcome, 'completed')
        for change in ({'subtype': 'error'}, {'is_error': True}, {'session_id': 's2'}, {'session_id': None}):
            self.assertNotEqual(adapter.parse(encoded(*narrated, dict(valid, **change)), 0, 's1').outcome, 'completed')
        self.assertNotEqual(adapter.parse(encoded(message('prose'), valid), 0, 's1').outcome, 'completed')
        self.assertNotEqual(adapter.parse(encoded(*narrated, valid), 1, 's1').outcome, 'completed')
        for denial in ({'permissionDenied': {}}, {'rejected': {}}):
            blocked = adapter.parse(encoded(tool(denial), *narrated, valid), 0, 's1')
            self.assertEqual(blocked.outcome, 'blocked')
            self.assertEqual(blocked.raw_text, '{"text":"ok"}', 'a blocked turn keeps its contribution')
        cut_off = adapter.parse(encoded({'type': 'system', 'subtype': 'init', 'session_id': 'new'}, message('partial')), -9, None)
        self.assertEqual((cut_off.outcome, cut_off.session_id), ('failed', 'new'), 'a turn without a result keeps its session')

        thinking = []
        shown = [found for line in (encoded({'type': 'thinking', 'subtype': 'delta', 'text': 'Weighing '}),
                                    encoded({'type': 'thinking', 'subtype': 'delta', 'text': 'it'}),
                                    encoded({'type': 'thinking', 'subtype': 'completed'}), encoded(narrated[0]),
                                    encoded(narrated[1]), encoded(narrated[2])) for found in progress.render(line, thinking)]
        self.assertEqual(shown, [('reasoning', 'Weighing it'), ('message', 'I will read it.'), ('message', 'ok')])


    def test_antigravity_launch_and_terminal_contract(self):
        """Given Antigravity print mode, when a consultant or participant launches, then read-only runs deny writes and commands while full tools use accept-edits with scoped writes, skill roots are readable, web-off fails before launch, structured_output completes, denials block, and response deltas render."""
        from adapters.antigravity import skill_roots

        with tempfile.TemporaryDirectory() as home:
            for root in ('.agents/skills', '.gemini/skills', '.claude/skills'):
                Path(home, root).mkdir(parents=True)
            self.assertEqual(skill_roots(home), [str(Path(home, r)) for r in ('.agents/skills', '.gemini/skills', '.claude/skills')])

        adapter = production_adapters()['antigravity']
        base = {'model': 'gemini-4-neon', 'effort': 'high', 'cwd': '/tmp/work'}
        with patch('adapters.antigravity.skill_roots', return_value=['/skills/a']):
            command, session = adapter.command(None, dict(base, capabilities={'web': True}, read_dirs=['/evidence'], schema={'type': 'object'}))
            self.assertIsNone(session)
            self.assertEqual(command[command.index('--input-format') + 1], 'text')
            self.assertEqual(command[command.index('--output-format') + 1], 'stream-json')
            self.assertEqual(command[command.index('--effort') + 1], 'high')
            self.assertIn('--json-schema', command)
            self.assertNotIn('--mode', command)
            self.assertNotIn('--dangerously-skip-permissions', command)
            perms = json.loads(command[command.index('--settings') + 1])['permissions']
            self.assertIn('read_file(/evidence)', perms['allow'])
            self.assertIn('read_file(/skills/a)', perms['allow'])
            self.assertIn('write_file(*)', perms['deny'])
            self.assertIn('command(*)', perms['deny'])

            full = {'web': True, 'full_tools': True}
            command, _ = adapter.command('s1', dict(base, capabilities=full, read_dirs=['/evidence'], scratch_dir='/tmp/scratch'))
            self.assertEqual(command[command.index('--mode') + 1], 'accept-edits')
            self.assertEqual(command[command.index('--conversation') + 1], 's1')
            self.assertNotIn('--dangerously-skip-permissions', command)
            perms = json.loads(command[command.index('--settings') + 1])['permissions']
            self.assertIn('write_file(/tmp/work)', perms['allow'])
            self.assertIn('write_file(/tmp/scratch)', perms['allow'])
            self.assertIn('command(*)', perms['allow'])
            self.assertNotIn('deny', perms)

        for call in (adapter.check, lambda s: adapter.command(None, s)):
            with self.assertRaises(ValueError):
                call(dict(base, capabilities={'web': False}))

        encoded = lambda *events: '\n'.join(json.dumps(e) for e in events)
        init = {'event': 'init', 'conversation_id': 's1', 'init': {'cwd': '/tmp/work'}}
        valid = {'event': 'result', 'result': {'conversation_id': 's1', 'status': 'SUCCESS', 'response': '{"text":"ok"}',
                                               'structured_output': {'text': 'ok'}, 'num_turns': 1, 'usage': {'input_tokens': 2}}}
        self.assertEqual(adapter.parse(encoded(init, valid), 0, None).block, {'text': 'ok'})
        self.assertEqual(adapter.parse(encoded(init, valid), 0, 's1').outcome, 'completed')
        no_so = {'event': 'result', 'result': {'conversation_id': 's1', 'status': 'SUCCESS', 'response': '{"text":"ok"}', 'num_turns': 1}}
        self.assertEqual(adapter.parse(encoded(init, no_so), 0, 's1').block, {'text': 'ok'})
        wrapped = {'event': 'result', 'result': {'conversation_id': 's1', 'status': 'SUCCESS', 'response': '{"text":"ok"}\n{"text":"{\\"text\\":\\"ok\\"}"}\n',
                                                 'structured_output': {'text': '{"text":"ok"}'}, 'num_turns': 2}}
        self.assertEqual(adapter.parse(encoded(init, wrapped), 0, 's1').block, {'text': 'ok'},
                         'a single-field {"text": ...} reply wrapped by --json-schema is unwrapped once')
        for change in ({'status': 'WAITING'}, {'status': 'ERROR'}, {'conversation_id': 's2'}, {'conversation_id': ''}):
            bad = {'event': 'result', 'result': dict(valid['result'], **change)}
            self.assertNotEqual(adapter.parse(encoded(init, bad), 0, 's1').outcome, 'completed')
        self.assertNotEqual(adapter.parse(encoded(init, valid, valid), 0, 's1').outcome, 'completed')
        self.assertNotEqual(adapter.parse(encoded(init, valid), 1, 's1').outcome, 'completed')

        denied_step = {'event': 'step_update', 'step_update': {'conversation_id': 's1', 'step_index': 2, 'state': 'ERROR',
                       'step_type': 'tool', 'tool_name': 'write_file',
                       'tool_info': {'name': 'write_file', 'error': {'type': 'TOOL_ERROR', 'message': 'permission check failed: Permission denied'}}}}
        blocked = adapter.parse(encoded(init, denied_step, valid), 0, 's1')
        self.assertEqual(blocked.outcome, 'blocked')
        self.assertEqual(blocked.raw_text, '{"text":"ok"}')

        cut_off = adapter.parse(encoded({'event': 'init', 'conversation_id': 'new', 'init': {}}), -9, None)
        self.assertEqual((cut_off.outcome, cut_off.session_id), ('failed', 'new'))

        response = []
        shown = [found for line in (
            encoded({'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'state': 'ACTIVE', 'text_delta': '{"text": '}}),
            encoded({'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'state': 'DONE', 'text_delta': '"ok"}\n'}}),
        ) for found in progress.render(line, [], response)]
        self.assertEqual(shown, [('message', 'ok')])


    def test_subprocess_start_resume(self):
        """Given executable harness fixtures, when started and resumed, then return immediate handles, capture outputs and reuse each distinct session."""

        async def scenario(root):
            for name, adapter in production_adapters().items():
                first = adapter.start('remember marker', settings(root, name + '-first', name))
                self.assertIsNotNone(first.completion)
                self.assertFalse(first.completion.done())
                result = await asyncio.wait_for(first.completion, 3)
                self.assertEqual(result.outcome, 'completed', result.error)
                resumed = adapter.resume(result.session_id, 'repeat marker', settings(root, name + '-resume', name))
                response = await asyncio.wait_for(resumed.completion, 3)
                self.assertEqual(response.outcome, 'completed', response.error)
                self.assertEqual(result.session_id, response.session_id)
                self.assertEqual(response.block, {'text': 'repeat marker'})
                self.assertTrue(Path(root, name + '-resume', 'stdout').is_file())
                command = json.loads(Path(root, name + '-resume', 'command.json').read_text())
                self.assertEqual(command['cwd'], root)
        self.run_scenario(scenario)


    def test_claude_cache_ttl_reaches_only_the_child(self):
        """Given prompt_cache_ttl, when a Claude participant launches, then its child process sees CLAUDE_CODE_PROMPT_CACHE_TTL and the runner's environment is unchanged."""
        from adapters.claude import ClaudeAdapter

        class Probe(ClaudeAdapter):
            def command(self, session_id, settings):
                return [sys.executable, '-c', 'import os; print(os.environ.get("CLAUDE_CODE_PROMPT_CACHE_TTL", "unset"))'], 'probe'

            def parse(self, output, code, session_id):
                from adapters.base import Terminal
                return Terminal(session_id, raw_text=output.strip(), exit_status=code, outcome='completed')

        async def scenario(root):
            for inherited in (None, '5m', '1h'):
                with patch.dict(os.environ, {}, clear=False):
                    os.environ.pop('CLAUDE_CODE_PROMPT_CACHE_TTL', None)
                    os.environ.pop('FORCE_PROMPT_CACHING_5M', None)
                    if inherited:
                        os.environ['CLAUDE_CODE_PROMPT_CACHE_TTL'] = inherited
                    before = dict(os.environ)
                    for ttl, expected in (('1h', '1h'), ('5m', '5m'), (None, inherited or 'unset')):
                        options = dict(settings(root, f'ttl-{inherited}-{ttl}'), **({'prompt_cache_ttl': ttl} if ttl else {}))
                        result = await asyncio.wait_for(Probe().start('', options).completion, 5)
                        self.assertEqual(result.raw_text, expected)
                    self.assertEqual(dict(os.environ), before)
        self.run_scenario(scenario)

    def test_claude_reports_pending_subagent(self):
        """Given a Claude stream, when the participant has launched a subagent whose result has not returned, then delegated work is pending until the result arrives."""
        from adapters.claude import ClaudeAdapter
        call = {'type': 'assistant', 'parent_tool_use_id': None, 'message': {'content': [{'type': 'tool_use', 'id': 'toolu_1', 'name': 'Agent'}]}}
        child = {'type': 'assistant', 'parent_tool_use_id': 'toolu_1', 'message': {'content': [{'type': 'tool_use', 'id': 'toolu_2', 'name': 'Read'}]}}
        child_result = {'type': 'user', 'parent_tool_use_id': 'toolu_1', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_2'}]}}
        result = {'type': 'user', 'parent_tool_use_id': None, 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_1'}]}}
        with tempfile.TemporaryDirectory() as root:
            adapter, stdout = ClaudeAdapter(), Path(root, 'stdout')
            self.assertFalse(adapter.delegated_work_pending(root))
            for events, pending in (([call], True), ([call, child, child_result], True), ([call, child, child_result, result], False)):
                stdout.write_text(''.join(json.dumps(e) + '\n' for e in events))
                self.assertEqual(adapter.delegated_work_pending(root), pending)

    def test_forced_short_cache_is_reported(self):
        """Given FORCE_PROMPT_CACHING_5M in the runner environment, when a one-hour cache is requested, then the adapter warns on stderr and still passes the request through."""
        from adapters.claude import ClaudeAdapter
        with patch.dict(os.environ, {'FORCE_PROMPT_CACHING_5M': '1'}), patch('sys.stderr', new_callable=io.StringIO) as err:
            env = ClaudeAdapter().environment({'prompt_cache_ttl': '1h'})
        self.assertEqual(env['CLAUDE_CODE_PROMPT_CACHE_TTL'], '1h')
        self.assertIn('FORCE_PROMPT_CACHING_5M', err.getvalue())
        with patch.dict(os.environ, {}, clear=False), patch('sys.stderr', new_callable=io.StringIO) as err:
            os.environ.pop('FORCE_PROMPT_CACHING_5M', None)
            ClaudeAdapter().environment({'prompt_cache_ttl': '1h'})
        self.assertEqual(err.getvalue(), '')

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
        """Given a running process with a child, when cancelled, then stop both before confirming inactive and preserve cancellation evidence."""

        async def scenario(root):
            adapter = production_adapters()['codex']
            handle = adapter.start('WAIT_WITH_CHILD', settings(root))
            stdout = Path(root, 'turn', 'stdout')
            limit = time.monotonic() + 3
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


    def test_recover_raw_output(self):
        """Given persisted raw output and confirmed exit without normalized output, when recovered, then accept the valid terminal without execution."""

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
        self.run_scenario(scenario)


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
                proc = subprocess.run(command, text=True, capture_output=True, timeout=15)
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
                                  str(Path(root, 'roster.json')), '--run-dir', str(Path(root, 'run'))], text=True, capture_output=True, timeout=15)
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
                                   text=True, capture_output=True, timeout=15)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            second = subprocess.run(panel + ['--continue', str(Path(root, 'run')), '--follow-up', str(Path(root, 'followup.md'))],
                                    text=True, capture_output=True, timeout=15)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            progress = [sys.executable, str(PACKAGE / 'scripts' / 'progress.py'), str(Path(root, 'run'))]
            current = subprocess.run(progress, text=True, capture_output=True, timeout=15).stdout
            self.assertNotIn('[a t1-1', current, 'the first discussion is not replayed')
            self.assertIn('[a t7-1 message]\n', current)
            self.assertRegex(current, r'approve b2-r1 [0-9a-f]{64}\n')
            everything = subprocess.run(progress + ['--all'], text=True, capture_output=True, timeout=15).stdout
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
