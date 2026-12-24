"""Codex CLI (`codex exec`) headless adapter."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from .base import HarnessAdapter, RunResult

CODEX_DENIAL_MARKERS = ('permission denied', 'approval denied', 'sandbox denied', 'rejected by policy')
SAFE_MCP_KEY = re.compile(r'^[A-Za-z0-9_-]+$')


def effective_enabled_mcp_servers(executable='codex', cwd=None):
    """Query Codex's own effective MCP server list so only truly loaded, enabled servers are disabled."""
    resolved = executable if Path(executable).is_file() else shutil.which(executable)
    if not resolved:
        raise ValueError(f'Cannot query Codex MCP configuration: executable {executable!r} not found')
    run_cwd = os.path.abspath(cwd) if cwd and Path(cwd).is_dir() else None
    try:
        proc = subprocess.run(
            [resolved, 'mcp', 'list', '--json'],
            cwd=run_cwd,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f'Cannot query effective Codex MCP configuration for read-only mode: {exc}') from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:200]
        raise ValueError(f'codex mcp list --json failed (exit {proc.returncode}): {detail}')
    try:
        servers = json.loads(proc.stdout)
    except ValueError as exc:
        raise ValueError(f'Invalid JSON from codex mcp list --json: {exc}') from exc
    if not isinstance(servers, list):
        raise ValueError('Unexpected response from codex mcp list --json (expected a list)')
    enabled = []
    for entry in servers:
        if not isinstance(entry, dict):
            raise ValueError('Unexpected server entry from codex mcp list --json')
        is_enabled = entry.get('enabled')
        if type(is_enabled) is not bool:
            raise ValueError(f'Malformed enabled field in codex mcp list --json entry: {is_enabled!r}')
        if is_enabled:
            name = entry.get('name')
            if not isinstance(name, str) or not name:
                raise ValueError('Enabled Codex MCP server entry is missing a valid name')
            if not SAFE_MCP_KEY.fullmatch(name):
                raise ValueError(
                    f'Cannot disable enabled Codex MCP server {name!r} via -c in read-only mode; '
                    'rename or disable it in Codex configuration first'
                )
            if name not in enabled:
                enabled.append(name)
    return enabled


