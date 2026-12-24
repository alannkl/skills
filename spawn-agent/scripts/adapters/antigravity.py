"""Google Antigravity CLI (`agy`) headless adapter."""
import json
from pathlib import Path
import re

from .base import DENIAL_PATTERN, HarnessAdapter, RunResult, structured

SKILL_ROOTS = ('~/.agents/skills', '~/.gemini/skills', '~/.claude/skills')
AGY_READ_ONLY_ALLOW_PATTERN = re.compile(r'^(?:read_file|read_url)\([^)]+\)$')
# The init event lists tools a read-only session cannot use, so the model tries them unless told. It also calls the
# file reader view_file; the name that works is read_file.
READ_ONLY_NOTICE = (
    '\n\nRunner notice: this session has no shell, file search or directory listing, even if such tools are listed. '
    'A command call is denied and voids the run. Read files by path with read_file; the web stays available. '
    'If you need a path you were not given, name it in your reply.\n'
)


def skill_roots(home=None):
    roots = []
    for root in SKILL_ROOTS:
        path = Path(root.replace('~', home, 1)) if home else Path(root).expanduser()
        if path.is_dir() and str(path) not in roots:
            roots.append(str(path))
    return roots


class AntigravityAdapter(HarnessAdapter):
    name = 'antigravity'
    supported_modes = ('read-only', 'edit', 'full', 'bypass')
    settings_keys = {'model', 'effort', 'executable'}

    def check(self, settings):
        super().check(settings)
        if settings.get('web') is False:
            raise ValueError('Antigravity has no per-run switch that disables web search; run with web enabled')
        if settings.get('mode', 'read-only') == 'read-only':
            for rule in settings.get('allow') or ():
                if not AGY_READ_ONLY_ALLOW_PATTERN.fullmatch(rule.strip()):
                    raise ValueError(
                        f'--allow {rule!r} is not permitted in antigravity --mode read-only; '
                        'only read_file(...) and read_url(...) rules are allowed'
                    )

    def prepare_prompt(self, prompt, settings):
        # Appended, so a prompt that opens with a slash command still does.
        if settings.get('mode', 'read-only') == 'read-only':
            return prompt + READ_ONLY_NOTICE
        return prompt

    def session_unavailable(self, stderr, session_id):
        return bool(re.fullmatch(
            r'(?:error:\s*)?conversation\s+"?' + re.escape(session_id) + r'"?\s+not\s+found\.?',
            stderr.strip(),
            re.IGNORECASE,
        ))

    def command(self, session_id, settings):
        self.check(settings)
        mode = settings.get('mode', 'read-only')
        lean = bool(settings.get('lean'))
        extra_allows = list(settings.get('allow') or ())
        read_dirs = list(settings.get('read_dirs') or ())
        if not lean:
            read_dirs += [r for r in skill_roots() if r not in read_dirs]
        allow = [f'read_file({directory})' for directory in read_dirs]

        command = [
            settings.get('executable', 'agy'),
            '--input-format', 'text',
            '--output-format', 'stream-json',
            '--model', settings['model'],
        ]
        if settings.get('effort'):
            command += ['--effort', settings['effort']]
        if lean:
            command += ['--disable-slash-commands']

        if mode == 'bypass':
            command += ['--dangerously-skip-permissions']
        elif mode == 'full':
            command += ['--mode', 'accept-edits']
            allow.append(f"write_file({settings['cwd']})")
            if settings.get('scratch_dir'):
                allow.append(f"write_file({settings['scratch_dir']})")
            allow += ['command(*)', 'read_url(*)'] + extra_allows
            command += ['--settings', json.dumps({'permissions': {'allow': allow}}, ensure_ascii=False)]
        elif mode == 'edit':
            command += ['--mode', 'accept-edits']
            allow.append(f"write_file({settings['cwd']})")
            if settings.get('scratch_dir'):
                allow.append(f"write_file({settings['scratch_dir']})")
            allow += ['read_url(*)'] + extra_allows
            command += ['--settings', json.dumps({'permissions': {'allow': allow}}, ensure_ascii=False)]
        else:  # read-only
            allow += ['read_url(*)'] + extra_allows
            permissions = {
                'allow': allow,
                'deny': ['write_file(*)', 'command(*)', 'execute_url(*)', 'download_url(*)', 'mcp(*)'],
            }
            command += ['--settings', json.dumps({'permissions': permissions}, ensure_ascii=False)]

        if settings.get('schema'):
            command += ['--json-schema', json.dumps(settings['schema'], ensure_ascii=False)]
        if session_id:
            command += ['--conversation', session_id]
        return command, session_id

    def is_reply(self, event):
        update, final = event.get('step_update') or {}, event.get('result') if 'event' in event else event
        final = final or {}
        return bool(update.get('step_type') == 'agent_response' and update.get('text_delta') or update.get('tool_name') == 'finish'
                    or final.get('response') or final.get('structured_output'))

    def parse(self, output, code, session_id, *, stderr='', schema_required=False):
        result = RunResult(harness=self.name, session_id=session_id, exit_status=code)
        try:
            stripped = output.strip()
            if not stripped:
                raise ValueError('stdout is empty')
            parsed_single = None
            try:
                candidate = json.loads(stripped)
                if isinstance(candidate, dict) and 'event' not in candidate and 'status' in candidate:
                    parsed_single = candidate
            except ValueError:
                pass
            if parsed_single is not None:
                return self._parse_single_json(parsed_single, code, session_id, schema_required)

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

            inits = [e for e in events if e.get('event') == 'init']
            init_session = None
            if inits:
                raw_init_sid = inits[0].get('conversation_id')
                if not isinstance(raw_init_sid, str) or not raw_init_sid:
                    raise ValueError('init event carries a missing or invalid conversation_id')
                init_session = raw_init_sid

            step_sessions = []
            for e in events:
                update = e.get('step_update') if e.get('event') == 'step_update' else None
                if isinstance(update, dict) and 'conversation_id' in update:
                    sid = update['conversation_id']
                    if not isinstance(sid, str) or not sid:
                        raise ValueError('step_update carries an invalid conversation_id')
                    step_sessions.append(sid)
            if init_session and any(s != init_session for s in step_sessions):
                raise ValueError('step_update conversation_id conflicts with init conversation_id')
            if len(set(step_sessions)) > 1:
                raise ValueError('conflicting conversation_id values across step_update events')
            step_session = step_sessions[0] if step_sessions else None
            result.session_id = init_session or step_session or session_id
            results = [e for e in events if e.get('event') == 'result']
            has_activity = any(e.get('event') in ('init', 'step_update') for e in events)
            result.had_activity = has_activity

            denials = []
            for e in events:
                update = e.get('step_update') if e.get('event') == 'step_update' else None
                if (
                    isinstance(update, dict)
                    and update.get('step_type') == 'tool'
                    and update.get('state') == 'ERROR'
                    and isinstance((update.get('tool_info') or {}).get('error'), dict)
                ):
                    msg = str(update['tool_info']['error'].get('message', ''))
                    if DENIAL_PATTERN.search(msg):
                        denials.append(f"{update.get('tool_name') or 'tool'}: {msg[:200]}")

            data = results[-1].get('result') if results and isinstance(results[-1].get('result'), dict) else None
            if data and isinstance(data.get('response'), str):
                result.text = data['response']
            if not result.text.strip() and (results or denials):
                deltas = []
                for e in events:
                    update = e.get('step_update') if e.get('event') == 'step_update' else None
                    if isinstance(update, dict) and update.get('step_type') == 'agent_response':
                        deltas.append(update.get('text_delta') or '')
                if deltas:
                    result.text = ''.join(deltas)

            if denials:
                return self.block(result, denials, 'native tool permission denied; see captured output',
                                  native=(data or {}).get('structured_output'), schema_required=schema_required)

            if len(results) != 1 or not isinstance(data, dict):
                raise ValueError('expected exactly one terminal result event')
            if events[-1] is not results[0]:
                raise ValueError('stream continues after its terminal result event')
            result.usage = data.get('usage') if isinstance(data.get('usage'), dict) else {}
            if data.get('num_turns'):
                result.had_activity = True

            if (
                session_id
                and code != 0
                and not has_activity
                and data.get('status') == 'ERROR'
                and not data.get('num_turns')
                and self.session_unavailable(str(data.get('error', '')), session_id)
            ):
                result.session_id = session_id
                result.outcome = 'session_unavailable'
                result.error_kind = 'session_unavailable'
                result.error = 'Saved session is no longer available for resume'
                return result

            if data.get('status') == 'ERROR' and not has_activity:
                err_msg = str(data.get('error') or '')
                result.error = f"Antigravity terminal status is 'ERROR' (exit={code})" + (f': {err_msg}' if err_msg else '')
                return result

            if len(inits) != 1 or events[0] is not inits[0]:
                raise ValueError('stream must open with exactly one init event')

            raw_returned = data.get('conversation_id')
            if not isinstance(raw_returned, str) or not raw_returned:
                if code == 0 and data.get('status') == 'SUCCESS':
                    result.error = 'Antigravity result carries a missing or invalid conversation_id'
                    result.error_kind = 'invalid_output'
                    return result
                returned_session = init_session
            else:
                returned_session = raw_returned
            if returned_session and not session_id:
                result.session_id = returned_session
            if code != 0 or data.get('status') != 'SUCCESS' or not returned_session:
                err_msg = str(data.get('error') or '')
                result.error = (
                    f"Antigravity terminal status is {data.get('status')!r} (exit={code})"
                    + (f': {err_msg}' if err_msg else '')
                )
                return result
            if (
                (init_session and returned_session != init_session)
                or (step_session and returned_session != step_session)
                or (session_id and returned_session != session_id)
            ):
                result.error = 'Antigravity returned a different session ID'
                result.error_kind = 'invalid_output'
                return result

            if schema_required:
                result.structured_output = self.structured_reply(result.text, data.get('structured_output'))
            result.outcome = 'completed'
        except (ValueError, AttributeError, TypeError) as exc:
            result.error = f'Malformed Antigravity output: {exc}'
            if not result.error_kind:
                result.error_kind = 'invalid_output'
        return result

    def _parse_single_json(self, data, code, session_id, schema_required):
        result = RunResult(harness=self.name, session_id=session_id, exit_status=code)
        result.had_activity = bool(data.get('num_turns')) or data.get('status') == 'SUCCESS'
        result.usage = data.get('usage') if isinstance(data.get('usage'), dict) else {}
        if isinstance(data.get('response'), str):
            result.text = data['response']
        returned_session = data.get('conversation_id')
        if isinstance(returned_session, str) and returned_session:
            result.session_id = returned_session
        if code != 0 or data.get('status') != 'SUCCESS':
            err_msg = str(data.get('error') or '')
            result.error = (
                f"Antigravity result status is {data.get('status')!r} (exit={code})"
                + (f': {err_msg}' if err_msg else '')
            )
            return result
        if not isinstance(returned_session, str) or not returned_session:
            result.error = 'Antigravity result carries no conversation_id'
            result.error_kind = 'invalid_output'
            return result
        if session_id and returned_session != session_id:
            result.error = 'Antigravity returned a different session ID'
            result.error_kind = 'invalid_output'
            return result
        try:
            if schema_required:
                result.structured_output = self.structured_reply(result.text, data.get('structured_output'))
        except ValueError as exc:
            result.error = f'Malformed Antigravity output: {exc}'
            result.error_kind = 'invalid_output'
            return result
        result.outcome = 'completed'
        return result

    def structured_reply(self, text, native=None):
        block = super().structured_reply(text, native)
        if isinstance(native, dict) and set(block) == {'text'} and isinstance(block['text'], str):
            try:
                inner = structured(block['text'])
            except ValueError:
                inner = None
            if isinstance(inner, dict) and set(inner) == {'text'} and isinstance(inner['text'], str):
                block = inner
        return block
