"""Subprocess bridge from panel to spawn-agent/scripts/run.py."""
import asyncio
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

from .base import Handle, Terminal, atomic_json, structured

PROTOCOL_VERSION = 1
VALID_OUTCOMES = ('completed', 'failed', 'blocked', 'session_unavailable', 'timed_out', 'indeterminate')

CLAUDE_PANEL_SYSTEM_PROMPT = (
    'Work within declared capabilities. Modify only your own working copy when authorized; '
    'preserve source evidence and peer artifacts. After reveal, read peer evidence through '
    'runner-captured artifacts.files and artifacts.patch references. Bash starts in your '
    'working_directory; run commands there. Use file tools for inspection and edits. Keep Bash '
    'commands simple: put multiline code, loops or Unicode test data in a script in your '
    'artifact_directory and run it with a task-appropriate executable, never in Bash -c '
    'arguments or heredocs. Do not commit, push or publish. Return only the requested JSON.'
)

GLOBAL_SKILL_ROOTS = (
    '~/.agents/skills',
    '~/.claude/skills',
    '~/.codex/skills',
    '~/.gemini/skills',
    '~/.cursor/skills',
)

HARNESS_SPECS = {
    'claude': {
        'settings_keys': {'model', 'effort', 'max_turns', 'max_budget_usd', 'executable', 'prompt_cache_ttl'},
        'idle_seconds': 300,
    },
    'codex': {
        'settings_keys': {'model', 'effort', 'executable'},
        'idle_seconds': 600,
    },
    'antigravity': {
        'settings_keys': {'model', 'effort', 'executable'},
        'idle_seconds': 600,
    },
    'cursor': {
        'settings_keys': {'model', 'executable'},
        'idle_seconds': 600,
    },
}

_VERIFIED_RUNNERS = {}


def _runner_path(skill_dir):
    return Path(skill_dir).expanduser() / 'scripts' / 'run.py'


