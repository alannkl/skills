"""Claude Code (`claude -p`) headless adapter."""
import json
import os
from pathlib import Path
import re
import sys

from .base import HarnessAdapter, RunResult, session_uuid

SKILL_ROOTS = ('~/.claude/skills', '~/.agents/skills')
CLAUDE_READ_ONLY_ALLOW_PATTERN = re.compile(
    r'^(?:Read|Grep|Glob|WebSearch|WebFetch|Skill|Agent)(?:\([^)]*\))?$'
)


def skill_roots(home=None):
    roots = []
    for root in SKILL_ROOTS:
        path = Path(root.replace('~', home, 1)) if home else Path(root).expanduser()
        if path.is_dir() and str(path) not in roots:
            roots.append(str(path))
    return roots


def _resolve_dir(directory, cwd):
    raw = str(directory)
    if os.path.isabs(raw):
        return os.path.abspath(raw)
    return os.path.abspath(os.path.join(cwd, raw))


def _path_rule(tool, directory, cwd):
    """Claude absolute path permission rules use a leading // prefix."""
    resolved = _resolve_dir(directory, cwd)
    cleaned = '/' + resolved.lstrip('/')
    return f'{tool}(/{cleaned}/**)'


def describe_denial(item):
    if isinstance(item, dict):
        name = item.get('tool_name') or item.get('tool') or 'tool'
        return f"{name}: {json.dumps(item.get('tool_input', item), ensure_ascii=False)[:200]}"
    return str(item)[:200]


