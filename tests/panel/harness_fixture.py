#!/usr/bin/env python3
"""Local subprocess fixture; never contacts an agent service."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid

args = sys.argv[1:]
if args[:3] == ['mcp', 'list', '--json']:
    print('[]')
    sys.exit(0)
# A consultation steers its own consultant through this file; consult_fixture.py lists the controls.
control = Path.cwd().parent / 'fixture.json'
steer = json.loads(control.read_text()) if control.is_file() else {}
raw = sys.stdin.read()
schema = '{}'
if '--trust' in args:
    # Cursor receives the schema in its prompt.
    raw, _, instruction = raw.partition('\n\nReturn only one JSON object matching this JSON Schema')
    schema = instruction.partition('\n')[2] or schema
elif '--output-schema' in args:
    schema = Path(args[args.index('--output-schema') + 1]).read_text()
elif '--json-schema' in args:
    schema = args[args.index('--json-schema') + 1]
if '--input-format' in args:
    # Antigravity receives the read-only notice in its prompt.
    raw = raw.split('\n\nRunner notice: this session has no shell')[0]
if steer.get('missing') and '--resume' in args:
    raw = 'RESUME_MISSING'
if control.is_file():
    (control.parent / 'started').touch()
    limit = time.monotonic() + 15
    while not all(Path(p).exists() for p in steer.get('wait_for', ())) and time.monotonic() < limit:
        time.sleep(.01)
    if steer.get('warn'):
        print(steer['warn'], file=sys.stderr)
    if steer.get('fail'):
        sys.exit('harness crashed')
if raw in ('RESUME_MISSING', 'RESUME_WRONG_ID', 'RESUME_TRANSIENT', 'RESUME_BLOCKED', 'RESUME_WITH_ACTIVITY'):
    is_codex = 'exec' in args
    is_agy = '--input-format' in args
    session = (args[-2] if is_codex else
               args[args.index('--conversation') + 1] if is_agy else
               args[args.index('--resume' if '--resume' in args else '--session-id') + 1])
    if raw == 'RESUME_WRONG_ID':
        session = 'different-session'
    message = ('Error: no rollout found for thread id ' if is_codex else
               f'error: conversation "{session}" not found' if is_agy else
               'No conversation found with session ID: ') + ('' if is_agy else session)
    if '--trust' in args:
        # Cursor emits no missing-session diagnostic, so a missing session stays a plain failure.
        message = 'Cursor resume failed for ' + session
    if raw == 'RESUME_TRANSIENT':
        message = 'Connection timed out while loading session ' + session
    if raw == 'RESUME_BLOCKED':
        event = ({'type': 'error', 'error': {'code': 'permission_denied'}} if is_codex else
                 {'event': 'step_update', 'step_update': {'conversation_id': session, 'step_index': 2, 'state': 'ERROR',
                  'step_type': 'tool', 'tool_name': 'write_file', 'tool_info': {'name': 'write_file',
                  'error': {'type': 'TOOL_ERROR', 'message': 'permission check failed for write_file: Permission denied'}}}}
                 if is_agy else
                 {'type': 'tool_call', 'subtype': 'completed', 'session_id': session, 'tool_call': {'editToolCall': {
                     'args': {'path': 'evidence.txt'}, 'result': {'permissionDenied': {'path': 'evidence.txt'}}}}}
                 if '--trust' in args else
                 {'type': 'result', 'session_id': session, 'permission_denials': [{'tool_name': 'Read'}]})
        print(json.dumps(event))
    if raw == 'RESUME_WITH_ACTIVITY':
        if is_agy:
            print(json.dumps({'event': 'init', 'conversation_id': session, 'init': {'cwd': os.getcwd()}}))
            print(json.dumps({'event': 'step_update', 'step_update': {'conversation_id': session, 'step_index': 1, 'state': 'DONE', 'step_type': 'tool', 'tool_name': 'read_file'}}))
        else:
            print(json.dumps({'type': 'item.completed', 'item': {'type': 'command_execution', 'status': 'completed'}}))
    if is_agy and raw != 'RESUME_BLOCKED':
        print(json.dumps({'event': 'result', 'result': {'conversation_id': session, 'status': 'ERROR', 'response': '',
                          'error': message.removeprefix('error: '), 'num_turns': 1 if raw == 'RESUME_WITH_ACTIVITY' else 0, 'usage': {}}}))
    print(message, file=sys.stderr)
    sys.exit(1)
if 'PANEL_INPUT\n' in raw:
    payload = json.loads(raw.split('PANEL_INPUT\n')[1])
    pid, phase = payload['participant_id'], payload['phase']
    block = {'participant_id': pid, 'kind': 'review' if phase == 'review' else 'candidate' if phase == 'draft' else 'contribution',
             'text': 'Bounded design proposal', 'messages': [], 'data': '{}' if 'exec' in args else {}}
    if phase == 'assign':
        block['assignments'] = {p['id']: 'Investigate role' for p in payload['roster']}
    if phase == 'responsibilities':
        block['integrator'] = None
        block['integrator_reason'] = ''
    if phase == 'review':
        block.update(revision=payload['candidate']['revision'], content_hash=payload['candidate']['content_hash'],
                     decision='approve', reasons=['All criteria addressed'], assumptions=[], blocking_objections=[])
else:
    block = {'text': steer.get('text', raw)}
    properties = json.loads(schema).get('properties', {})
    if 'decision' in properties:
        # Only a harness that was handed the sign-off schema answers with a decision.
        block.update(decision=steer.get('decision', 'approve'), blocking_objections=steer.get('objections', []))
    if 'version' in properties:
        block.update(version=steer.get('version', properties['version']['enum'][0]))
raw_reply = steer.get('raw', json.dumps(block))
if steer.get('quota') and '--trust' not in args and {'--session-id', '--resume'} & set(args):
    # Claude Code words its own API error as an assistant message from a <synthetic> model and as the result's text.
    session = args[args.index('--resume' if '--resume' in args else '--session-id') + 1]
    limit_text = "You've hit your usage limit"
    for event in ({'type': 'system', 'subtype': 'init', 'session_id': session, 'model': 'm'},
                  {'type': 'assistant', 'session_id': session, 'message': {'role': 'assistant', 'model': '<synthetic>',
                   'content': [{'type': 'text', 'text': limit_text}]}},
                  {'type': 'result', 'subtype': 'success', 'is_error': True, 'result': limit_text, 'session_id': session, 'usage': {}}):
        print(json.dumps(event))
    sys.exit(1)


def emit(*events):
    for number, event in enumerate(events):
        if number == steer.get('stall'):
            sys.stdout.flush()
            time.sleep(60)
        print(json.dumps(event))
    sys.stdout.flush()
    sys.exit(steer.get('exit', 0))

if raw == 'WAIT_WITH_CHILD':
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])
    def stop(*_):
        child.terminate()
        child.wait()
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    print(json.dumps({'parent': os.getpid(), 'child': child.pid}), flush=True)
    time.sleep(300)

if 'exec' in args:
    session = args[-2] if 'resume' in args else str(uuid.uuid4())
    emit({'type': 'thread.started', 'thread_id': session},
         {'type': 'item.completed', 'item': {'type': 'reasoning', 'text': 'Weighing the brief'}},
         {'type': 'item.completed', 'item': {'type': 'command_execution', 'command': 'ls',
                                             'status': 'declined' if steer.get('denied') else 'completed'}},
         {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': raw_reply}},
         {'type': 'turn.completed', 'usage': {'input_tokens': 10, 'output_tokens': 3}})
elif '--input-format' in args:
    session = args[args.index('--conversation') + 1] if '--conversation' in args else str(uuid.uuid4())
    half = max(1, len(raw_reply) // 2)
    emit({'event': 'init', 'conversation_id': session, 'init': {'cwd': os.getcwd(), 'permission_mode': 'request-review'}},
         {'event': 'step_update', 'step_update': {'conversation_id': session, 'step_index': 0, 'state': 'DONE', 'step_type': 'user_input'}},
         {'event': 'step_update', 'step_update': dict(
             {'conversation_id': session, 'step_index': 1, 'step_type': 'tool', 'tool_name': 'read_file', 'state': 'DONE'},
             **({'state': 'ERROR', 'tool_info': {'error': {'message': 'Permission denied'}}} if steer.get('denied') else {}))},
         {'event': 'step_update', 'step_update': {'conversation_id': session, 'step_index': 2, 'state': 'ACTIVE', 'step_type': 'agent_response', 'text_delta': raw_reply[:half]}},
         {'event': 'step_update', 'step_update': {'conversation_id': session, 'step_index': 2, 'state': 'DONE', 'step_type': 'agent_response', 'text_delta': raw_reply[half:] + '\n'}},
         {'event': 'result', 'result': {'conversation_id': session, 'status': 'SUCCESS', 'response': raw_reply + '\n',
                                        'structured_output': steer.get('native', block), 'num_turns': 1,
                                        'usage': {'input_tokens': 10, 'output_tokens': 3}}})
elif '--trust' in args:
    session = args[args.index('--resume') + 1] if '--resume' in args else str(uuid.uuid4())
    message = lambda text: {'type': 'assistant', 'session_id': session, 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': text}]}}
    # Reasoning arrives as deltas; the result event joins every assistant message, narration included.
    emit({'type': 'system', 'subtype': 'init', 'session_id': session},
         {'type': 'thinking', 'subtype': 'delta', 'text': 'Weighing ', 'session_id': session},
         {'type': 'thinking', 'subtype': 'delta', 'text': 'the brief', 'session_id': session},
         {'type': 'thinking', 'subtype': 'completed', 'session_id': session},
         message('I will read the evidence.'),
         {'type': 'tool_call', 'subtype': 'started', 'session_id': session, 'tool_call': {'readToolCall': {'args': {'path': 'evidence.txt'}}}},
         {'type': 'tool_call', 'subtype': 'completed', 'session_id': session, 'tool_call': {'readToolCall': {
             'args': {'path': 'evidence.txt'},
             'result': {'permissionDenied': {'path': 'evidence.txt'}} if steer.get('denied') else {'success': {'content': 'evidence'}}}}},
         message(raw_reply),
         {'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'I will read the evidence.' + raw_reply,
          'session_id': session, 'usage': {'inputTokens': 10}})
else:
    flag = '--resume' if '--resume' in args else '--session-id'
    session = args[args.index(flag) + 1]
    requested = args[args.index('--model') + 1]
    message = lambda *content: {'type': 'assistant', 'session_id': session, 'message': {'role': 'assistant', 'content': list(content)}}
    emit({'type': 'system', 'subtype': 'init', 'session_id': session,
          'model': steer.get('resolves', {}).get(requested, requested)},
         message({'type': 'thinking', 'thinking': 'Weighing the brief'}),
         message({'type': 'tool_use', 'name': 'Read', 'input': {'file_path': 'evidence.txt'}}),
         message({'type': 'text', 'text': raw_reply}),
         {'type': 'result', 'subtype': 'success', 'session_id': session,
          'is_error': False, 'result': raw_reply, 'usage': {'input_tokens': 10}, 'total_cost_usd': 0,
          'permission_denials': [{'tool_name': 'Read'}] if steer.get('denied') else [],
          **({'structured_output': steer['native']} if 'native' in steer else {})})