def _verify_runner(run_py, harness=None):
    key = str(run_py)
    cached = _VERIFIED_RUNNERS.get(key)
    if cached is None:
        try:
            proc = subprocess.run(
                [sys.executable, str(run_py), '--protocol-version'],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError(f'Cannot execute spawn-agent runner at {run_py}: {exc}') from exc
        if proc.returncode != 0:
            raise ValueError(
                f'Incompatible spawn-agent runner at {run_py}: exit {proc.returncode}: {proc.stderr.strip()[:200]}'
            )
        try:
            info = json.loads(proc.stdout)
        except ValueError as exc:
            raise ValueError(f'Incompatible spawn-agent runner at {run_py}: invalid protocol response') from exc
        if not isinstance(info, dict) or info.get('protocol_version') != PROTOCOL_VERSION:
            raise ValueError(
                f'Incompatible spawn-agent protocol version at {run_py}: '
                f"expected {PROTOCOL_VERSION}, got {info.get('protocol_version')!r}"
            )
        cached = set(info.get('harnesses') or ())
        _VERIFIED_RUNNERS[key] = cached
    if harness and harness not in cached:
        raise ValueError(f'spawn-agent runner at {run_py} does not support harness {harness!r}')
    return run_py


def find_spawn_agent_runner(explicit_dir=None, *, harness=None):
    """Locate and verify spawn-agent/scripts/run.py.

    An explicit directory or SPAWN_AGENT_DIR fails immediately if invalid rather than falling back.
    """
    override = explicit_dir or os.environ.get('SPAWN_AGENT_DIR')
    if override:
        candidate = _runner_path(override)
        if not candidate.is_file():
            raise ValueError(
                f'spawn-agent runner not found at {candidate} '
                f'(from {"--spawn-agent-dir" if explicit_dir else "SPAWN_AGENT_DIR"})'
            )
        return _verify_runner(candidate, harness=harness)

    candidates = []
    raw_here = Path(__file__)
    if len(raw_here.parents) > 3:
        candidates.append(raw_here.parents[3] / 'spawn-agent' / 'scripts' / 'run.py')
    resolved_here = raw_here.resolve()
    if len(resolved_here.parents) > 3:
        candidates.append(resolved_here.parents[3] / 'spawn-agent' / 'scripts' / 'run.py')
    for root in GLOBAL_SKILL_ROOTS:
        candidates.append(_runner_path(Path(root) / 'spawn-agent'))

    seen = set()
    for candidate in candidates:
        marker = str(candidate)
        if marker in seen:
            continue
        seen.add(marker)
        if candidate.is_file():
            return _verify_runner(candidate, harness=harness)

    raise ValueError(
        'spawn-agent skill not found; install spawn-agent alongside panel or set --spawn-agent-dir / SPAWN_AGENT_DIR'
    )


def _rewrite_codex_schema(schema):
    """Panel's free-form data field travels as a JSON-encoded string under Codex strict schemas."""
    copy = json.loads(json.dumps(schema))
    props = copy.get('properties')
    if isinstance(props, dict) and 'data' in props and props['data'].get('type') == 'object':
        props['data'] = {
            'type': 'string',
            'description': 'A JSON object encoded as a string; "{}" when the brief requests no structured data',
        }
    return copy


def _claude_delegated_work_pending(attempt_dir):
    """True while a subagent the Claude participant launched has not returned its result."""
    launched, returned = set(), set()
    stdout = Path(attempt_dir) / 'stdout'
    if not stdout.exists():
        return False
    for line in stdout.read_text(errors='replace').splitlines():
        if '"parent_tool_use_id":null' not in line.replace(' ', ''):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        for part in (event.get('message') or {}).get('content') or []:
            if not isinstance(part, dict):
                continue
            if event.get('type') == 'assistant' and part.get('type') == 'tool_use' and part.get('name') in ('Agent', 'Task'):
                launched.add(part.get('id'))
            elif event.get('type') == 'user' and part.get('type') == 'tool_result':
                returned.add(part.get('tool_use_id'))
    return bool(launched - returned)


def _group_is_dead(pgid):
    try:
        os.killpg(pgid, 0)
        return False
    except ProcessLookupError:
        return True
    except PermissionError:
        return False


class SpawnAgentAdapter:
    """Adapter delegating native harness execution to spawn-agent/scripts/run.py via subprocess."""

    def __init__(self, harness, spawn_agent_dir=None):
        if harness not in HARNESS_SPECS:
            raise ValueError(f'Unsupported bundled harness: {harness}')
        self.harness = harness
        self.spawn_agent_dir = spawn_agent_dir
        self.settings_keys = set(HARNESS_SPECS[harness]['settings_keys'])
        self.idle_seconds = HARNESS_SPECS[harness]['idle_seconds']
        if harness == 'claude':
            self.delegated_work_pending = _claude_delegated_work_pending

    def runner(self):
        return find_spawn_agent_runner(self.spawn_agent_dir, harness=self.harness)

    def _mode(self, settings):
        capabilities = settings.get('capabilities') or {}
        return 'full' if capabilities.get('full_tools') or capabilities.get('workspace_write') else 'read-only'

    def _base_argv(self, run_py, session_id, settings, *, include_attempt=True, schema_path=None):
        capabilities = settings.get('capabilities') or {}
        mode = self._mode(settings)
        argv = [
            sys.executable, str(run_py),
            '--harness', self.harness,
            '--model', settings['model'],
            '--mode', mode,
        ]
        if settings.get('cwd'):
            argv += ['--cwd', str(settings['cwd'])]
        argv += ['--web' if capabilities.get('web', True) else '--no-web']
        if settings.get('effort'):
            argv += ['--effort', str(settings['effort'])]
        for directory in settings.get('read_dirs') or ():
            argv += ['--read-dir', str(directory)]
        if settings.get('scratch_dir'):
            argv += ['--scratch-dir', str(settings['scratch_dir'])]
        if settings.get('executable'):
            argv += ['--executable', str(settings['executable'])]
        if self.harness == 'claude':
            argv += ['--append-system-prompt', CLAUDE_PANEL_SYSTEM_PROMPT]
            if settings.get('max_turns') is not None:
                argv += ['--max-turns', str(settings['max_turns'])]
            if settings.get('max_budget_usd') is not None:
                argv += ['--max-budget-usd', str(settings['max_budget_usd'])]
            if settings.get('prompt_cache_ttl'):
                argv += ['--prompt-cache-ttl', str(settings['prompt_cache_ttl'])]
        if schema_path is not None:
            argv += ['--schema', str(schema_path)]
        if session_id:
            argv += ['--resume', session_id]
        if include_attempt and settings.get('attempt_dir'):
            argv += ['--attempt-dir', str(settings['attempt_dir']), '--inherit-process-group']
        return argv

    def check(self, settings):
        run_py = self.runner()
        argv = self._base_argv(run_py, None, settings, include_attempt=False) + ['--check']
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        if proc.returncode != 0:
            message = proc.stderr.strip() or proc.stdout.strip()
            try:
                data = json.loads(proc.stdout)
                if isinstance(data, dict) and data.get('error'):
                    message = data['error']
            except ValueError:
                pass
            raise ValueError(message or f'Preflight check failed for {self.harness}')

    def _to_terminal(self, data, *, allow_legacy=False):
        if not isinstance(data, dict):
            return Terminal(None, outcome='indeterminate', error='spawn-agent envelope is not a JSON object')
        if allow_legacy and 'raw_text' in data and 'protocol_version' not in data:
            valid_legacy = {'session_id', 'raw_text', 'block', 'exit_status', 'usage', 'outcome', 'error',
                            'error_kind', 'had_activity', 'confirmed_inactive'}
            if not set(data) <= valid_legacy or data.get('outcome') not in VALID_OUTCOMES:
                return Terminal(None, outcome='indeterminate', error='corrupt legacy terminal.json record')
            return Terminal(**data)

        required_keys = {'protocol_version', 'harness', 'outcome', 'session_id', 'exit_status', 'text', 'structured_output', 'usage', 'error'}
        missing = required_keys - set(data)
        if missing:
            return Terminal(None, outcome='indeterminate', error=f'incomplete spawn-agent envelope; missing: {", ".join(sorted(missing))}')
        if type(data.get('protocol_version')) is not int or data['protocol_version'] != PROTOCOL_VERSION:
            return Terminal(
                None,
                outcome='indeterminate',
                error=f"unexpected spawn-agent protocol_version: {data.get('protocol_version')!r}",
            )
        if data.get('harness') != self.harness:
            return Terminal(
                None,
                outcome='indeterminate',
                error=f"spawn-agent harness mismatch: expected {self.harness!r}, got {data.get('harness')!r}",
            )
        outcome = data.get('outcome')
        if outcome not in VALID_OUTCOMES:
            return Terminal(None, outcome='indeterminate', error=f'invalid spawn-agent outcome: {outcome!r}')

        session_id = data.get('session_id')
        if session_id is not None and not isinstance(session_id, str):
            return Terminal(None, outcome='indeterminate', error='invalid session_id type in spawn-agent envelope')
        exit_status = data.get('exit_status')
        if exit_status is not None and type(exit_status) is not int:
            return Terminal(session_id, outcome='indeterminate', error='invalid exit_status type in spawn-agent envelope')
        raw_text = data.get('text')
        if not isinstance(raw_text, str):
            return Terminal(session_id, outcome='indeterminate', error='invalid text type in spawn-agent envelope')
        error = data.get('error')
        if not isinstance(error, str):
            return Terminal(session_id, outcome='indeterminate', error='invalid error type in spawn-agent envelope')
        usage = data.get('usage')
        if not isinstance(usage, dict):
            return Terminal(session_id, outcome='indeterminate', error='invalid usage type in spawn-agent envelope')
        block = data.get('structured_output')
        if block is not None and not isinstance(block, dict):
            return Terminal(session_id, outcome='indeterminate', error='invalid structured_output type in spawn-agent envelope')
        error_kind = data.get('error_kind')
        if error_kind is not None and not isinstance(error_kind, str):
            return Terminal(session_id, outcome='indeterminate', error='invalid error_kind type in spawn-agent envelope')
        had_activity = data.get('had_activity', False)
        if type(had_activity) is not bool:
            return Terminal(session_id, outcome='indeterminate', error='invalid had_activity type in spawn-agent envelope')
        confirmed_inactive = data.get('confirmed_inactive')
        if confirmed_inactive is not None and type(confirmed_inactive) is not bool:
            return Terminal(session_id, outcome='indeterminate', error='invalid confirmed_inactive type in spawn-agent envelope')

        if confirmed_inactive is False:
            return Terminal(
                session_id=session_id,
                raw_text=raw_text,
                block=None,
                exit_status=exit_status,
                usage=usage,
                outcome='indeterminate',
                error=error or 'spawn-agent could not confirm process termination',
                error_kind=error_kind,
                had_activity=had_activity,
                confirmed_inactive=False,
            )

        if outcome == 'timed_out':
            outcome = 'failed'

        if outcome == 'completed':
            if exit_status != 0:
                return Terminal(
                    session_id, raw_text=raw_text, block=None, exit_status=exit_status,
                    usage=usage, outcome='indeterminate',
                    error=f'inconsistent completed envelope with exit_status={exit_status!r}',
                    had_activity=had_activity, confirmed_inactive=confirmed_inactive,
                )
            if not isinstance(session_id, str) or not session_id:
                return Terminal(
                    None, raw_text=raw_text, block=None, exit_status=exit_status,
                    usage=usage, outcome='indeterminate',
                    error='inconsistent completed envelope without session_id',
                    had_activity=had_activity, confirmed_inactive=confirmed_inactive,
                )
            if block is None and not raw_text.strip():
                return Terminal(
                    session_id, raw_text=raw_text, block=None, exit_status=exit_status,
                    usage=usage, outcome='indeterminate',
                    error='inconsistent completed envelope with neither structured_output nor text',
                    had_activity=had_activity, confirmed_inactive=confirmed_inactive,
                )
            if not isinstance(block, dict):
                try:
                    block = structured(raw_text)
                except ValueError as exc:
                    return Terminal(
                        session_id, raw_text=raw_text, block=None, exit_status=exit_status,
                        usage=usage, outcome='failed', error=f'Expected structured JSON response: {exc}',
                        error_kind='invalid_output', had_activity=had_activity,
                        confirmed_inactive=confirmed_inactive,
                    )
            if self.harness == 'codex' and isinstance(block.get('data'), str):
                try:
                    decoded = json.loads(block['data'])
                    if not isinstance(decoded, dict):
                        raise ValueError('decoded data must be a JSON object')
                    block = dict(block, data=decoded)
                except ValueError as exc:
                    return Terminal(
                        session_id, raw_text=raw_text, block=None, exit_status=exit_status,
                        usage=usage, outcome='failed', error=f'Invalid Codex data JSON: {exc}',
                        error_kind='invalid_output', had_activity=had_activity,
                        confirmed_inactive=confirmed_inactive,
                    )
        return Terminal(
            session_id=session_id,
            raw_text=raw_text,
            block=block if isinstance(block, dict) else None,
            exit_status=exit_status,
            usage=usage,
            outcome=outcome,
            error=error,
            error_kind=error_kind,
            had_activity=had_activity,
            confirmed_inactive=confirmed_inactive,
        )

    def start(self, prompt, settings):
        return self._start(None, prompt, settings)

    def resume(self, session_id, prompt, settings):
        return self._start(session_id, prompt, settings)

    def _start(self, session_id, prompt, settings):
        handle = Handle()
        handle.completion = asyncio.create_task(self._execute(handle, session_id, prompt, settings))
        return handle

    async def _execute(self, handle, session_id, prompt, settings):
        attempt = Path(settings['attempt_dir'])
        attempt.mkdir(parents=True, exist_ok=True)
        try:
            run_py = self.runner()
            if handle.stopping:
                result = Terminal(session_id, outcome='failed', error='cancelled before launch',
                                  error_kind='cancelled', confirmed_inactive=True)
                atomic_json(attempt / 'terminal.json', {
                    'protocol_version': PROTOCOL_VERSION,
                    'outcome': result.outcome,
                    'harness': self.harness,
                    'session_id': session_id,
                    'exit_status': None,
                    'text': '',
                    'structured_output': None,
                    'usage': {},
                    'error': result.error,
                    'error_kind': result.error_kind,
                    'had_activity': False,
                    'confirmed_inactive': True,
                })
                return result
            schema_path = None
            if settings.get('schema'):
                schema = _rewrite_codex_schema(settings['schema']) if self.harness == 'codex' else settings['schema']
                schema_path = attempt / 'panel-schema.json'
                schema_path.write_text(json.dumps(schema, ensure_ascii=False), encoding='utf-8')
            argv = self._base_argv(run_py, session_id, settings, include_attempt=True, schema_path=schema_path)
            if handle.stopping:
                return Terminal(session_id, outcome='failed', error='cancelled before launch',
                                error_kind='cancelled', confirmed_inactive=True)
            handle.process = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
            if handle.stopping:
                confirmed = await self._terminate(handle)
                return Terminal(session_id, outcome='failed' if confirmed else 'indeterminate',
                                error='cancelled', error_kind='cancelled', confirmed_inactive=confirmed)
            raw_out, raw_err = await handle.process.communicate(prompt.encode('utf-8'))
            # Confirm the supervisor-owned process group has no surviving descendants after run.py exits.
            group_inactive = _group_is_dead(handle.process.pid)
            if not group_inactive:
                group_inactive = await self._terminate(handle)
            if raw_err:
                sys.stderr.write(raw_err.decode('utf-8', errors='replace'))
                sys.stderr.flush()
            if not group_inactive:
                indet = Terminal(
                    session_id,
                    outcome='indeterminate',
                    exit_status=handle.process.returncode,
                    error='descendant processes remained active after spawn-agent runner exited',
                    confirmed_inactive=False,
                    had_activity=True,
                )
                atomic_json(attempt / 'terminal.json', {
                    'protocol_version': PROTOCOL_VERSION,
                    'outcome': 'indeterminate',
                    'harness': self.harness,
                    'session_id': session_id,
                    'exit_status': handle.process.returncode,
                    'text': '',
                    'structured_output': None,
                    'usage': {},
                    'error': indet.error,
                    'error_kind': 'harness_error',
                    'had_activity': True,
                    'confirmed_inactive': False,
                })
                return indet
            text_out = raw_out.decode('utf-8', errors='replace').strip()
            if not text_out:
                recovered = self.recover(attempt)
                if recovered.outcome != 'indeterminate':
                    recovered.confirmed_inactive = True
                    return recovered
                return Terminal(
                    session_id,
                    outcome='indeterminate',
                    exit_status=handle.process.returncode,
                    error='spawn-agent runner exited without a normalized result; effects may be incomplete',
                    confirmed_inactive=True,
                )
            try:
                data = json.loads(text_out)
            except ValueError as exc:
                recovered = self.recover(attempt)
                if recovered.outcome != 'indeterminate':
                    recovered.confirmed_inactive = True
                    return recovered
                return Terminal(
                    session_id,
                    outcome='indeterminate',
                    exit_status=handle.process.returncode,
                    error=f'Malformed spawn-agent wrapper output: {exc}',
                    confirmed_inactive=True,
                )
            result = self._to_terminal(data, allow_legacy=False)
            if result.confirmed_inactive is None:
                result.confirmed_inactive = True
            return result
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if handle.process is not None and (handle.process.returncode is None or not _group_is_dead(handle.process.pid)):
                confirmed = await self._terminate(handle)
                return Terminal(
                    session_id,
                    outcome='indeterminate',
                    error=f'{type(exc).__name__}: {exc}; invocation failed after launch, effects may be incomplete',
                    confirmed_inactive=confirmed,
                    had_activity=True,
                )
            return Terminal(session_id, outcome='failed', error=f'{type(exc).__name__}: {exc}', confirmed_inactive=True)

    async def _terminate(self, handle):
        process = handle.process
        if process is None:
            return True
        if process.returncode is not None and _group_is_dead(process.pid):
            return True
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                return True
            await asyncio.sleep(0.1)
            try:
                await asyncio.wait_for(asyncio.shield(process.wait()), 1.5)
            except asyncio.TimeoutError:
                continue
            if _group_is_dead(process.pid):
                return True
        return _group_is_dead(process.pid)

    async def cancel(self, handle):
        handle.stopping = True
        if handle.completion.done() and (handle.process is None or handle.process.returncode is not None):
            return True
        confirmed = await self._terminate(handle)
        try:
            await asyncio.wait_for(asyncio.shield(handle.completion), 4)
        except asyncio.TimeoutError:
            return False
        return await self._terminate(handle) and confirmed

    def recover(self, attempt_dir):
        attempt = Path(attempt_dir)
        terminal_path = attempt / 'terminal.json'
        if terminal_path.exists():
            data = json.loads(terminal_path.read_text(encoding='utf-8'))
            return self._to_terminal(data, allow_legacy=True)
        if (attempt / 'exit.json').exists() and (attempt / 'stdout').exists():
            run_py = self.runner()
            proc = subprocess.run(
                [sys.executable, str(run_py), '--parse-attempt', str(attempt), '--harness', self.harness],
                capture_output=True,
                text=True,
                timeout=15,
            )
            data = json.loads(proc.stdout)
            return self._to_terminal(data, allow_legacy=False)
        return Terminal(None, outcome='indeterminate', error='No durable completion evidence; invocation may have executed')