class ClaudeAdapter(HarnessAdapter):
    name = 'claude'
    supported_modes = ('read-only', 'edit', 'full', 'bypass')
    settings_keys = {'model', 'effort', 'max_turns', 'max_budget_usd', 'executable', 'prompt_cache_ttl'}

    def check(self, settings):
        super().check(settings)
        ttl = settings.get('prompt_cache_ttl')
        if ttl is not None and ttl not in ('5m', '1h'):
            raise ValueError('prompt_cache_ttl must be 5m or 1h')
        if settings.get('mode', 'read-only') == 'read-only':
            for rule in settings.get('allow') or ():
                if not CLAUDE_READ_ONLY_ALLOW_PATTERN.fullmatch(rule.strip()):
                    raise ValueError(
                        f'--allow {rule!r} is not permitted in claude --mode read-only; '
                        'only Read, Grep, Glob, WebSearch, WebFetch, Skill, and Agent rules are allowed'
                    )

    def session_unavailable(self, stderr, session_id):
        return bool(re.fullmatch(
            r'(?:Error: )?No conversation found with session ID: ' + re.escape(session_id) + r'\.?',
            stderr.strip(),
            re.IGNORECASE,
        ))

    def is_reply(self, event):
        # With a schema, Claude Code answers through a tool named StructuredOutput. It words its own API errors as
        # assistant messages from a model called <synthetic>, and as the text of an error result.
        kind = event.get('type')
        if kind == 'result':
            return bool(event.get('structured_output') or not event.get('is_error') and event.get('result'))
        if kind == 'stream_event':
            inner = event.get('event') or {}
            part = inner.get('delta') or inner.get('content_block') or {}
            return bool(part.get('text')) or part.get('name') == 'StructuredOutput'
        message = event.get('message') or {}
        if kind != 'assistant' or message.get('model') == '<synthetic>':
            return False
        content = message.get('content') or []
        return isinstance(content, str) or any(b.get('text') or b.get('name') == 'StructuredOutput' for b in content)

    def environment(self, settings):
        # An app that embeds Claude Code sets this; a child that inherits it logs its prompts as that app's.
        env = {key: value for key, value in os.environ.items() if key != 'CLAUDE_CODE_ENTRYPOINT'}
        ttl = settings.get('prompt_cache_ttl')
        if not ttl:
            return env
        if ttl != '5m' and os.environ.get('FORCE_PROMPT_CACHING_5M'):
            print(json.dumps({
                'warning': f'prompt_cache_ttl {ttl} requested, but FORCE_PROMPT_CACHING_5M is set in the '
                           'runner environment and may hold the cache at 5 minutes'
            }), file=sys.stderr, flush=True)
        return dict(env, CLAUDE_CODE_PROMPT_CACHE_TTL=ttl)

    def command(self, session_id, settings):
        self.check(settings)
        session = session_id or session_uuid()
        mode = settings.get('mode', 'read-only')
        web_enabled = settings.get('web', True)
        lean = bool(settings.get('lean'))
        extra_allows = list(settings.get('allow') or ())
        web = ['WebSearch', 'WebFetch'] if web_enabled else []

        cwd = os.path.abspath(settings['cwd'])
        read_dirs = [_resolve_dir(d, cwd) for d in (settings.get('read_dirs') or ())]
        if not lean:
            read_dirs += [r for r in skill_roots() if r not in read_dirs]
        scratch_dir = _resolve_dir(settings['scratch_dir'], cwd) if settings.get('scratch_dir') else None

        tools = None
        grants = []
        disallowed = []
        add_dirs = []
        strict_mcp = lean
        isolate_settings = False
        if mode == 'read-only':
            permission_mode = 'auto'
            base_tools = ['Read', 'Grep', 'Glob'] if lean else ['Read', 'Grep', 'Glob', 'Skill', 'Agent']
            tools = base_tools + web
            grants = [','.join(base_tools)] + web + extra_allows
            add_dirs = read_dirs
            strict_mcp = True  # prevent locally configured mutating MCP tools from loading in read-only mode
        elif mode == 'edit':
            # Use dontAsk + empty --setting-sources so inherited permissions.allow and additionalDirectories
            # cannot widen the workspace-scoped write boundary.
            permission_mode = 'dontAsk'
            isolate_settings = True
            write_dirs = [cwd]
            if scratch_dir and scratch_dir not in write_dirs:
                write_dirs.append(scratch_dir)
            write_grants = []
            for directory in write_dirs:
                write_grants += [
                    _path_rule('Edit', directory, cwd),
                    _path_rule('Write', directory, cwd),
                    _path_rule('NotebookEdit', directory, cwd),
                ]
            read_grants = []
            for directory in read_dirs:
                read_grants += [
                    _path_rule('Read', directory, cwd),
                    _path_rule('Grep', directory, cwd),
                    _path_rule('Glob', directory, cwd),
                ]
            grants = ['Read,Grep,Glob'] + write_grants + read_grants + web + extra_allows
            if not web_enabled:
                disallowed = ['WebSearch', 'WebFetch']
        elif mode == 'full':
            permission_mode = 'auto'
            grants = ['Read,Grep,Glob,Skill,Agent,Bash,Edit,Write,NotebookEdit'] + web + extra_allows
            add_dirs = read_dirs
            if not web_enabled:
                disallowed = ['WebSearch', 'WebFetch']
        else:  # bypass
            permission_mode = 'bypassPermissions'
            add_dirs = read_dirs
            if not web_enabled:
                disallowed = ['WebSearch', 'WebFetch']

        command = [
            settings.get('executable', 'claude'), '-p',
            '--output-format', 'stream-json', '--verbose', '--include-partial-messages',
            '--model', settings['model'],
            '--permission-mode', permission_mode,
            '--permission-prompts', 'none',
        ]
        if grants:
            command += ['--allowedTools', *grants]
        if tools is not None:
            command += ['--tools', ','.join(tools)]
        if disallowed:
            command += ['--disallowedTools', *disallowed]
        if strict_mcp:
            command += ['--strict-mcp-config']
        if isolate_settings:
            command += ['--setting-sources', '']
        if lean:
            command += ['--disable-slash-commands']
        if settings.get('append_system_prompt'):
            command += ['--append-system-prompt', settings['append_system_prompt']]
        if add_dirs:
            command += ['--add-dir', *add_dirs]
        if settings.get('schema'):
            command += ['--json-schema', json.dumps(settings['schema'], ensure_ascii=False)]
        command += ['--resume' if session_id else '--session-id', session]
        if settings.get('effort'):
            command += ['--effort', settings['effort']]
        if settings.get('max_turns') is not None:
            command += ['--max-turns', str(settings['max_turns'])]
        if settings.get('max_budget_usd') is not None:
            command += ['--max-budget-usd', str(settings['max_budget_usd'])]
        return command, session

    def parse(self, output, code, session_id, *, stderr='', schema_required=False):
        result = RunResult(harness=self.name, session_id=session_id, exit_status=code)
        try:
            stripped = output.strip()
            if not stripped:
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
            result.had_activity = any(
                e.get('type') not in ('system', None)
                and not (e.get('type') == 'result' and e.get('is_error'))
                for e in events
            )
            for e in events:
                if e.get('type') == 'system' and e.get('subtype') == 'init' and isinstance(e.get('model'), str):
                    result.model = e['model'] or None
            results = [e for e in events if e.get('type') == 'result']
            if not results:
                raise ValueError('stream ended without a terminal result event')
            if events[-1] is not results[-1]:
                raise ValueError('stream continues after its terminal result event')
            # A resumed Claude session may flush an empty prior-notification result before answering;
            # reject duplicate non-empty results or duplicate error results.
            if len(results) > 1:
                earlier = results[:-1]
                if any(e.get('subtype') != 'success' or e.get('is_error') is not False or (e.get('result') or '') != '' for e in earlier):
                    raise ValueError(f'stream holds {len(results)} terminal result events')
            data = results[-1]
            result.session_id = data.get('session_id') or session_id
            if isinstance(data.get('result'), str):
                result.text = data['result']
            result.usage = {'tokens': data.get('usage', {}), 'cost_usd': data.get('total_cost_usd')}
            denials = data.get('permission_denials') or []
            if denials:
                return self.block(
                    result, [describe_denial(item) for item in denials],
                    f'{len(denials)} tool call(s) were denied permission; see captured output',
                    native=data.get('structured_output'), schema_required=schema_required,
                )
            if code != 0 or data.get('is_error') is not False or data.get('subtype') != 'success':
                detail_parts = []
                if isinstance(data.get('result'), str) and data['result'].strip():
                    detail_parts.append(data['result'].strip()[:300])
                if isinstance(data.get('error'), str) and data['error'].strip():
                    detail_parts.append(data['error'].strip()[:300])
                if isinstance(data.get('errors'), list) and data['errors']:
                    detail_parts.append('; '.join(str(x) for x in data['errors'])[:300])
                detail = f": {' | '.join(detail_parts)}" if detail_parts else ''
                result.error = (
                    f"Claude did not return a successful terminal result "
                    f"(subtype={data.get('subtype')!r}, is_error={data.get('is_error')!r}, exit={code}){detail}"
                )
                return result
            if not isinstance(data.get('session_id'), str) or not data.get('session_id'):
                result.error = 'Claude result carries no session_id'
                result.error_kind = 'invalid_output'
                return result
            if session_id and data['session_id'] != session_id:
                result.error = 'Claude returned a different session ID'
                result.error_kind = 'invalid_output'
                return result
            if not isinstance(data.get('result'), str):
                result.error = 'Claude result carries no result text'
                result.error_kind = 'invalid_output'
                return result
            if schema_required:
                result.structured_output = self.structured_reply(result.text, data.get('structured_output'))
            else:
                result.structured_output = None
            result.outcome = 'completed'
        except (ValueError, KeyError, TypeError) as exc:
            result.error = f'Malformed Claude output: {exc}'
            if not result.error_kind:
                result.error_kind = 'invalid_output'
        return result
