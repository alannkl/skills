import json
from pathlib import Path
import re
from .base import ProcessAdapter, Terminal, structured

SKILL_ROOTS = ('~/.agents/skills', '~/.gemini/skills', '~/.claude/skills')
DENIAL_PATTERN = re.compile(
    r'permission check failed|permission denied|approval denied|sandbox denied|not permitted|requires approval|soft-denied',
    re.IGNORECASE,
)


def skill_roots(home=None):
    roots = []
    for root in SKILL_ROOTS:
        path = Path(root.replace('~', home, 1)) if home else Path(root).expanduser()
        if path.is_dir() and str(path) not in roots:
            roots.append(str(path))
    return roots


class AntigravityAdapter(ProcessAdapter):
    settings_keys = {'model', 'effort', 'executable'}
    idle_seconds = 600  # stream-json emits no thinking deltas while the model reasons

    def check(self, settings):
        if 'capabilities' in settings and not settings['capabilities'].get('web'):
            raise ValueError('Antigravity has no per-run switch that disables web search; run this participant with web enabled')

    def session_unavailable(self, stderr, session_id):
        return bool(re.fullmatch(
            r'(?:error:\s*)?conversation\s+"?' + re.escape(session_id) + r'"?\s+not\s+found\.?',
            stderr.strip(),
            re.IGNORECASE,
        ))

    def command(self, session_id, settings):
        self.check(settings)
        capabilities = settings.get('capabilities', {})
        read_dirs = list(settings.get('read_dirs') or [])
        read_dirs += [r for r in skill_roots() if r not in read_dirs]
        allow = [f'read_file({directory})' for directory in read_dirs]
        command = [settings.get('executable', 'agy'), '--input-format', 'text', '--output-format', 'stream-json',
                   '--model', settings['model']]
        if settings.get('effort'):
            command += ['--effort', settings['effort']]
        if capabilities.get('full_tools'):
            command += ['--mode', 'accept-edits']
            allow.append(f"write_file({settings['cwd']})")
            if settings.get('scratch_dir'):
                allow.append(f"write_file({settings['scratch_dir']})")
            allow += ['command(*)', 'unsandboxed(*)', 'read_url(*)']
            permissions = {'allow': allow}
        else:
            allow.append('read_url(*)')
            permissions = {
                'allow': allow,
                'deny': ['write_file(*)', 'command(*)', 'unsandboxed(*)', 'execute_url(*)', 'download_url(*)'],
            }
        command += ['--settings', json.dumps({'permissions': permissions}, ensure_ascii=False)]
        if settings.get('schema'):
            command += ['--json-schema', json.dumps(settings['schema'], ensure_ascii=False)]
        if session_id:
            command += ['--conversation', session_id]
        return command, session_id

    def parse(self, output, code, session_id):
        result = Terminal(session_id, exit_status=code)
        try:
            events = [json.loads(line) for line in output.splitlines() if line.strip()]
            events = [e for e in events if isinstance(e, dict)]
            init_session = next((e.get('conversation_id') for e in events if e.get('event') == 'init' and e.get('conversation_id')), None)
            step_session = next(
                ((e.get('step_update') or {}).get('conversation_id') for e in events
                 if e.get('event') == 'step_update' and isinstance(e.get('step_update'), dict)
                 and (e.get('step_update') or {}).get('conversation_id')),
                None,
            )
            result.session_id = init_session or step_session or session_id
            results = [e for e in events if e.get('event') == 'result']
            has_activity = any(e.get('event') in ('init', 'step_update') for e in events)
            denied = any(
                e.get('event') == 'step_update'
                and isinstance(e.get('step_update'), dict)
                and e['step_update'].get('step_type') == 'tool'
                and e['step_update'].get('state') == 'ERROR'
                and isinstance((e['step_update'].get('tool_info') or {}).get('error'), dict)
                and DENIAL_PATTERN.search(str(e['step_update']['tool_info']['error'].get('message', '')))
                for e in events
            )
            data = results[-1].get('result') if results and isinstance(results[-1].get('result'), dict) else None
            if data and isinstance(data.get('response'), str):
                result.raw_text = data['response']
            if denied:
                result.outcome = 'blocked'
                raise ValueError('native tool permission denied; see captured output')
            if len(results) != 1 or not isinstance(data, dict):
                raise ValueError('expected exactly one terminal result event')
            result.usage = data.get('usage') if isinstance(data.get('usage'), dict) else {}
            if (session_id and code != 0 and not has_activity
                    and data.get('status') == 'ERROR' and not data.get('num_turns')
                    and self.session_unavailable(str(data.get('error', '')), session_id)):
                result.session_id = session_id
                result.outcome = 'session_unavailable'
                result.error = 'Saved session is no longer available for resume'
                return result
            returned_session = data.get('conversation_id')
            if returned_session and not session_id:
                result.session_id = returned_session
            if code != 0 or data.get('status') != 'SUCCESS' or not returned_session:
                result.error = 'Antigravity did not return a successful terminal result'
            elif (init_session and returned_session != init_session) or (session_id and returned_session != session_id):
                result.error = 'Antigravity returned a different session ID'
            else:
                structured_output = data.get('structured_output')
                result.block = structured_output if isinstance(structured_output, dict) else structured(result.raw_text)
                if not isinstance(result.block, dict):
                    raise ValueError('structured output must be an object')
                # When a prompt asks for {"text": ...} alongside --json-schema, agy's formatting pass can wrap the JSON reply as text.
                if isinstance(structured_output, dict) and set(result.block) == {'text'} and isinstance(result.block['text'], str):
                    try:
                        inner = structured(result.block['text'])
                    except ValueError:
                        inner = None
                    if isinstance(inner, dict) and set(inner) == {'text'} and isinstance(inner['text'], str):
                        result.block = inner
                result.outcome = 'completed'
        except (ValueError, AttributeError, TypeError) as exc:
            result.error = f'Malformed Antigravity output: {exc}'
        return result
