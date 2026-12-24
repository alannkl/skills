"""Behavioral tests for spawn-agent/scripts/run.py and its bundled harness adapters."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
SPAWN_SCRIPTS = REPO_ROOT / 'spawn-agent' / 'scripts'
RUN_SCRIPT = SPAWN_SCRIPTS / 'run.py'
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
HARNESS_FIXTURE = REPO_ROOT / 'tests' / 'panel' / 'harness_fixture.py'

sys.path.insert(0, str(SPAWN_SCRIPTS))
from adapters import HARNESSES, get_adapter
from adapters.antigravity import skill_roots as agy_skill_roots
from adapters.base import atomic_json, finalize_result
from adapters.claude import ClaudeAdapter, skill_roots as claude_skill_roots


class SpawnAgentProtocol(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def fixture(self, name):
        return (FIXTURES / f'{name}.out').read_text(encoding='utf-8')

    def run_cli(self, *args, stdin=''):
        proc = subprocess.run(
            [sys.executable, str(RUN_SCRIPT), *args],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=15,
        )
        return proc.returncode, json.loads(proc.stdout), proc.stderr

    def parse_via_cli(self, harness, stdout, *, exit_code=0, stderr='', session_id=None, schema_required=False):
        attempt = self.tmp / f'attempt-{harness}-{len(list(self.tmp.iterdir()))}'
        attempt.mkdir(parents=True)
        (attempt / 'stdout').write_text(stdout, encoding='utf-8')
        if stderr:
            (attempt / 'stderr').write_text(stderr, encoding='utf-8')
        atomic_json(attempt / 'exit.json', {
            'exit_status': exit_code,
            'session_id': session_id,
            'harness': harness,
            'schema_required': schema_required,
        })
        args = ['--parse-attempt', str(attempt), '--harness', harness]
        if schema_required:
            args.append('--schema-required')
        return self.run_cli(*args)

    def test_accepts_every_captured_success(self):
        """Given each harness's real captured success output in json and stream form, when parsed without a schema, then it completes with session_id and plain prose text."""
        for name in ('claude-json', 'claude-stream', 'codex-stream', 'antigravity-json', 'antigravity-stream', 'cursor-json', 'cursor-stream'):
            harness = name.split('-')[0]
            with self.subTest(name=name):
                code, report, _ = self.parse_via_cli(harness, self.fixture(name), exit_code=0)
                self.assertEqual(code, 0, report)
                self.assertEqual(report['outcome'], 'completed')
                self.assertEqual(report['protocol_version'], 1)
                self.assertTrue(report['session_id'])
                self.assertEqual(report['text'].strip(), 'OK')
                self.assertIsNone(report['structured_output'])

    def test_nonzero_exit_fails_even_with_success_stream(self):
        code, report, _ = self.parse_via_cli('claude', self.fixture('claude-json'), exit_code=124)
        self.assertEqual(code, 1)
        self.assertEqual(report['outcome'], 'failed')
        self.assertEqual(report['exit_status'], 124)

    def test_claude_stream_and_error_rules(self):
        """Claude accepts a flushed empty prior result on resume, rejects duplicate non-empty results, rejects errors, and blocks on permission_denials."""
        valid = json.loads(self.fixture('claude-json'))
        flushed = dict(valid, result='')
        init = {'type': 'system', 'subtype': 'init', 'session_id': valid['session_id']}
        assistant = {'type': 'assistant', 'session_id': valid['session_id'], 'message': {'content': [{'type': 'text', 'text': 'OK'}]}}
        encode = lambda items: '\n'.join(json.dumps(e) for e in items) + '\n'

        code, report, _ = self.parse_via_cli('claude', encode([flushed, init, assistant, valid]))
        self.assertEqual(code, 0, report)
        self.assertEqual(report['outcome'], 'completed')

        # Duplicate non-empty result or trailing flushed result must fail.
        for bad_stream in ([valid, valid], [init, assistant, valid, flushed], [init, valid, assistant]):
            code, report, _ = self.parse_via_cli('claude', encode(bad_stream))
            self.assertEqual(code, 1)
            self.assertEqual(report['outcome'], 'failed')

        err_obj = dict(valid, subtype='error_during_execution', is_error=True)
        code, report, _ = self.parse_via_cli('claude', json.dumps(err_obj))
        self.assertEqual(code, 1)
        self.assertIn('error_during_execution', report['error'])

        denied = dict(valid, permission_denials=[{'tool_name': 'Bash', 'tool_input': {'command': 'npm test'}}])
        code, report, _ = self.parse_via_cli('claude', json.dumps(denied))
        self.assertEqual(code, 1)
        self.assertEqual(report['outcome'], 'blocked')
        self.assertEqual(report['error_kind'], 'permission_denied')
        self.assertIn('Bash', report['permission_notices'][0])
        self.assertEqual(report['text'].strip(), 'OK')

        # Schema required rejects plain prose.
        code, report, _ = self.parse_via_cli('claude', self.fixture('claude-json'), schema_required=True)
        self.assertEqual(code, 1)
        self.assertEqual(report['error_kind'], 'invalid_output')

    def test_codex_stream_and_denial_rules(self):
        lines = self.fixture('codex-stream').splitlines()
        # Missing turn.completed
        code, report, _ = self.parse_via_cli('codex', '\n'.join(lines[:-1]) + '\n')
        self.assertEqual(code, 1)
        self.assertIn('turn.completed', report['error'])
        # Event after turn.completed
        trailing = lines + [json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'extra'}})]
        code, report, _ = self.parse_via_cli('codex', '\n'.join(trailing) + '\n')
        self.assertEqual(code, 1)
        self.assertIn('continues after', report['error'])
        # turn.failed
        failed = lines[:-1] + [json.dumps({'type': 'turn.failed', 'error': {'message': 'context window exceeded'}})]
        code, report, _ = self.parse_via_cli('codex', '\n'.join(failed) + '\n')
        self.assertEqual(code, 1)
        self.assertIn('context window exceeded', report['error'])
        # Permission denials block even if followed by plausible answer.
        for denied in (
            {'type': 'error', 'error': {'code': 'permission_denied'}},
            {'type': 'item.completed', 'item': {'type': 'command_execution', 'status': 'declined'}},
            {'type': 'item.completed', 'item': {'type': 'command_execution', 'status': 'failed', 'aggregated_output': 'Command rejected by policy'}},
        ):
            events = [
                {'type': 'thread.started', 'thread_id': 's1'},
                denied,
                {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '{"text":"ok"}'}},
                {'type': 'turn.completed'},
            ]
            code, report, _ = self.parse_via_cli('codex', '\n'.join(json.dumps(e) for e in events), session_id='s1')
            self.assertEqual(code, 1)
            self.assertEqual(report['outcome'], 'blocked')
            self.assertEqual(report['error_kind'], 'permission_denied')

    def test_antigravity_stream_and_denial_rules(self):
        # Non-success status in json
        data = json.loads(self.fixture('antigravity-json'))
        data['status'] = 'WAITING'
        code, report, _ = self.parse_via_cli('antigravity', json.dumps(data))
        self.assertEqual(code, 1)
        self.assertIn('WAITING', report['error'])
        # Duplicate result event
        stream_lines = self.fixture('antigravity-stream').splitlines()
        code, report, _ = self.parse_via_cli('antigravity', '\n'.join(stream_lines + [stream_lines[-1]]) + '\n')
        self.assertEqual(code, 1)
        # Reversed lifecycle order (result before init)
        code, report, _ = self.parse_via_cli('antigravity', '\n'.join([stream_lines[-1], stream_lines[0]]) + '\n')
        self.assertEqual(code, 1)
        # Double-wrapped {"text": ...} unwraps once when schema_required
        init = {'event': 'init', 'conversation_id': 's1', 'init': {'cwd': '/tmp'}}
        wrapped = {'event': 'result', 'result': {
            'conversation_id': 's1', 'status': 'SUCCESS',
            'response': '{"text":"ok"}\n{"text":"{\\"text\\":\\"ok\\"}"}\n',
            'structured_output': {'text': '{"text":"ok"}'}, 'num_turns': 2,
        }}
        code, report, _ = self.parse_via_cli('antigravity', json.dumps(init) + '\n' + json.dumps(wrapped), schema_required=True)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['structured_output'], {'text': 'ok'})
        # Tool denial blocks while keeping text
        denied_step = {'event': 'step_update', 'step_update': {
            'conversation_id': 's1', 'step_index': 2, 'state': 'ERROR', 'step_type': 'tool', 'tool_name': 'write_file',
            'tool_info': {'name': 'write_file', 'error': {'type': 'TOOL_ERROR', 'message': 'permission check failed: Permission denied'}},
        }}
        valid = {'event': 'result', 'result': {'conversation_id': 's1', 'status': 'SUCCESS', 'response': 'partial answer', 'num_turns': 1}}
        code, report, _ = self.parse_via_cli('antigravity', '\n'.join(json.dumps(e) for e in (init, denied_step, valid)))
        self.assertEqual(code, 1)
        self.assertEqual(report['outcome'], 'blocked')
        self.assertEqual(report['text'], 'partial answer')

    def test_cursor_stream_sandbox_and_denial_rules(self):
        # Sandbox startup error on stderr fails even when exit 0 and stdout is valid.
        code, report, _ = self.parse_via_cli('cursor', self.fixture('cursor-json'), stderr='Error: sandbox unavailable on host\n')
        self.assertEqual(code, 1)
        self.assertEqual(report['error_kind'], 'sandbox_error')
        # Truncated malformed line fails
        stream = self.fixture('cursor-stream')
        code, report, _ = self.parse_via_cli('cursor', stream[:-10])
        self.assertEqual(code, 1)
        self.assertEqual(report['error_kind'], 'invalid_output')
        # Narration before last tool_call is stripped; split assistant messages after tool_call are joined.
        msg = lambda text: {'type': 'assistant', 'session_id': 's1', 'message': {'content': [{'type': 'text', 'text': text}]}}
        tool = lambda res: {'type': 'tool_call', 'subtype': 'completed', 'session_id': 's1', 'tool_call': {'readToolCall': {'args': {}, 'result': res}}}
        res = {'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'Intro{"text":"ok"}', 'session_id': 's1'}
        events = [msg('Intro'), tool({'success': {}}), msg('{"text":'), msg(''), msg('"ok"}'), res]
        code, report, _ = self.parse_via_cli('cursor', '\n'.join(json.dumps(e) for e in events), schema_required=True)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['structured_output'], {'text': 'ok'})
        # Denied tool blocks while keeping reply text.
        for denial in ({'permissionDenied': {}}, {'rejected': {}}):
            code, report, _ = self.parse_via_cli('cursor', '\n'.join(json.dumps(e) for e in (tool(denial), msg('final'), res)))
            self.assertEqual(code, 1)
            self.assertEqual(report['outcome'], 'blocked')
            self.assertEqual(report['text'], 'final')

    def test_stderr_permission_notice_is_reported_without_failing(self):
        code, report, _ = self.parse_via_cli('antigravity', self.fixture('antigravity-json'), stderr='Notice: tool soft-denied by policy\n')
        self.assertEqual(code, 0, report)
        self.assertEqual(report['outcome'], 'completed')
        self.assertTrue(any('soft-denied' in n for n in report['permission_notices']))

    def test_parse_attempt_missing_exit_json_is_indeterminate(self):
        attempt = self.tmp / 'no-exit'
        attempt.mkdir()
        (attempt / 'stdout').write_text(self.fixture('claude-json'), encoding='utf-8')
        code, report, _ = self.run_cli('--parse-attempt', str(attempt), '--harness', 'claude')
        self.assertEqual(code, 1)
        self.assertEqual(report['outcome'], 'indeterminate')

    def test_check_and_capability_boundaries(self):
        """--check validates capabilities without creating files or launching processes."""
        # Valid read-only check across all 4 harnesses
        for h in HARNESSES:
            args = ['--check', '--harness', h, '--model', 'fixture', '--mode', 'read-only']
            if h != 'cursor':
                args += ['--effort', 'high']
            code, report, _ = self.run_cli(*args)
            self.assertEqual(code, 0, report)
            self.assertTrue(report['ok'])
            self.assertEqual(report['protocol_version'], 1)

        # Unsupported combinations fail with exit 2
        invalid_cases = [
            (['--check', '--harness', 'antigravity', '--model', 'm', '--no-web'], 'web'),
            (['--check', '--harness', 'cursor', '--model', 'm', '--no-web'], 'web'),
            (['--check', '--harness', 'cursor', '--model', 'm', '--effort', 'high'], 'effort'),
            (['--check', '--harness', 'cursor', '--model', 'm', '--mode', 'edit'], 'edit'),
            (['--check', '--harness', 'cursor', '--model', 'm', '--allow', 'Read'], 'allow'),
            (['--check', '--harness', 'codex', '--model', 'm', '--allow', 'Read'], 'allow'),
            (['--check', '--harness', 'claude', '--model', 'm', '--mode', 'read-only', '--allow', 'Bash(rm *)'], 'read-only'),
            (['--check', '--harness', 'claude', '--model', 'm', '--mode', 'read-only', '--allow', 'mcp__github__create_issue'], 'read-only'),
            (['--check', '--harness', 'antigravity', '--model', 'm', '--mode', 'read-only', '--allow', 'write_file(*)'], 'read-only'),
            (['--check', '--harness', 'antigravity', '--model', 'm', '--mode', 'read-only', '--allow', 'mcp(*)'], 'read-only'),
            (['--check', '--harness', 'codex', '--model', 'm', '--max-turns', '5'], '--max-turns'),
            (['--check', '--harness', 'codex', '--model', 'm', '--prompt-cache-ttl', '1h'], '--prompt-cache-ttl'),
            (['--check', '--harness', 'antigravity', '--model', 'm', '--append-system-prompt', 'hi'], '--append-system-prompt'),
        ]
        for args, expected in invalid_cases:
            with self.subTest(args=args):
                code, report, _ = self.run_cli(*args)
                self.assertEqual(code, 2, report)
                self.assertIn(expected, report['error'].lower())

    def test_command_flags_modes_lean_and_skill_roots(self):
        """Command construction honors read-only/edit/full/bypass, --lean, skill roots, and resume rules per harness."""
        with tempfile.TemporaryDirectory() as home:
            for r in ('.claude/skills', '.agents/skills', '.gemini/skills'):
                Path(home, r).mkdir(parents=True)
            self.assertEqual(claude_skill_roots(home), [str(Path(home, '.claude/skills')), str(Path(home, '.agents/skills'))])
            self.assertEqual(agy_skill_roots(home), [str(Path(home, r)) for r in ('.agents/skills', '.gemini/skills', '.claude/skills')])

        # Claude lean vs non-lean + modes
        claude = get_adapter('claude')
        with patch('adapters.claude.skill_roots', return_value=['/skills/a', '/skills/b']):
            argv, _ = claude.command(None, {'model': 'm', 'cwd': '/tmp', 'mode': 'read-only', 'read_dirs': ['/ev', '/skills/b'], 'web': False})
            self.assertIn('--tools', argv)
            self.assertIn('--strict-mcp-config', argv)
            self.assertNotIn('WebSearch', argv[argv.index('--tools') + 1])
            start = argv.index('--add-dir') + 1
            end = next(i for i in range(start, len(argv)) if argv[i].startswith('--'))
            self.assertEqual(argv[start:end], ['/ev', '/skills/b', '/skills/a'])

            lean_argv, _ = claude.command(None, {'model': 'm', 'cwd': '/tmp', 'mode': 'read-only', 'lean': True})
            self.assertIn('--strict-mcp-config', lean_argv)
            self.assertIn('--disable-slash-commands', lean_argv)
            self.assertNotIn('--add-dir', lean_argv)
            self.assertNotIn('Skill', lean_argv[lean_argv.index('--tools') + 1])

            # Edit mode uses dontAsk + empty --setting-sources with scoped absolute write rules and no --add-dir
            # so inherited permissions.allow/additionalDirectories cannot widen writes; relative paths resolve against cwd.
            edit_argv, _ = claude.command(None, {'model': 'm', 'cwd': '/tmp/work', 'mode': 'edit', 'read_dirs': ['rel-ev'], 'scratch_dir': 'scratch', 'allow': ['Bash(pytest *)']})
            self.assertEqual(edit_argv[edit_argv.index('--permission-mode') + 1], 'dontAsk')
            self.assertEqual(edit_argv[edit_argv.index('--setting-sources') + 1], '')
            self.assertIn('Bash(pytest *)', edit_argv)
            self.assertNotIn('--add-dir', edit_argv)
            self.assertFalse(any(tok in ('Edit', 'Write', 'NotebookEdit') or ',Edit,' in tok for tok in edit_argv))
            self.assertIn('Edit(//tmp/work/**)', edit_argv)
            self.assertIn('Write(//tmp/work/**)', edit_argv)
            self.assertIn('Edit(//tmp/work/scratch/**)', edit_argv)
            self.assertNotIn('Edit(//scratch/**)', edit_argv)
            self.assertIn('Read(//tmp/work/rel-ev/**)', edit_argv)
            self.assertIn('Read(//skills/a/**)', edit_argv)

            bypass_argv, _ = claude.command(None, {'model': 'm', 'cwd': '/tmp', 'mode': 'bypass'})
            self.assertEqual(bypass_argv[bypass_argv.index('--permission-mode') + 1], 'bypassPermissions')

        # Codex start vs resume + lean + writable roots
        codex = get_adapter('codex')
        first, _ = codex.command(None, {'model': 'm', 'cwd': '/tmp/w', 'mode': 'full', 'scratch_dir': '/tmp/s', 'effort': 'high', 'web': True, 'lean': True})
        resumed, _ = codex.command('sid', {'model': 'm', 'cwd': '/tmp/w', 'mode': 'full', 'scratch_dir': '/tmp/s', 'effort': 'high', 'web': False, 'lean': True})
        self.assertIn('--cd', first)
        self.assertNotIn('--cd', resumed)
        self.assertNotIn('--sandbox', resumed)
        self.assertIn('sandbox_mode="workspace-write"', resumed)
        self.assertIn('sandbox_workspace_write.writable_roots=["/tmp/s"]', resumed)
        self.assertIn('web_search="live"', first)
        self.assertIn('web_search="disabled"', resumed)
        self.assertIn('--disable', first)
        self.assertIn('skills.include_instructions=false', first)
        self.assertEqual(resumed[-2:], ['sid', '-'])

        # Antigravity read-only vs edit vs full vs bypass + lean
        agy = get_adapter('antigravity')
        with patch('adapters.antigravity.skill_roots', return_value=['/skills/a']):
            ro, _ = agy.command(None, {'model': 'm', 'cwd': '/tmp/w', 'mode': 'read-only', 'read_dirs': ['/ev']})
            perms = json.loads(ro[ro.index('--settings') + 1])['permissions']
            self.assertIn('read_file(/ev)', perms['allow'])
            self.assertIn('read_file(/skills/a)', perms['allow'])
            self.assertIn('write_file(*)', perms['deny'])
            self.assertIn('command(*)', perms['deny'])
            self.assertIn('mcp(*)', perms['deny'])

            ed, _ = agy.command(None, {'model': 'm', 'cwd': '/tmp/w', 'mode': 'edit', 'allow': ['command(pytest *)'], 'lean': True})
            self.assertIn('--disable-slash-commands', ed)
            self.assertEqual(ed[ed.index('--mode') + 1], 'accept-edits')
            ed_perms = json.loads(ed[ed.index('--settings') + 1])['permissions']
            self.assertIn('write_file(/tmp/w)', ed_perms['allow'])
            self.assertIn('command(pytest *)', ed_perms['allow'])
            self.assertNotIn('command(*)', ed_perms['allow'])
            self.assertNotIn('read_file(/skills/a)', ed_perms['allow'])

    def test_claude_cache_ttl_env_and_warning(self):
        with patch.dict(os.environ, {'FORCE_PROMPT_CACHING_5M': '1'}), patch('sys.stderr', new_callable=io.StringIO) as err:
            env = ClaudeAdapter().environment({'prompt_cache_ttl': '1h'})
        self.assertEqual(env['CLAUDE_CODE_PROMPT_CACHE_TTL'], '1h')
        self.assertIn('FORCE_PROMPT_CACHING_5M', err.getvalue())
        with patch.dict(os.environ, {}, clear=False), patch('sys.stderr', new_callable=io.StringIO) as err:
            os.environ.pop('FORCE_PROMPT_CACHING_5M', None)
            ClaudeAdapter().environment({'prompt_cache_ttl': '1h'})
        self.assertEqual(err.getvalue(), '')

    def test_replied_is_false_only_when_the_output_shows_silence(self):
        """Given each harness's output, when it holds the model's words or a structured answer, whole, streamed or cut off, or a line that cannot be read, then replied is true; with only an opening, reasoning, tool use, an API error or nothing, then it is false."""
        say = lambda **block: {'type': 'assistant', 'message': {'model': 'm', 'content': [block]}}
        step = lambda **update: {'event': 'step_update', 'step_update': update}
        cases = {
            'claude': ([say(type='text', text='No.'), say(type='tool_use', name='StructuredOutput', input={}),
                        {'type': 'stream_event', 'event': {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': 'N'}}},
                        {'type': 'result', 'is_error': False, 'result': '', 'structured_output': {'text': 'No.'}},
                        {'type': 'result', 'is_error': True, 'result': 'x', 'structured_output': {'text': 'No.'}}],
                       [{'type': 'system', 'subtype': 'init'}, say(type='thinking', thinking='No?'), say(type='tool_use', name='Read'),
                        {'type': 'assistant', 'message': {'model': '<synthetic>', 'content': [{'type': 'text', 'text': 'API Error: 429'}]}},
                        {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content': 'x'}]}},
                        {'type': 'result', 'is_error': True, 'result': 'API Error: 429'}]),
            'codex': ([{'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'No.'}},
                       {'type': 'item.updated', 'item': {'type': 'agent_message', 'text': 'N'}}],
                      [{'type': 'thread.started'}, {'type': 'item.completed', 'item': {'type': 'reasoning', 'text': 'No?'}},
                       {'type': 'item.completed', 'item': {'type': 'command_execution'}},
                       {'type': 'turn.failed', 'error': {'message': 'Usage limit reached'}}]),
            'cursor': ([say(type='text', text='No.'), {'type': 'result', 'is_error': False, 'result': 'No.'}],
                       [{'type': 'system', 'subtype': 'init'}, {'type': 'thinking', 'text': 'No?'}, {'type': 'tool_call'},
                        {'type': 'result', 'is_error': True, 'result': 'limit'}]),
            'antigravity': ([step(step_type='agent_response', text_delta='N'), {'event': 'result', 'result': {'response': 'No.'}},
                             {'event': 'result', 'result': {'response': '', 'structured_output': {'text': 'No.'}}},
                             {'status': 'SUCCESS', 'response': 'No.'}],
                            [{'event': 'init', 'init': {}}, step(step_type='tool', tool_name='read_file'), step(step_type='user_input'),
                             {'event': 'result', 'result': {'status': 'ERROR', 'response': '', 'error': 'quota'}}]),
        }
        for harness, (spoken, silent) in cases.items():
            adapter = get_adapter(harness)
            quiet = '\n'.join(map(json.dumps, silent))
            with self.subTest(harness=harness):
                self.assertEqual((adapter.replied(''), adapter.replied(quiet)), (False, False))
                for event in spoken:
                    self.assertTrue(adapter.replied(quiet + '\n' + json.dumps(event)), event)
                for damaged in ('{"type": "assi', 'plain words', '[1]'):
                    self.assertTrue(adapter.replied(quiet + '\n' + damaged), damaged)
                self.assertTrue(adapter.replied(self.fixture(f'{harness}-stream')))

    def test_claude_child_does_not_inherit_the_parent_apps_entrypoint(self):
        """Given a runner started inside an app that embeds Claude Code, when it launches Claude, then the child's environment drops that app's entrypoint and keeps the rest, with or without a cache TTL."""
        with patch.dict(os.environ, {'CLAUDE_CODE_ENTRYPOINT': 'some-app', 'KEPT': 'yes'}):
            for settings in ({}, {'prompt_cache_ttl': '5m'}):
                env = ClaudeAdapter().environment(settings)
                self.assertNotIn('CLAUDE_CODE_ENTRYPOINT', env)
                self.assertEqual(env['KEPT'], 'yes')

    def test_live_subprocess_start_resume_result_file_and_schema(self):
        """End-to-end run.py execution against harness_fixture.py across all 4 harnesses."""
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                attempt1 = self.tmp / f'{harness}-1'
                result_file = self.tmp / f'{harness}.result.txt'
                base = ['--harness', harness, '--model', 'fixture', '--executable', str(HARNESS_FIXTURE), '--cwd', str(self.tmp)]
                if harness != 'cursor':
                    base += ['--effort', 'high']
                schema = json.dumps({'type': 'object', 'properties': {'text': {'type': 'string'}}, 'required': ['text']})
                code, r1, _ = self.run_cli(*base, '--attempt-dir', str(attempt1), '--result', str(result_file), '--schema', schema, '--prompt', 'hello world')
                self.assertEqual(code, 0, r1)
                self.assertEqual(r1['outcome'], 'completed')
                self.assertTrue(r1['session_id'])
                self.assertEqual(r1['structured_output'], {'text': 'hello world'})
                self.assertEqual(r1['result_file'], str(result_file))
                self.assertTrue(result_file.is_file())
                self.assertTrue((attempt1 / 'terminal.json').is_file())
                self.assertTrue((attempt1 / 'exit.json').is_file())

                # Resume same session
                attempt2 = self.tmp / f'{harness}-2'
                code, r2, _ = self.run_cli(*base, '--attempt-dir', str(attempt2), '--resume', r1['session_id'], '--schema', schema, stdin='follow up')
                self.assertEqual(code, 0, r2)
                self.assertEqual(r2['session_id'], r1['session_id'])
                self.assertEqual(r2['structured_output'], {'text': 'follow up'})

    def test_missing_session_and_activity_classification(self):
        """run.py distinguishes session_unavailable from wrong-ID, transient, blocked, and post-activity failures."""
        for harness in HARNESSES:
            detected = harness != 'cursor'
            base = ['--harness', harness, '--model', 'fixture', '--executable', str(HARNESS_FIXTURE), '--cwd', str(self.tmp), '--resume', 'known-session']
            if harness != 'cursor':
                base += ['--effort', 'high']
            for prompt, expected in (
                ('RESUME_MISSING', 'session_unavailable' if detected else 'failed'),
                ('RESUME_WRONG_ID', 'failed'),
                ('RESUME_TRANSIENT', 'failed'),
                ('RESUME_BLOCKED', 'blocked'),
                ('RESUME_WITH_ACTIVITY', 'failed'),
            ):
                with self.subTest(harness=harness, prompt=prompt):
                    code, report, _ = self.run_cli(*base, '--prompt', prompt)
                    self.assertEqual(code, 1, report)
                    self.assertEqual(report['outcome'], expected, report)
                    if prompt == 'RESUME_WITH_ACTIVITY':
                        self.assertTrue(report['had_activity'])

    def test_timeout_kills_process_group_and_reports_timed_out(self):
        attempt = self.tmp / 'timeout-run'
        code, report, _ = self.run_cli(
            '--harness', 'codex', '--model', 'fixture', '--executable', str(HARNESS_FIXTURE),
            '--cwd', str(self.tmp), '--attempt-dir', str(attempt), '--timeout', '0.5', '--prompt', 'WAIT_WITH_CHILD',
        )
        self.assertEqual(code, 1, report)
        self.assertEqual(report['outcome'], 'timed_out')
        self.assertEqual(report['error_kind'], 'timed_out')
        self.assertTrue(report['confirmed_inactive'])
        stdout_text = (attempt / 'stdout').read_text(encoding='utf-8').strip()
        if stdout_text:
            pids = json.loads(stdout_text)
            for pid in pids.values():
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)

    def test_missing_executable_reports_launch_failed(self):
        code, report, _ = self.run_cli(
            '--harness', 'claude', '--model', 'fixture', '--executable', '/nonexistent/claude-cli',
            '--cwd', str(self.tmp), '--prompt', 'hello',
        )
        self.assertEqual(code, 1, report)
        self.assertEqual(report['outcome'], 'failed')
        self.assertEqual(report['error_kind'], 'launch_failed')
        self.assertTrue(report['confirmed_inactive'])
        self.assertFalse(report['had_activity'])

    def test_quota_and_auth_error_classification_pre_and_post_activity(self):
        # Pre-turn quota error -> quota_exhausted, had_activity=False (safe to fall back)
        err_pre = json.dumps({'event': 'result', 'result': {
            'conversation_id': 's1', 'status': 'ERROR', 'response': '',
            'error': 'Quota exceeded: out of usage for claude-opus-5-6', 'num_turns': 0,
        }})
        code, report, _ = self.parse_via_cli('antigravity', err_pre, exit_code=1, stderr='Quota exceeded\n')
        self.assertEqual(code, 1)
        self.assertEqual(report['error_kind'], 'quota_exhausted')
        self.assertFalse(report['had_activity'])

        # Post-activity quota error -> quota_exhausted, had_activity=True (needs reconciliation before replay)
        init = json.dumps({'event': 'init', 'conversation_id': 's1', 'init': {'cwd': '/tmp'}})
        step = json.dumps({'event': 'step_update', 'step_update': {'conversation_id': 's1', 'step_type': 'tool', 'state': 'DONE'}})
        err_post = json.dumps({'event': 'result', 'result': {
            'conversation_id': 's1', 'status': 'ERROR', 'response': '',
            'error': 'Rate limit reached after tool call', 'num_turns': 1,
        }})
        code, report, _ = self.parse_via_cli('antigravity', '\n'.join((init, step, err_post)), exit_code=1)
        self.assertEqual(code, 1)
        self.assertEqual(report['error_kind'], 'quota_exhausted')
        self.assertTrue(report['had_activity'])

        # Auth error
        code, report, _ = self.parse_via_cli('claude', '', exit_code=1, stderr='Error: Not logged in. Run claude auth login.\n')
        self.assertEqual(code, 1)
        self.assertEqual(report['error_kind'], 'authentication')
        self.assertFalse(report['had_activity'])

        # Codex turn.failed with Usage limit reached -> quota_exhausted (not invalid_output)
        codex_quota = '\n'.join(json.dumps(e) for e in (
            {'type': 'thread.started', 'thread_id': 's1'},
            {'type': 'turn.failed', 'error': {'message': 'Usage limit reached for gpt-6.3-astra'}},
        ))
        code, report, _ = self.parse_via_cli('codex', codex_quota, exit_code=1)
        self.assertEqual(code, 1)
        self.assertEqual(report['error_kind'], 'quota_exhausted')

        # Claude error result containing Not logged in -> authentication
        claude_auth = json.dumps({'type': 'result', 'subtype': 'error_during_execution', 'is_error': True,
                                  'session_id': 's1', 'result': 'Not logged in. Please run claude auth login.'})
        code, report, _ = self.parse_via_cli('claude', claude_auth, exit_code=1)
        self.assertEqual(code, 1)
        self.assertEqual(report['error_kind'], 'authentication')

        # Bounded patterns must not falsely trigger quota_exhausted on unrelated identifiers or paths.
        for msg in ('Unsupported model id 14290', 'Error opening /work/quota/test.py'):
            err_ev = json.dumps({'event': 'result', 'result': {'conversation_id': 's1', 'status': 'ERROR', 'response': '', 'error': msg, 'num_turns': 0}})
            code, report, _ = self.parse_via_cli('antigravity', err_ev, exit_code=1)
            self.assertEqual(code, 1)
            self.assertEqual(report['error_kind'], 'harness_error', msg)

    def test_codex_denial_followed_by_turn_failed_stays_blocked(self):
        events = [
            {'type': 'thread.started', 'thread_id': 's1'},
            {'type': 'item.completed', 'item': {'type': 'command_execution', 'status': 'declined', 'command': 'rm -rf /'}},
            {'type': 'turn.failed', 'error': {'message': 'turn aborted'}},
        ]
        code, report, _ = self.parse_via_cli('codex', '\n'.join(json.dumps(e) for e in events), exit_code=1, session_id='s1')
        self.assertEqual(code, 1)
        self.assertEqual(report['outcome'], 'blocked')
        self.assertEqual(report['error_kind'], 'permission_denied')

    def test_schema_validation_enforced_live_and_offline(self):
        """Incompatible JSON objects fail schema validation both live (Cursor and Codex) and offline via --parse-attempt."""
        strict_schema = json.dumps({
            'type': 'object',
            'properties': {'approved': {'type': 'boolean'}},
            'required': ['approved'],
            'additionalProperties': False,
        })
        for harness in ('cursor', 'codex'):
            attempt = self.tmp / f'bad-schema-{harness}'
            code, report, _ = self.run_cli(
                '--harness', harness, '--model', 'fixture', '--executable', str(HARNESS_FIXTURE),
                '--cwd', str(self.tmp), '--attempt-dir', str(attempt),
                '--schema', strict_schema, '--prompt', 'prose',
            )
            self.assertEqual(code, 1, report)
            self.assertEqual(report['outcome'], 'failed')
            self.assertEqual(report['error_kind'], 'invalid_output')
            self.assertIn('Schema', report['error'])
            # Offline recovery uses persisted schema.json and reaches the same failure.
            p_code, p_report, _ = self.run_cli('--parse-attempt', str(attempt), '--harness', harness)
            self.assertEqual(p_code, 1)
            self.assertEqual(p_report['error_kind'], 'invalid_output')
            # Deleting referenced schema.json fails closed as indeterminate instead of upgrading to completed.
            (attempt / 'schema.json').unlink()
            m_code, m_report, _ = self.run_cli('--parse-attempt', str(attempt), '--harness', harness)
            self.assertEqual(m_code, 1)
            self.assertEqual(m_report['outcome'], 'indeterminate')

        # Schema semantics: const type distinction (1 != true) and boolean false subschema.
        from adapters.base import validate_schema
        with self.assertRaises(ValueError):
            validate_schema({'flag': 1}, {'type': 'object', 'properties': {'flag': {'const': True}}})
        with self.assertRaises(ValueError):
            validate_schema({'forbidden': 'x'}, {'type': 'object', 'properties': {'forbidden': False}})
        # Invalid schema definition rejected before launch by --check.
        bad_code, bad_rep, _ = self.run_cli('--check', '--harness', 'codex', '--model', 'm', '--schema', '{"required": true}')
        self.assertEqual(bad_code, 2, bad_rep)
        self.assertIn('required', bad_rep['error'])

    def test_codex_read_only_disables_effective_enabled_mcp_servers(self):
        """Codex read-only queries `codex mcp list --json`, disables only enabled effective servers, skips already-disabled/unloaded ones, and fails closed on bad names or probe failures."""
        fake_bin_dir = self.tmp / 'bin'
        fake_bin_dir.mkdir()
        fake_codex = fake_bin_dir / 'codex'
        state_file = self.tmp / 'mcp-list.json'
        fake_codex.write_text(
            '#!/usr/bin/env python3\n'
            'import sys\n'
            'if sys.argv[1:4] == ["mcp", "list", "--json"]:\n'
            f'    data = open({str(state_file)!r}).read()\n'
            '    if data == "FAIL":\n'
            '        sys.exit(2)\n'
            '    print(data)\n'
            '    sys.exit(0)\n'
        )
        fake_codex.chmod(0o755)
        codex = get_adapter('codex')
        state_file.write_text(json.dumps([
            {'name': 'user-mcp', 'enabled': True},
            {'name': 'already-off', 'enabled': False},
        ]))
        ro_argv, _ = codex.command(None, {'model': 'm', 'cwd': str(self.tmp), 'mode': 'read-only', 'executable': str(fake_codex)})
        self.assertIn('mcp_servers.user-mcp.enabled=false', ro_argv)
        self.assertNotIn('mcp_servers.already-off.enabled=false', ro_argv)

        state_file.write_text(json.dumps([{'name': 'bad.name', 'enabled': True}]))
        with self.assertRaisesRegex(ValueError, 'bad.name'):
            codex.check({'model': 'm', 'cwd': str(self.tmp), 'mode': 'read-only', 'executable': str(fake_codex)})

        # Custom wrapper basename (not 'codex') is still probed, and malformed 'enabled' fails closed.
        wrapper = fake_bin_dir / 'codex-wrapper'
        wrapper.write_text(fake_codex.read_text())
        wrapper.chmod(0o755)
        state_file.write_text(json.dumps([{'name': 'wrap-mcp', 'enabled': True}]))
        wrap_argv, _ = codex.command(None, {'model': 'm', 'cwd': str(self.tmp), 'mode': 'read-only', 'executable': str(wrapper)})
        self.assertIn('mcp_servers.wrap-mcp.enabled=false', wrap_argv)

        state_file.write_text(json.dumps([{'name': 'bad-bool', 'enabled': 'yes'}]))
        with self.assertRaisesRegex(ValueError, 'Malformed enabled'):
            codex.check({'model': 'm', 'cwd': str(self.tmp), 'mode': 'read-only', 'executable': str(wrapper)})

        state_file.write_text('FAIL')
        with self.assertRaisesRegex(ValueError, 'mcp list --json failed'):
            codex.check({'model': 'm', 'cwd': str(self.tmp), 'mode': 'read-only', 'executable': str(fake_codex)})

    def test_malformed_session_evidence_rejected_in_codex_and_antigravity(self):
        # Codex resume without thread.started must fail even when caller supplied session_id.
        no_start = '\n'.join(json.dumps(e) for e in (
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'hi'}},
            {'type': 'turn.completed'},
        ))
        code, rep, _ = self.parse_via_cli('codex', no_start, session_id='caller-sid')
        self.assertEqual(code, 1)
        self.assertEqual(rep['error_kind'], 'invalid_output')

        # Codex numeric thread_id, conflicting thread.started IDs on fresh run, and array agent_message text must fail.
        for bad_events in (
            [{'type': 'thread.started', 'thread_id': 123}, {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'hi'}}, {'type': 'turn.completed'}],
            [{'type': 'thread.started', 'thread_id': 's1'}, {'type': 'thread.started', 'thread_id': 's2'}, {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'hi'}}, {'type': 'turn.completed'}],
            [{'type': 'thread.started', 'thread_id': 's1'}, {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': ['a', 'b']}}, {'type': 'turn.completed'}],
        ):
            code, rep, _ = self.parse_via_cli('codex', '\n'.join(json.dumps(e) for e in bad_events))
            self.assertEqual(code, 1)
            self.assertEqual(rep['error_kind'], 'invalid_output')

        # Antigravity missing/null/numeric init/step/result IDs, conflicting step IDs, and empty terminal ID must all fail.
        for bad_agy in (
            [{'event': 'init', 'conversation_id': 42, 'init': {'cwd': '/tmp'}}, {'event': 'result', 'result': {'conversation_id': 's1', 'status': 'SUCCESS', 'response': 'ok', 'num_turns': 1}}],
            [{'event': 'init', 'conversation_id': None, 'init': {'cwd': '/tmp'}}, {'event': 'result', 'result': {'conversation_id': 's1', 'status': 'SUCCESS', 'response': 'ok', 'num_turns': 1}}],
            [{'event': 'init', 'init': {'cwd': '/tmp'}}, {'event': 'result', 'result': {'conversation_id': 's1', 'status': 'SUCCESS', 'response': 'ok', 'num_turns': 1}}],
            [{'event': 'init', 'conversation_id': 's1', 'init': {'cwd': '/tmp'}}, {'event': 'step_update', 'step_update': {'conversation_id': None, 'step_type': 'tool'}}, {'event': 'result', 'result': {'conversation_id': 's1', 'status': 'SUCCESS', 'response': 'ok', 'num_turns': 1}}],
            [{'event': 'init', 'conversation_id': 's1', 'init': {'cwd': '/tmp'}}, {'event': 'step_update', 'step_update': {'conversation_id': 42, 'step_type': 'tool'}}, {'event': 'result', 'result': {'conversation_id': 's1', 'status': 'SUCCESS', 'response': 'ok', 'num_turns': 1}}],
            [{'event': 'init', 'conversation_id': 's1', 'init': {'cwd': '/tmp'}}, {'event': 'step_update', 'step_update': {'conversation_id': 's2', 'step_type': 'tool'}}, {'event': 'result', 'result': {'conversation_id': 's1', 'status': 'SUCCESS', 'response': 'ok', 'num_turns': 1}}],
            [{'event': 'init', 'conversation_id': 's1', 'init': {'cwd': '/tmp'}}, {'event': 'result', 'result': {'conversation_id': '', 'status': 'SUCCESS', 'response': 'ok', 'num_turns': 1}}],
        ):
            code, rep, _ = self.parse_via_cli('antigravity', '\n'.join(json.dumps(e) for e in bad_agy))
            self.assertEqual(code, 1, bad_agy)
            self.assertEqual(rep['error_kind'], 'invalid_output', bad_agy)

    def test_parse_attempt_preserves_unconfirmed_inactivity_and_post_exit_errors(self):
        # exit.json with confirmed_inactive: False must never upgrade to completed on --parse-attempt.
        attempt = self.tmp / 'unconfirmed-exit'
        attempt.mkdir()
        (attempt / 'stdout').write_text(self.fixture('claude-json'), encoding='utf-8')
        atomic_json(attempt / 'exit.json', {'exit_status': 0, 'session_id': None, 'harness': 'claude', 'confirmed_inactive': False})
        code, rep, _ = self.run_cli('--parse-attempt', str(attempt), '--harness', 'claude')
        self.assertEqual(code, 1)
        self.assertEqual(rep['outcome'], 'indeterminate')
        self.assertIs(rep['confirmed_inactive'], False)

        # Supervisor terminal.json with confirmed_inactive: False also prevents upgrade even when exit.json has null.
        sup_attempt = self.tmp / 'supervisor-unconfirmed'
        sup_attempt.mkdir()
        (sup_attempt / 'stdout').write_text(self.fixture('claude-json'), encoding='utf-8')
        atomic_json(sup_attempt / 'exit.json', {'exit_status': 0, 'session_id': None, 'harness': 'claude', 'confirmed_inactive': None})
        atomic_json(sup_attempt / 'terminal.json', {'protocol_version': 1, 'outcome': 'indeterminate', 'harness': 'claude', 'session_id': 's-sup', 'confirmed_inactive': False, 'error': 'supervisor cleanup failed'})
        code_s, rep_s, _ = self.run_cli('--parse-attempt', str(sup_attempt), '--harness', 'claude')
        self.assertEqual(code_s, 1)
        self.assertEqual(rep_s['outcome'], 'indeterminate')
        self.assertIs(rep_s['confirmed_inactive'], False)

        # Post-exit OSError while writing terminal.json preserves observed Codex session_id!
        import run as run_mod
        real_atomic = run_mod.atomic_json

        def fail_terminal_json(path, value):
            if Path(path).name == 'terminal.json':
                raise OSError('disk full on terminal.json')
            return real_atomic(path, value)

        out = io.StringIO()
        term_attempt = self.tmp / 'fail-term'
        with patch.object(run_mod, 'atomic_json', side_effect=fail_terminal_json), patch('sys.stdout', out):
            rc = run_mod.main([
                '--harness', 'codex', '--model', 'fixture', '--executable', str(HARNESS_FIXTURE),
                '--cwd', str(self.tmp), '--attempt-dir', str(term_attempt), '--prompt', 'hello',
            ])
        self.assertEqual(rc, 1)
        report = json.loads(out.getvalue())
        self.assertEqual(report['outcome'], 'indeterminate')
        self.assertEqual(report['exit_status'], 0)
        self.assertTrue(report['session_id'], 'observed Codex session_id must be preserved')
        self.assertTrue(report['had_activity'])

        # Timeout followed by failed terminal.json write also preserves partial session_id and text.
        slow_partial = self.tmp / 'slow_partial.py'
        slow_partial.write_text(
            '#!/usr/bin/env python3\n'
            'import json, sys, time\n'
            'if sys.argv[1:4] == ["mcp", "list", "--json"]:\n'
            '    print("[]"); sys.exit(0)\n'
            'print(json.dumps({"type": "thread.started", "thread_id": "s-timeout"}), flush=True)\n'
            'print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "partial work"}}), flush=True)\n'
            'time.sleep(30)\n'
        )
        slow_partial.chmod(0o755)
        out2 = io.StringIO()
        to_attempt = self.tmp / 'fail-timeout-term'
        with patch.object(run_mod, 'atomic_json', side_effect=fail_terminal_json), patch('sys.stdout', out2):
            rc2 = run_mod.main([
                '--harness', 'codex', '--model', 'fixture', '--executable', str(slow_partial),
                '--cwd', str(self.tmp), '--attempt-dir', str(to_attempt), '--timeout', '0.4', '--prompt', 'hello',
            ])
        self.assertEqual(rc2, 1)
        rep2 = json.loads(out2.getvalue())
        self.assertEqual(rep2['outcome'], 'indeterminate')
        self.assertEqual(rep2['session_id'], 's-timeout')
        self.assertEqual(rep2['text'], 'partial work')

    def test_reusing_attempt_dir_is_rejected(self):
        attempt = self.tmp / 'reuse-dir'
        code, _, _ = self.run_cli(
            '--harness', 'codex', '--model', 'fixture', '--executable', str(HARNESS_FIXTURE),
            '--cwd', str(self.tmp), '--attempt-dir', str(attempt), '--prompt', 'first',
        )
        self.assertEqual(code, 0)
        code2, report2, _ = self.run_cli(
            '--harness', 'codex', '--model', 'fixture', '--executable', str(HARNESS_FIXTURE),
            '--cwd', str(self.tmp), '--attempt-dir', str(attempt), '--prompt', 'second',
        )
        self.assertEqual(code2, 2)
        self.assertIn('already contains records', report2['error'])

    def test_result_write_failure_preserves_invocation_metadata(self):
        attempt = self.tmp / 'result-dir-err'
        existing_dir = self.tmp / 'is-a-directory'
        existing_dir.mkdir()
        code, report, _ = self.run_cli(
            '--harness', 'codex', '--model', 'fixture', '--executable', str(HARNESS_FIXTURE),
            '--cwd', str(self.tmp), '--attempt-dir', str(attempt), '--result', str(existing_dir), '--prompt', 'hello',
        )
        self.assertEqual(code, 1, report)
        self.assertEqual(report['outcome'], 'failed')
        self.assertEqual(report['error_kind'], 'result_write_failed')
        self.assertTrue(report['session_id'])
        self.assertEqual(report['exit_status'], 0)
        self.assertTrue(report['had_activity'])
        self.assertTrue((attempt / 'terminal.json').is_file())

    def test_surviving_descendant_cleaned_up_after_normal_exit(self):
        """A harness that spawns a background child and exits 0 does not leave that descendant alive."""
        pid_file = self.tmp / 'child.pid'
        spawner = self.tmp / 'spawner.py'
        spawner.write_text(
            '#!/usr/bin/env python3\n'
            'import json, subprocess, sys\n'
            'if sys.argv[1:4] == ["mcp", "list", "--json"]:\n'
            '    print("[]"); sys.exit(0)\n'
            'child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])\n'
            f'open({str(pid_file)!r}, "w").write(str(child.pid))\n'
            'print(json.dumps({"type": "thread.started", "thread_id": "s-bg"}))\n'
            'print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "done"}}))\n'
            'print(json.dumps({"type": "turn.completed", "usage": {}}))\n'
        )
        spawner.chmod(0o755)
        code, report, _ = self.run_cli(
            '--harness', 'codex', '--model', 'fixture', '--executable', str(spawner),
            '--cwd', str(self.tmp), '--prompt', 'go',
        )
        self.assertEqual(code, 0, report)
        self.assertTrue(report['confirmed_inactive'])
        child_pid = int(pid_file.read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(child_pid, 0)

    def test_post_launch_bookkeeping_failure_terminates_child(self):
        """If writing process.json fails after Popen succeeds, run.py kills the child and returns indeterminate."""
        import run as run_mod
        pid_file = self.tmp / 'orphan.pid'
        sleeper = self.tmp / 'sleeper.py'
        sleeper.write_text(
            '#!/usr/bin/env python3\n'
            'import os, sys, time\n'
            'if sys.argv[1:4] == ["mcp", "list", "--json"]:\n'
            '    print("[]"); sys.exit(0)\n'
            f'open({str(pid_file)!r}, "w").write(str(os.getpid()))\n'
            'time.sleep(300)\n'
        )
        sleeper.chmod(0o755)
        real_atomic = run_mod.atomic_json

        def flaky_atomic(path, value):
            if Path(path).name == 'process.json':
                raise OSError('disk full')
            return real_atomic(path, value)

        out = io.StringIO()
        with patch.object(run_mod, 'atomic_json', side_effect=flaky_atomic), patch('sys.stdout', out):
            rc = run_mod.main([
                '--harness', 'codex', '--model', 'fixture', '--executable', str(sleeper),
                '--cwd', str(self.tmp), '--prompt', 'go',
            ])
        self.assertEqual(rc, 1)
        report = json.loads(out.getvalue())
        self.assertEqual(report['outcome'], 'indeterminate')
        self.assertTrue(report['confirmed_inactive'])
        if pid_file.exists():
            with self.assertRaises(ProcessLookupError):
                os.kill(int(pid_file.read_text()), 0)

    def test_relative_attempt_dir_with_different_cwd_reads_codex_schema(self):
        """Relative --attempt-dir with a different --cwd still delivers a readable absolute --output-schema path."""
        other_cwd = self.tmp / 'other-workspace'
        other_cwd.mkdir()
        reader = self.tmp / 'schema_reader.py'
        reader.write_text(
            '#!/usr/bin/env python3\n'
            'import json, sys\n'
            'from pathlib import Path\n'
            'args = sys.argv[1:]\n'
            'if args[:3] == ["mcp", "list", "--json"]:\n'
            '    print("[]"); sys.exit(0)\n'
            'schema_path = args[args.index("--output-schema") + 1]\n'
            'schema = json.loads(Path(schema_path).read_text())\n'
            'assert Path(schema_path).is_absolute(), schema_path\n'
            'print(json.dumps({"type": "thread.started", "thread_id": "s-rel"}))\n'
            'print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps({"ok": True, "keys": sorted(schema["properties"])})}}))\n'
            'print(json.dumps({"type": "turn.completed", "usage": {}}))\n'
        )
        reader.chmod(0o755)
        schema = json.dumps({'type': 'object', 'properties': {'ok': {'type': 'boolean'}, 'keys': {'type': 'array', 'items': {'type': 'string'}}}, 'required': ['ok', 'keys']})
        proc = subprocess.run(
            [sys.executable, str(RUN_SCRIPT), '--harness', 'codex', '--model', 'fixture',
             '--executable', str(reader), '--cwd', str(other_cwd),
             '--attempt-dir', 'rel-attempt', '--schema', schema, '--prompt', 'go'],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report['structured_output'], {'ok': True, 'keys': ['keys', 'ok']})

    def test_antigravity_omits_deprecated_unsandboxed_and_ignores_stale_structured_output(self):
        """Antigravity commands omit deprecated unsandboxed(*) and ignore stale structured_output without --schema."""
        adapter = get_adapter('antigravity')
        for mode in ('read-only', 'full'):
            cmd, _ = adapter.command(None, {'model': 'claude-sonnet-5-5-low', 'cwd': str(self.tmp), 'mode': mode, 'lean': True})
            settings_raw = cmd[cmd.index('--settings') + 1]
            self.assertNotIn('unsandboxed', settings_raw)

        stream = '\n'.join([
            json.dumps({'event': 'init', 'conversation_id': 'c-resume', 'init': {'model': 'claude-sonnet-5-5-low'}}),
            json.dumps({'event': 'step_update', 'step_update': {'conversation_id': 'c-resume', 'step_type': 'agent_response', 'text_delta': 'APPLE\n'}}),
            json.dumps({'event': 'result', 'result': {
                'conversation_id': 'c-resume', 'status': 'SUCCESS', 'response': 'APPLE\n',
                'structured_output': {'reply': 'STALE_TURN_1'}, 'num_turns': 2, 'usage': {},
            }}),
        ])
        parsed = adapter.parse(stream, 0, 'c-resume', schema_required=False)
        self.assertEqual(parsed.outcome, 'completed')
        self.assertEqual(parsed.text, 'APPLE\n')
        self.assertIsNone(parsed.structured_output)

    def test_antigravity_read_only_prompt_states_missing_tools(self):
        """Given a read-only Antigravity run, when started or resumed, then the prompt keeps the caller's text and ends with the missing-tools notice; every other mode and harness gets its prompt unchanged."""
        capture = self.tmp / 'capture.py'
        capture.write_text(
            '#!/usr/bin/env python3\n'
            'import json, sys\n'
            'if sys.argv[1:4] == ["mcp", "list", "--json"]:\n'
            '    print("[]")\n'
            'else:\n'
            '    sys.stdin.read()\n'
        )
        capture.chmod(0o755)

        def sent(harness, mode, *extra):
            attempt = self.tmp / f'sent-{len(list(self.tmp.iterdir()))}'
            self.run_cli('--harness', harness, '--model', 'fixture', '--executable', str(capture), '--cwd', str(self.tmp),
                         '--mode', mode, '--attempt-dir', str(attempt), '--prompt', '/review the parser\n', *extra)
            return (attempt / 'input.txt').read_text(encoding='utf-8')

        for extra in ((), ('--resume', 'known-session')):
            with self.subTest(extra=extra):
                prompt = sent('antigravity', 'read-only', *extra)
                self.assertTrue(prompt.startswith('/review the parser\n'), prompt)
                notice = prompt.removeprefix('/review the parser\n')
                for fact in ('no shell', 'file search', 'directory listing', 'denied', 'voids', 'read_file', 'web', 'name it in your reply'):
                    self.assertIn(fact, notice)
        for harness in HARNESSES:
            for mode in get_adapter(harness).supported_modes:
                if (harness, mode) != ('antigravity', 'read-only'):
                    with self.subTest(harness=harness, mode=mode):
                        self.assertEqual(sent(harness, mode), '/review the parser\n')

    def test_cursor_rejects_gpt_and_claude_models(self):
        """Given a GPT or Claude model ID in any spelling, when Cursor is checked, then it is refused with the harnesses to use instead; other IDs pass."""
        cursor = get_adapter('cursor')
        for model in ('openai/gpt-6.3-astra', 'gpt5', 'GPT_5', 'opus-5-6', 'claude-sonnet-5-5', 'Sonnet', '5haiku', 'fable-5.1[1m]'):
            with self.subTest(model=model), self.assertRaisesRegex(ValueError, 'Codex.*Claude Code'):
                cursor.check({'model': model})
        for model in ('grok-4.7-high', 'composer-2.5', 'auto', 'octopus-1', 'gptx-2', 'affable-3'):
            with self.subTest(model=model):
                cursor.check({'model': model})
        code, report, _ = self.run_cli('--check', '--harness', 'cursor', '--model', 'gpt-6.3-astra')
        self.assertEqual(code, 2, report)
        self.assertIn('Codex', report['error'])

    def test_confirmed_model_reported_by_claude_only(self):
        """Given a captured run launched with the alias `opus`, when parsed, then `model` is the ID the init event confirmed, on failed and timed-out runs too; without that evidence, and on other harnesses, it is null."""
        stream = self.fixture('claude-alias-stream')
        code, report, _ = self.parse_via_cli('claude', stream)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['model'], 'claude-opus-5-6')
        code, report, _ = self.parse_via_cli('claude', '\n'.join(stream.splitlines()[:-1]), exit_code=1)
        self.assertEqual(report['outcome'], 'failed')
        self.assertEqual(report['model'], 'claude-opus-5-6')
        for name in ('claude-json', 'claude-stream', 'codex-stream', 'antigravity-stream', 'cursor-stream'):
            with self.subTest(name=name):
                code, report, _ = self.parse_via_cli(name.split('-')[0], self.fixture(name))
                self.assertEqual(code, 0, report)
                self.assertIsNone(report['model'])

        replay = self.tmp / 'replay.py'
        replay.write_text(
            '#!/usr/bin/env python3\n'
            'import sys, time\n'
            f'lines = open({str(FIXTURES / "claude-alias-stream.out")!r}).read().splitlines(True)\n'
            'slow = sys.stdin.read() == "slow"\n'
            'sys.stdout.writelines(lines[:-1] if slow else lines)\n'
            'sys.stdout.flush()\n'
            'time.sleep(30 if slow else 0)\n'
        )
        replay.chmod(0o755)
        for prompt, outcome in (('go', 'completed'), ('slow', 'timed_out')):
            with self.subTest(outcome=outcome):
                _, report, _ = self.run_cli('--harness', 'claude', '--model', 'opus', '--executable', str(replay),
                                            '--resume', '00000000-0000-4000-8000-000000000001',
                                            '--cwd', str(self.tmp), '--timeout', '2' if prompt == 'slow' else '10', '--prompt', prompt)
                self.assertEqual(report['outcome'], outcome, report)
                self.assertEqual(report['model'], 'claude-opus-5-6')

    def blocked_stream(self, harness, reply, native=None):
        """One denied tool call, then `reply`, in the harness's own events; `native` is its structured output field."""
        extra = {} if native is None else {'structured_output': native}
        events = {
            'claude': [
                {'type': 'system', 'subtype': 'init', 'session_id': 's1', 'model': 'claude-opus-5-6'},
                {'type': 'result', 'subtype': 'success', 'is_error': False, 'session_id': 's1', 'result': reply,
                 'permission_denials': [{'tool_name': 'Bash', 'tool_input': {'command': 'ls'}}], **extra},
            ],
            'codex': [
                {'type': 'thread.started', 'thread_id': 's1'},
                {'type': 'item.completed', 'item': {'type': 'command_execution', 'status': 'declined', 'command': 'ls'}},
                {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': reply}},
                {'type': 'turn.completed'},
            ],
            'antigravity': [
                {'event': 'init', 'conversation_id': 's1', 'init': {}},
                {'event': 'step_update', 'step_update': {
                    'conversation_id': 's1', 'state': 'ERROR', 'step_type': 'tool', 'tool_name': 'run_command',
                    'tool_info': {'error': {'message': 'permission check failed: Permission denied'}}}},
                {'event': 'step_update', 'step_update': {'conversation_id': 's1', 'state': 'DONE', 'step_type': 'agent_response', 'text_delta': reply}},
                {'event': 'result', 'result': {'conversation_id': 's1', 'status': 'SUCCESS', 'response': reply, 'num_turns': 1, **extra}},
            ],
            'cursor': [
                {'type': 'system', 'subtype': 'init', 'session_id': 's1'},
                {'type': 'tool_call', 'subtype': 'completed', 'session_id': 's1', 'tool_call': {'shellToolCall': {'result': {'rejected': {}}}}},
                {'type': 'assistant', 'session_id': 's1', 'message': {'content': [{'type': 'text', 'text': reply}]}},
                {'type': 'result', 'subtype': 'success', 'is_error': False, 'session_id': 's1', 'result': reply},
            ],
        }[harness]
        return '\n'.join(json.dumps(e) for e in events)

    def test_blocked_turn_keeps_session_text_and_structured_reply(self):
        """Given a turn with a denied tool call and a usable reply, when parsed, then it stays blocked yet keeps the session, text and, if a schema was requested, the parsed reply; an unparsable reply changes nothing else."""
        reply = '{"text":"ok"}'
        for harness in HARNESSES:
            for text, schema_required, expected in ((reply, True, {'text': 'ok'}), (reply, False, None), ('prose', True, None), ('', True, None)):
                with self.subTest(harness=harness, text=text, schema_required=schema_required):
                    code, report, _ = self.parse_via_cli(harness, self.blocked_stream(harness, text), schema_required=schema_required)
                    self.assertEqual(code, 1)
                    self.assertEqual((report['outcome'], report['error_kind']), ('blocked', 'permission_denied'))
                    self.assertTrue(report['permission_notices'])
                    self.assertEqual(report['session_id'], 's1')
                    self.assertEqual(report['text'], text)
                    self.assertEqual(report['structured_output'], expected)

        # Claude can hold the reply only in structured_output; Antigravity can wrap it twice.
        for harness, native in (('claude', {'text': 'ok'}), ('antigravity', {'text': reply})):
            with self.subTest(harness=harness, native=native):
                _, report, _ = self.parse_via_cli(harness, self.blocked_stream(harness, '', native), schema_required=True)
                self.assertEqual(report['outcome'], 'blocked')
                self.assertEqual(report['structured_output'], {'text': 'ok'})

        # Antigravity can stop after the denial without a result event.
        cut = '\n'.join(self.blocked_stream('antigravity', 'partial answer').splitlines()[:-1])
        _, report, _ = self.parse_via_cli('antigravity', cut, exit_code=1)
        self.assertEqual((report['outcome'], report['session_id'], report['text']), ('blocked', 's1', 'partial answer'))

    def test_blocked_reply_outside_schema_is_not_structured_output(self):
        """Given a blocked reply that parses but breaks the schema, when finalized, then the outcome stays blocked, the text is kept and structured_output is null."""
        schema = {'type': 'object', 'required': ['approved']}
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                result = finalize_result(get_adapter(harness), self.blocked_stream(harness, '{"text":"ok"}'), '', 0, None, schema=schema)
                self.assertEqual((result.outcome, result.error_kind), ('blocked', 'permission_denied'))
                self.assertEqual(result.text, '{"text":"ok"}')
                self.assertIsNone(result.structured_output)

    def test_blocked_reply_only_in_structured_output_survives_a_schema_failure(self):
        """Given a blocked turn whose only reply is a structured one that breaks the schema, when finalized, then its content is the text and structured_output is null; a text the harness did give is left alone."""
        schema = {'type': 'object', 'required': ['text', 'approved']}
        native = {'text': 'partial objections \u2014 two'}
        for harness in ('claude', 'antigravity'):
            for text in ('', ' \n', 'narration'):
                with self.subTest(harness=harness, text=text):
                    result = finalize_result(get_adapter(harness), self.blocked_stream(harness, text, native), '', 0, None, schema=schema)
                    self.assertEqual((result.outcome, result.error_kind), ('blocked', 'permission_denied'))
                    self.assertIsNone(result.structured_output)
                    if text.strip():
                        self.assertEqual(result.text, text)
                    else:
                        self.assertEqual(json.loads(result.text), native)

    def test_antigravity_empty_response_does_not_hide_streamed_text(self):
        """Given streamed reply text and a result event whose response is empty, when parsed, blocked or completed, then the text is the streamed one; a nonempty response still wins."""
        for reply, response, expected in (('partial answer', '', 'partial answer'), ('partial answer', ' \n', 'partial answer'),
                                          ('draft', 'final', 'final'), ('', '', '')):
            events = [json.loads(line) for line in self.blocked_stream('antigravity', reply).splitlines()]
            events[-1]['result']['response'] = response
            for outcome, stream in (('blocked', events), ('completed', [events[0], *events[2:]])):
                with self.subTest(reply=reply, response=response, outcome=outcome):
                    _, report, _ = self.parse_via_cli('antigravity', '\n'.join(map(json.dumps, stream)))
                    self.assertEqual((report['outcome'], report['text']), (outcome, expected))

    def test_timed_out_run_reports_activity_from_a_cut_stream(self):
        """Given a stream cut off by the timeout, when it shows work begun, holds a half-written event or holds nothing, then had_activity is true; when it shows only the session opening, it is false."""
        opened = {'claude': {'type': 'system', 'subtype': 'init', 'session_id': 's1', 'model': 'claude-opus-5-6'},
                  'codex': {'type': 'thread.started', 'thread_id': 's1'}}
        begun = {'claude': {'type': 'assistant', 'message': {'content': []}},
                 'codex': {'type': 'item.started', 'item': {'type': 'command_execution', 'command': 'make', 'status': 'in_progress'}}}
        cases = []
        for harness in opened:
            first, second = json.dumps(opened[harness]) + '\n', json.dumps(begun[harness]) + '\n'
            cases += [(harness, first, False), (harness, first + second, True), (harness, first + second[:20], True),
                      (harness, first + second + second[:20], True), (harness, '', True)]

        def timed_out(numbered):
            number, (harness, stream, _) = numbered
            hang = self.tmp / f'hang-{number}.py'
            hang.write_text('#!/usr/bin/env python3\nimport sys, time\n'
                            'if sys.argv[1:4] == ["mcp", "list", "--json"]:\n    print("[]"); sys.exit(0)\n'
                            f'sys.stdout.write({stream!r}); sys.stdout.flush()\ntime.sleep(30)\n')
            hang.chmod(0o755)
            return self.run_cli('--harness', harness, '--model', 'fixture', '--executable', str(hang),
                                '--cwd', str(self.tmp), '--timeout', '3', '--prompt', 'go')[1]

        with ThreadPoolExecutor(len(cases)) as pool:
            for (harness, stream, expected), report in zip(cases, pool.map(timed_out, enumerate(cases))):
                with self.subTest(harness=harness, stream=stream):
                    self.assertEqual((report['outcome'], report['had_activity']), ('timed_out', expected), report)
                    if harness == 'claude' and stream:
                        self.assertEqual(report['model'], 'claude-opus-5-6')


if __name__ == '__main__':
    unittest.main()
