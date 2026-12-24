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
raw = sys.stdin.read()
if '--trust' in args:
    # Cursor receives the schema in its prompt.
    raw = raw.split('\n\nReturn only one JSON object matching this JSON Schema')[0]
if '--input-format' in args:
    # Antigravity receives the read-only notice in its prompt.
    raw = raw.split('\n\nRunner notice: this session has no shell')[0]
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
    block = {'text': raw}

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
    for event in ({'type': 'thread.started', 'thread_id': session},
                  {'type': 'item.completed', 'item': {'type': 'reasoning', 'text': 'Weighing the brief'}},
                  {'type': 'item.completed', 'item': {'type': 'command_execution', 'command': 'ls', 'status': 'completed'}},
                  {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': json.dumps(block)}},
                  {'type': 'turn.completed', 'usage': {'input_tokens': 10, 'output_tokens': 3}}):
        print(json.dumps(event))
elif '--input-format' in args:
    session = args[args.index('--conversation') + 1] if '--conversation' in args else str(uuid.uuid4())
    encoded_block = json.dumps(block)
    half = max(1, len(encoded_block) // 2)
    for event in ({'event': 'init', 'conversation_id': session, 'init': {'cwd': os.getcwd(), 'permission_mode': 'request-review'}},
                  {'event': 'step_update', 'step_update': {'conversation_id': session, 'step_index': 0, 'state': 'DONE', 'step_type': 'user_input'}},
                  {'event': 'step_update', 'step_update': {'conversation_id': session, 'step_index': 1, 'state': 'DONE', 'step_type': 'tool', 'tool_name': 'read_file'}},
                  {'event': 'step_update', 'step_update': {'conversation_id': session, 'step_index': 2, 'state': 'ACTIVE', 'step_type': 'agent_response', 'text_delta': encoded_block[:half]}},
                  {'event': 'step_update', 'step_update': {'conversation_id': session, 'step_index': 2, 'state': 'DONE', 'step_type': 'agent_response', 'text_delta': encoded_block[half:] + '\n'}},
                  {'event': 'result', 'result': {'conversation_id': session, 'status': 'SUCCESS', 'response': encoded_block + '\n',
                                                 'structured_output': block, 'num_turns': 1, 'usage': {'input_tokens': 10, 'output_tokens': 3}}}):
        print(json.dumps(event))
elif '--trust' in args:
    session = args[args.index('--resume') + 1] if '--resume' in args else str(uuid.uuid4())
    message = lambda text: {'type': 'assistant', 'session_id': session, 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': text}]}}
    # Reasoning arrives as deltas; the result event joins every assistant message, narration included.
    for event in ({'type': 'system', 'subtype': 'init', 'session_id': session},
                  {'type': 'thinking', 'subtype': 'delta', 'text': 'Weighing ', 'session_id': session},
                  {'type': 'thinking', 'subtype': 'delta', 'text': 'the brief', 'session_id': session},
                  {'type': 'thinking', 'subtype': 'completed', 'session_id': session},
                  message('I will read the evidence.'),
                  {'type': 'tool_call', 'subtype': 'started', 'session_id': session, 'tool_call': {'readToolCall': {'args': {'path': 'evidence.txt'}}}},
                  {'type': 'tool_call', 'subtype': 'completed', 'session_id': session, 'tool_call': {'readToolCall': {
                      'args': {'path': 'evidence.txt'}, 'result': {'success': {'content': 'evidence'}}}}},
                  message(json.dumps(block)),
                  {'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'I will read the evidence.' + json.dumps(block),
                   'session_id': session, 'usage': {'inputTokens': 10}}):
        print(json.dumps(event))
else:
    flag = '--resume' if '--resume' in args else '--session-id'
    session = args[args.index(flag) + 1]
    message = lambda *content: {'type': 'assistant', 'session_id': session, 'message': {'role': 'assistant', 'content': list(content)}}
    for event in ({'type': 'system', 'subtype': 'init', 'session_id': session},
                  message({'type': 'thinking', 'thinking': 'Weighing the brief'}),
                  message({'type': 'tool_use', 'name': 'Read', 'input': {'file_path': 'evidence.txt'}}),
                  message({'type': 'text', 'text': json.dumps(block)}),
                  {'type': 'result', 'subtype': 'success', 'session_id': session,
                   'is_error': False, 'result': json.dumps(block), 'usage': {'input_tokens': 10}, 'total_cost_usd': 0}):
        print(json.dumps(event))