class CodexAdapter(HarnessAdapter):
    name = 'codex'
    supported_modes = ('read-only', 'edit', 'full', 'bypass')
    settings_keys = {'model', 'effort', 'executable'}

    def check(self, settings):
        super().check(settings)
        if settings.get('allow'):
            raise ValueError('Codex does not support per-tool --allow rules; use --mode and --scratch-dir')
        if settings.get('mode', 'read-only') == 'read-only':
            effective_enabled_mcp_servers(settings.get('executable', 'codex'), settings.get('cwd'))

    def session_unavailable(self, stderr, session_id):
        return bool(re.fullmatch(
            r'(?:Error: )?no rollout found for thread id[: ]+' + re.escape(session_id) + r'\.?',
            stderr.strip(),
            re.IGNORECASE,
        ))

    def command(self, session_id, settings):
        self.check(settings)
        mode = settings.get('mode', 'read-only')
        web_enabled = settings.get('web', True)
        lean = bool(settings.get('lean'))
        executable = settings.get('executable', 'codex')
        command = [executable, 'exec']
        if session_id:
            command += ['resume']
        command += ['--model', settings['model']]
        if mode == 'bypass':
            command += ['--dangerously-bypass-approvals-and-sandbox']
        else:
            command += ['-c', 'approval_policy="never"']
        command += ['--strict-config', '--json', '--skip-git-repo-check']
        if mode != 'bypass':
            sandbox = 'read-only' if mode == 'read-only' else 'workspace-write'
            if session_id:
                command += ['-c', 'sandbox_mode=' + json.dumps(sandbox)]
            else:
                command += ['--cd', settings['cwd'], '--sandbox', sandbox]
            if mode in ('edit', 'full') and settings.get('scratch_dir'):
                command += ['-c', 'sandbox_workspace_write.writable_roots=' + json.dumps([settings['scratch_dir']])]
        elif not session_id:
            command += ['--cd', settings['cwd']]
        if mode == 'read-only':
            for server in effective_enabled_mcp_servers(executable, settings.get('cwd')):
                command += ['-c', f'mcp_servers.{server}.enabled=false']
        command += ['-c', 'web_search=' + json.dumps('live' if web_enabled else 'disabled')]
        if settings.get('effort'):
            command += ['-c', 'model_reasoning_effort=' + json.dumps(settings['effort'])]
        if lean:
            command += ['--disable', 'memories', '-c', 'skills.include_instructions=false']
        if settings.get('schema'):
            schema_path = Path(os.path.abspath(settings['attempt_dir'])) / 'schema.json'
            schema_path.parent.mkdir(parents=True, exist_ok=True)
            schema_path.write_text(json.dumps(settings['schema'], ensure_ascii=False), encoding='utf-8')
            command += ['--output-schema', str(schema_path)]
        if session_id:
            command += [session_id]
        command += ['-']
        return command, session_id

    def is_reply(self, event):
        item = event.get('item') or {}
        return item.get('type') == 'agent_message' and bool(item.get('text'))

    def parse(self, output, code, session_id, *, stderr='', schema_required=False):
        result = RunResult(harness=self.name, session_id=session_id, exit_status=code)
        try:
            if not output.strip():
                raise ValueError('stdout is empty')
            events = []
            for lineno, line in enumerate(output.splitlines(), 1):
                if not line.strip():
                    continue
                item = json.loads(line)
                if not isinstance(item, dict):
                    raise ValueError(f'line {lineno} is not a JSON object')
                events.append(item)
            if not events:
                raise ValueError('stdout holds no events')
            terminals = []
            texts = []
            denials = []
            turn_errors = []
            observed_session = None
            for event in events:
                kind = event.get('type')
                item = event.get('item') if isinstance(event.get('item'), dict) else {}
                error = event.get('error') if isinstance(event.get('error'), dict) else {}
                item_error = item.get('error') if isinstance(item.get('error'), dict) else {}
                if kind in ('item.started', 'item.completed', 'item.updated', 'turn.completed'):
                    result.had_activity = True
                err_code = error.get('code') or item_error.get('code')
                denied = err_code in ('permission_denied', 'approval_denied', 'sandbox_denied')
                if item:
                    if item.get('status') in ('declined', 'denied'):
                        denied = True
                    elif item.get('type') == 'command_execution' and item.get('status') == 'failed':
                        output_text = str(item.get('aggregated_output', '')).lower()
                        if any(marker in output_text for marker in CODEX_DENIAL_MARKERS):
                            denied = True
                if denied:
                    detail = item.get('command') or item.get('title') or error or item
                    denials.append(f"{item.get('type') or kind}: {json.dumps(detail, ensure_ascii=False)[:200]}")
                if kind == 'thread.started':
                    known = event.get('thread_id')
                    if not isinstance(known, str) or not known:
                        raise ValueError('thread.started carries an invalid thread_id')
                    if session_id and known != session_id:
                        raise ValueError('resume returned a different session ID')
                    if observed_session and known != observed_session:
                        raise ValueError('conflicting thread.started session IDs in stream')
                    observed_session = known
                    result.session_id = known
                elif kind in ('turn.failed', 'error'):
                    if not denied:
                        raw_err = event.get('error') or event.get('message') or event
                        if isinstance(raw_err, dict) and isinstance(raw_err.get('message'), str):
                            detail = raw_err['message'][:300]
                        else:
                            detail = json.dumps(raw_err, ensure_ascii=False)[:300]
                        turn_errors.append(f'{kind}: {detail}')
                elif kind == 'turn.completed':
                    terminals.append(event)
                    result.usage = event.get('usage') if isinstance(event.get('usage'), dict) else {}
                elif kind == 'item.completed' and item.get('type') == 'agent_message':
                    msg_text = item.get('text')
                    if not isinstance(msg_text, str):
                        raise ValueError('agent_message text must be a string')
                    texts.append(msg_text)
            result.text = texts[-1] if texts else ''
            if denials:
                return self.block(result, denials, 'Native tool permission denied; see captured output',
                                  schema_required=schema_required)
            if turn_errors:
                result.error = f"Codex reported {'; '.join(turn_errors)}"
                return result
            if code != 0:
                result.error = f'Codex exited with status {code}'
                return result
            if len(terminals) != 1:
                raise ValueError(f'stream holds {len(terminals)} terminal turn.completed events')
            if events[-1] is not terminals[0]:
                raise ValueError('stream continues after its terminal turn.completed event')
            if not observed_session:
                raise ValueError('stream carries no thread.started event with a string thread_id')
            if not texts:
                raise ValueError('stream carries no agent_message')
            if schema_required:
                result.structured_output = self.structured_reply(result.text)
            result.outcome = 'completed'
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            result.error = f'Invalid Codex terminal output: {exc}'
            if not result.error_kind:
                result.error_kind = 'invalid_output'
        return result
