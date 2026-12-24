"""Cursor Agent (`agent -p`) headless adapter."""
import json
import re

from .base import HarnessAdapter, RunResult, SANDBOX_ERROR_PATTERN

SCHEMA_INSTRUCTION = '\n\nReturn only one JSON object matching this JSON Schema, with no other text:\n'

# Whole tokens, bounded by anything but a letter: gpt5 and openai/gpt-6 match, octopus does not.
UNSUPPORTED_MODEL_PATTERN = re.compile(r'(?<![a-z])(?:gpt|claude|opus|sonnet|haiku|fable)(?![a-z])', re.IGNORECASE)


class CursorAdapter(HarnessAdapter):
    # Cursor encodes effort in the model ID (e.g. grok-4.7-high).
    name = 'cursor'
    supported_modes = ('read-only', 'full', 'bypass')
    settings_keys = {'model', 'executable'}

    def check(self, settings):
        mode = settings.get('mode', 'read-only')
        if mode == 'edit':
            raise ValueError(
                'Cursor has no edit-only permission mode without --force; use --mode full in a trusted workspace or --mode read-only'
            )
        super().check(settings)
        if settings.get('web') is False:
            raise ValueError('Cursor has no per-run switch that disables web search; run with web enabled')
        if settings.get('effort'):
            raise ValueError('Cursor takes effort through the model ID rather than --effort')
        model = settings.get('model') or ''
        if UNSUPPORTED_MODEL_PATTERN.search(model):
            raise ValueError(
                f'Model {model!r} is not run on Cursor; run GPT models on Codex and Claude models on Claude Code'
            )
        if settings.get('allow'):
            raise ValueError('Cursor has no per-tool --allow allowlist')

    def prepare_prompt(self, prompt, settings):
        if settings.get('schema'):
            return prompt + SCHEMA_INSTRUCTION + json.dumps(settings['schema'], ensure_ascii=False)
        return prompt

    def command(self, session_id, settings):
        self.check(settings)
        mode = settings.get('mode', 'read-only')
        command = [
            settings.get('executable', 'agent'), '-p',
            '--output-format', 'stream-json',
            '--model', settings['model'],
            '--trust',
            '--workspace', settings['cwd'],
        ]
        command += ['--mode', 'ask'] if mode == 'read-only' else ['--force']
        directories = list(settings.get('read_dirs') or ())
        if mode != 'read-only' and settings.get('scratch_dir') and settings['scratch_dir'] not in directories:
            directories.append(settings['scratch_dir'])
        for directory in directories:
            command += ['--add-dir', directory]
        if session_id:
            command += ['--resume', session_id]
        return command, session_id

    def is_reply(self, event):
        if event.get('type') == 'result':
            return bool(not event.get('is_error') and event.get('result'))
        return event.get('type') == 'assistant' and any(b.get('text') for b in (event.get('message') or {}).get('content') or [])

    def parse(self, output, code, session_id, *, stderr='', schema_required=False):
        result = RunResult(harness=self.name, session_id=session_id, exit_status=code)
        sandbox_errors = [line.strip() for line in stderr.splitlines() if SANDBOX_ERROR_PATTERN.search(line)]
        if sandbox_errors:
            result.error = f'Cursor sandbox startup failed: {sandbox_errors[0][:200]}'
            result.error_kind = 'sandbox_error'
            return result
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

            result.session_id = next((e['session_id'] for e in events if e.get('session_id')), session_id)
            result.had_activity = any(e.get('type') not in ('system', None) for e in events)

            denials = []
            for e in events:
                if e.get('type') == 'tool_call' and e.get('subtype') == 'completed':
                    for tool_name, call in (e.get('tool_call') or {}).items():
                        if isinstance(call, dict) and isinstance(call.get('result'), dict):
                            matched = {'permissionDenied', 'rejected'} & set(call['result'])
                            if matched:
                                denials.append(f'{tool_name}: {json.dumps(call["result"], ensure_ascii=False)[:200]}')

            # The result event's text joins every assistant message of the turn, narration before tool calls included;
            # the reply is the assistant text after the last tool call, which may span several events.
            last_tool = max((i for i, e in enumerate(events) if e.get('type') == 'tool_call'), default=-1)
            reply = ''.join(
                part.get('text', '')
                for e in events[last_tool + 1:]
                if e.get('type') == 'assistant'
                for part in (e.get('message') or {}).get('content') or []
                if isinstance(part, dict)
            )
            results = [e for e in events if e.get('type') == 'result']
            if reply.strip():
                result.text = reply
            elif results and isinstance(results[-1].get('result'), str):
                result.text = results[-1]['result']

            if denials:
                return self.block(result, denials, 'native tool permission denied; see captured output',
                                  schema_required=schema_required)
            if len(results) != 1:
                raise ValueError(f'stream holds {len(results)} terminal result events')
            if events[-1] is not results[0]:
                raise ValueError('stream continues after its terminal result event')
            data = results[0]
            result.usage = data.get('usage') if isinstance(data.get('usage'), dict) else {}
            if code != 0 or data.get('is_error') is not False or data.get('subtype') != 'success':
                result.error = (
                    f"Cursor did not return a successful terminal result "
                    f"(subtype={data.get('subtype')!r}, is_error={data.get('is_error')!r}, exit={code})"
                )
                return result
            if not isinstance(data.get('session_id'), str) or not data.get('session_id'):
                result.error = 'Cursor result carries no session_id'
                result.error_kind = 'invalid_output'
                return result
            if data['session_id'] != result.session_id or (session_id and data['session_id'] != session_id):
                result.error = 'Cursor returned a different session ID'
                result.error_kind = 'invalid_output'
                return result
            if not reply.strip() and not isinstance(data.get('result'), str):
                result.error = 'Cursor result carries no result text'
                result.error_kind = 'invalid_output'
                return result
            if schema_required:
                result.structured_output = self.structured_reply(result.text)
            result.outcome = 'completed'
        except (ValueError, AttributeError, TypeError) as exc:
            result.error = f'Malformed Cursor output: {exc}'
            if not result.error_kind:
                result.error_kind = 'invalid_output'
        return result
