#!/usr/bin/env python3
"""Run one scoped headless coding-agent CLI invocation and verify its output protocol."""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from adapters import HARNESSES, get_adapter
from adapters.base import PROTOCOL_VERSION, RunResult, atomic_json, finalize_result, validate_schema_definition


CLAUDE_ONLY_FLAGS = {
    'max_turns': '--max-turns',
    'max_budget_usd': '--max-budget-usd',
    'prompt_cache_ttl': '--prompt-cache-ttl',
    'append_system_prompt': '--append-system-prompt',
}

RUNNER_OWNED_RECORDS = ('command.json', 'process.json', 'stdout', 'stderr', 'exit.json', 'terminal.json')


def _is_existing_file(raw):
    if not raw or '\n' in raw or '\0' in raw or len(raw) > 1024:
        return False
    try:
        return Path(raw).is_file()
    except OSError:
        return False


def load_json_or_file(raw, label):
    text = raw
    if not raw.lstrip().startswith('{') and _is_existing_file(raw):
        try:
            text = Path(raw).read_text(encoding='utf-8')
        except OSError as exc:
            raise ValueError(f'cannot read {label} file {raw}: {exc}') from exc
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f'{label} must be valid JSON or a path to a JSON file: {exc}') from exc
    if not isinstance(data, dict):
        raise ValueError(f'{label} must be a JSON object')
    return data


def load_text_or_file(raw):
    if raw is None:
        return None
    if _is_existing_file(raw):
        return Path(raw).read_text(encoding='utf-8')
    return raw


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description='Run one headless coding-agent CLI invocation and return a verified JSON result.',
        epilog='Exit codes: 0 completed, 1 invocation/protocol failure, 2 invalid arguments or unsupported capability.',
    )
    parser.add_argument('--protocol-version', action='store_true',
                        help='Print protocol version and supported harnesses as JSON and exit 0')
    parser.add_argument('--harness', choices=HARNESSES, help='Target CLI harness')
    parser.add_argument('--model', help='Explicit model ID for the target harness')
    parser.add_argument('--effort', help='Reasoning effort level where supported')
    parser.add_argument('--mode', choices=('read-only', 'edit', 'full', 'bypass'), default='read-only',
                        help='Capability boundary; default read-only')
    parser.add_argument('--cwd', default=os.getcwd(), help='Working directory for the invocation')
    parser.add_argument('--read-dir', action='append', default=[], metavar='DIR',
                        help='Additional readable directory (repeatable)')
    parser.add_argument('--scratch-dir', metavar='DIR', help='Writable scratch directory outside cwd')
    parser.add_argument('--allow', action='append', default=[], metavar='RULE',
                        help='Additional per-tool permission rule where supported (repeatable)')
    web_group = parser.add_mutually_exclusive_group()
    web_group.add_argument('--web', dest='web', action='store_true', default=True, help='Enable web retrieval (default)')
    web_group.add_argument('--no-web', dest='web', action='store_false', help='Disable web retrieval where supported')
    parser.add_argument('--lean', action='store_true', help='Use harness lean-start flags and skip automatic skill-root grants')
    parser.add_argument('--resume', metavar='SESSION_ID', help='Resume an existing native session ID')
    parser.add_argument('--schema', metavar='JSON_OR_FILE', help='JSON Schema object (inline JSON or file path) for structured output')
    parser.add_argument('--append-system-prompt', metavar='TEXT_OR_FILE',
                        help='Extra system prompt text or file path (Claude only)')
    parser.add_argument('--timeout', type=float, help='Wall-clock timeout in seconds; omit for no runner timeout')
    parser.add_argument('--max-turns', type=int, help='Maximum agent turns (Claude only)')
    parser.add_argument('--max-budget-usd', type=float, help='Maximum USD budget (Claude only)')
    parser.add_argument('--prompt-cache-ttl', choices=('5m', '1h'), help='Prompt cache TTL (Claude only)')
    parser.add_argument('--executable', help='Explicit harness executable path')
    parser.add_argument('--attempt-dir', metavar='DIR',
                        help='Persist input.txt, command.json, process.json, stdout, stderr, exit.json, and terminal.json here')
    parser.add_argument('--result', metavar='FILE', help='Write final response text to FILE')
    prompt_group = parser.add_mutually_exclusive_group()
    prompt_group.add_argument('--prompt', help='Prompt text (default: read from stdin)')
    prompt_group.add_argument('--prompt-file', metavar='FILE', help='Read prompt text from FILE')
    parser.add_argument('--inherit-process-group', action='store_true',
                        help='Run child in this process group so a supervising runner can kill the whole tree atomically')
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument('--check', action='store_true',
                            help='Validate flags and harness capabilities without launching a process')
    mode_group.add_argument('--parse-attempt', metavar='DIR',
                            help='Read-only offline parse of persisted stdout/stderr/exit.json in DIR')
    parser.add_argument('--schema-required', action='store_true',
                        help='With --parse-attempt: require structured JSON output even if exit.json lacks schema_required')
    parser.add_argument('--session-id', metavar='ID',
                        help='With --parse-attempt: expected session ID override')
    return parser.parse_args(argv)


def usage_error(message, harness=''):
    payload = RunResult(
        outcome='failed',
        harness=harness,
        error=message,
        error_kind='unsupported_capability',
    ).to_dict()
    print(json.dumps(payload, ensure_ascii=False))
    return 2


def validate_and_build_settings(args):
    if not args.harness:
        raise ValueError('--harness is required')
    adapter = get_adapter(args.harness)
    if not args.model or not args.model.strip():
        raise ValueError('--model is required')
    if args.timeout is not None and (not math.isfinite(args.timeout) or args.timeout <= 0):
        raise ValueError('--timeout must be a finite positive number of seconds')
    if args.max_turns is not None and args.max_turns < 1:
        raise ValueError('--max-turns must be a positive integer')
    if args.max_budget_usd is not None and (not math.isfinite(args.max_budget_usd) or args.max_budget_usd <= 0):
        raise ValueError('--max-budget-usd must be positive and finite')
    if args.harness != 'claude':
        for attr, flag in CLAUDE_ONLY_FLAGS.items():
            if getattr(args, attr) is not None:
                raise ValueError(f'{flag} is only supported on claude')
    schema = load_json_or_file(args.schema, '--schema') if args.schema else None
    if schema is not None:
        validate_schema_definition(schema)
    append_system_prompt = load_text_or_file(args.append_system_prompt)
    cwd = os.path.abspath(args.cwd)
    resolve_rel = lambda p: os.path.abspath(p) if os.path.isabs(p) else os.path.abspath(os.path.join(cwd, p))
    settings = {
        'model': args.model.strip(),
        'effort': args.effort,
        'mode': args.mode,
        'cwd': cwd,
        'read_dirs': [resolve_rel(d) for d in (args.read_dir or ())],
        'scratch_dir': resolve_rel(args.scratch_dir) if args.scratch_dir else None,
        'allow': list(args.allow or ()),
        'web': args.web,
        'lean': args.lean,
        'schema': schema,
        'append_system_prompt': append_system_prompt,
        'max_turns': args.max_turns,
        'max_budget_usd': args.max_budget_usd,
        'prompt_cache_ttl': args.prompt_cache_ttl,
    }
    if args.executable:
        settings['executable'] = args.executable
    adapter.check(settings)
    return adapter, settings


def parse_attempt_dir(args):
    if not args.harness:
        return usage_error('--harness is required with --parse-attempt')
    adapter = get_adapter(args.harness)
    attempt = Path(os.path.abspath(args.parse_attempt))
    exit_path = attempt / 'exit.json'
    stdout_path = attempt / 'stdout'
    stderr_path = attempt / 'stderr'
    if not exit_path.is_file() or not stdout_path.is_file():
        result = RunResult(
            outcome='indeterminate',
            harness=adapter.name,
            error='No durable completion evidence (exit.json or stdout missing); invocation may have executed',
            error_kind='invalid_output',
        )
        print(json.dumps(result.to_dict(), ensure_ascii=False))
        return 1
    try:
        exit_record = json.loads(exit_path.read_text(encoding='utf-8'))
        code = exit_record['exit_status']
        if type(code) is not int:
            raise ValueError('exit_status must be an integer')
        if exit_record.get('confirmed_inactive') is False:
            result = RunResult(
                outcome='indeterminate',
                harness=adapter.name,
                session_id=args.session_id if args.session_id is not None else exit_record.get('session_id'),
                exit_status=code,
                error='descendant processes remained active after harness exit; cannot confirm completion',
                error_kind='harness_error',
                confirmed_inactive=False,
                had_activity=True,
            )
            print(json.dumps(result.to_dict(), ensure_ascii=False))
            return 1
        terminal_path = attempt / 'terminal.json'
        if terminal_path.is_file():
            term_record = json.loads(terminal_path.read_text(encoding='utf-8'))
            if isinstance(term_record, dict) and (
                term_record.get('confirmed_inactive') is False or term_record.get('outcome') == 'indeterminate'
            ):
                result = RunResult(
                    outcome='indeterminate',
                    harness=adapter.name,
                    session_id=term_record.get('session_id') if isinstance(term_record.get('session_id'), str) else exit_record.get('session_id'),
                    exit_status=code,
                    error=str(term_record.get('error') or 'persisted terminal record reports uncertain completion'),
                    error_kind=term_record.get('error_kind') if isinstance(term_record.get('error_kind'), str) else 'harness_error',
                    confirmed_inactive=term_record.get('confirmed_inactive') if isinstance(term_record.get('confirmed_inactive'), bool) else False,
                    had_activity=bool(term_record.get('had_activity', True)),
                )
                print(json.dumps(result.to_dict(), ensure_ascii=False))
                return 1
        expected_session = args.session_id if args.session_id is not None else exit_record.get('session_id')
        schema = load_json_or_file(args.schema, '--schema') if args.schema else None
        if schema is not None:
            validate_schema_definition(schema)
        if schema is None and exit_record.get('schema_file'):
            schema_file = attempt / exit_record['schema_file']
            if not schema_file.is_file():
                raise ValueError(f'referenced schema file {exit_record["schema_file"]!r} is missing')
            schema = json.loads(schema_file.read_text(encoding='utf-8'))
            validate_schema_definition(schema)
        schema_required = args.schema_required or bool(exit_record.get('schema_required', False)) or (schema is not None)
        output = stdout_path.read_text(encoding='utf-8', errors='replace')
        stderr = stderr_path.read_text(encoding='utf-8', errors='replace') if stderr_path.is_file() else ''
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = RunResult(
            outcome='indeterminate',
            harness=adapter.name,
            error=f'Cannot read persisted attempt records: {exc}',
            error_kind='invalid_output',
        )
        print(json.dumps(result.to_dict(), ensure_ascii=False))
        return 1
    result = finalize_result(
        adapter, output, stderr, code, expected_session,
        schema_required=schema_required, schema=schema,
    )
    print(json.dumps(result.to_dict(), ensure_ascii=False))
    return 0 if result.outcome == 'completed' else 1


def _cut_stream(output):
    """The readable events of a stream cut off mid-run, and whether their absence or damage hides what the run did."""
    readable, hidden = [], not output.strip()
    for line in output.splitlines():
        try:
            json.loads(line)
            readable.append(line)
        except ValueError:
            hidden = hidden or bool(line.strip())
    return '\n'.join(readable), hidden


def _group_is_dead(pgid):
    try:
        os.killpg(pgid, 0)
        return False
    except ProcessLookupError:
        return True
    except PermissionError:
        return False


def _terminate_child(proc, separate_group):
    if proc.poll() is not None:
        if not separate_group:
            return True
        if _group_is_dead(proc.pid):
            return True
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            if separate_group:
                os.killpg(proc.pid, sig)
            else:
                proc.send_signal(sig)
        except ProcessLookupError:
            return True
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if proc.poll() is not None and (not separate_group or _group_is_dead(proc.pid)):
                return True
            time.sleep(0.05)
        if proc.poll() is not None and (not separate_group or _group_is_dead(proc.pid)):
            return True
    if not separate_group:
        return proc.poll() is not None
    return _group_is_dead(proc.pid)


def execute_run(args, adapter, settings):
    if args.prompt is not None:
        prompt = args.prompt
    elif args.prompt_file is not None:
        try:
            prompt = Path(args.prompt_file).read_text(encoding='utf-8')
        except OSError as exc:
            return usage_error(f'cannot read prompt file {args.prompt_file}: {exc}', args.harness)
    else:
        prompt = sys.stdin.read()

    prompt = adapter.prepare_prompt(prompt, settings)
    temp_dir = None
    if args.attempt_dir:
        attempt = Path(os.path.abspath(args.attempt_dir))
        if attempt.exists():
            stale = [name for name in RUNNER_OWNED_RECORDS if (attempt / name).exists()]
            if stale:
                return usage_error(
                    f'attempt directory {attempt} already contains records ({", ".join(stale)}); use a fresh --attempt-dir',
                    args.harness,
                )
        attempt.mkdir(parents=True, exist_ok=True)
    else:
        temp_dir = tempfile.TemporaryDirectory(prefix='spawn-agent-')
        attempt = Path(os.path.abspath(temp_dir.name))
    settings['attempt_dir'] = str(attempt)
    schema = settings.get('schema')
    schema_required = bool(schema)

    try:
        if schema is not None:
            atomic_json(attempt / 'schema.json', schema)
        prompt_path = attempt / 'input.txt'
        prompt_path.write_text(prompt, encoding='utf-8')
        command, expected_session = adapter.command(args.resume, settings)
        executable = command[0]
        if not (Path(executable).is_file() or shutil.which(executable)):
            result = RunResult(
                outcome='failed',
                harness=adapter.name,
                session_id=args.resume,
                error=f'Harness executable not found: {executable}',
                error_kind='launch_failed',
                confirmed_inactive=True,
                had_activity=False,
                replied=False,
            )
            if args.attempt_dir:
                atomic_json(attempt / 'terminal.json', result.to_dict())
            print(json.dumps(result.to_dict(), ensure_ascii=False))
            return 1

        atomic_json(attempt / 'command.json', {'argv': command, 'cwd': settings['cwd']})
        env = adapter.environment(settings)
        separate_group = not args.inherit_process_group
        cancelled_by_signal = {'sig': None}
        proc_holder = {'proc': None}

        def handle_signal(signum, _frame):
            cancelled_by_signal['sig'] = signum
            proc = proc_holder['proc']
            if proc is not None and proc.poll() is None:
                try:
                    if separate_group:
                        os.killpg(proc.pid, signal.SIGTERM)
                    else:
                        proc.terminate()
                except ProcessLookupError:
                    pass

        prev_term = signal.signal(signal.SIGTERM, handle_signal)
        prev_int = signal.signal(signal.SIGINT, handle_signal)
        timed_out = False
        confirmed_inactive = None
        code = None
        launched_proc = None
        parsed_result = None
        try:
            try:
                with (
                    prompt_path.open('rb') as stdin_stream,
                    (attempt / 'stdout').open('wb') as stdout_stream,
                    (attempt / 'stderr').open('wb') as stderr_stream,
                ):
                    if cancelled_by_signal['sig'] is not None:
                        result = RunResult(
                            outcome='failed',
                            harness=adapter.name,
                            session_id=args.resume,
                            error='cancelled before launch',
                            error_kind='cancelled',
                            confirmed_inactive=True,
                            had_activity=False,
                            replied=False,
                        )
                        if args.attempt_dir:
                            atomic_json(attempt / 'terminal.json', result.to_dict())
                        print(json.dumps(result.to_dict(), ensure_ascii=False))
                        return 1
                    try:
                        proc = subprocess.Popen(
                            command,
                            cwd=settings['cwd'],
                            stdin=stdin_stream,
                            stdout=stdout_stream,
                            stderr=stderr_stream,
                            start_new_session=separate_group,
                            env=env,
                        )
                    except OSError as exc:
                        result = RunResult(
                            outcome='failed',
                            harness=adapter.name,
                            session_id=args.resume,
                            error=f'Failed to launch {executable}: {exc}',
                            error_kind='launch_failed',
                            confirmed_inactive=True,
                            had_activity=False,
                            replied=False,
                        )
                        if args.attempt_dir:
                            atomic_json(attempt / 'terminal.json', result.to_dict())
                        print(json.dumps(result.to_dict(), ensure_ascii=False))
                        return 1
                    proc_holder['proc'] = proc
                    launched_proc = proc
                    atomic_json(attempt / 'process.json', {'pid': proc.pid})
                    deadline = (time.monotonic() + args.timeout) if args.timeout is not None else None
                    while True:
                        if cancelled_by_signal['sig'] is not None:
                            confirmed_inactive = _terminate_child(proc, separate_group)
                            code = proc.poll()
                            break
                        if deadline is not None:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                timed_out = True
                                confirmed_inactive = _terminate_child(proc, separate_group)
                                code = proc.poll()
                                break
                            wait_slice = min(0.1, remaining)
                        else:
                            wait_slice = 0.1
                        try:
                            code = proc.wait(timeout=wait_slice)
                            if cancelled_by_signal['sig'] is not None:
                                confirmed_inactive = _terminate_child(proc, separate_group)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                    # Even after an ordinary exit, verify and clean up any surviving descendants in our group.
                    if separate_group and confirmed_inactive is None:
                        if _group_is_dead(proc.pid):
                            confirmed_inactive = True
                        else:
                            confirmed_inactive = _terminate_child(proc, True)
                    stdout_stream.flush()
                    stderr_stream.flush()
                    os.fsync(stdout_stream.fileno())
                    os.fsync(stderr_stream.fileno())
            finally:
                signal.signal(signal.SIGTERM, prev_term)
                signal.signal(signal.SIGINT, prev_int)

            output = (attempt / 'stdout').read_text(encoding='utf-8', errors='replace')
            stderr = (attempt / 'stderr').read_text(encoding='utf-8', errors='replace')

            if timed_out or cancelled_by_signal['sig'] is not None:
                events, hidden = _cut_stream(output)
                partial = finalize_result(
                    adapter, events, stderr, code if code is not None else -1,
                    expected_session, schema_required=schema_required, schema=schema,
                )
                partial.had_activity = partial.had_activity or hidden
                partial.replied = adapter.replied(output)
                parsed_result = partial
                if confirmed_inactive is False:
                    outcome = 'indeterminate'
                    error_kind = 'timed_out' if timed_out else 'cancelled'
                    error = (
                        f'invocation timed out after {args.timeout}s; process termination unconfirmed'
                        if timed_out else
                        'invocation cancelled; process termination unconfirmed'
                    )
                elif timed_out:
                    outcome = 'timed_out'
                    error_kind = 'timed_out'
                    error = f'invocation timed out after {args.timeout}s'
                else:
                    outcome = 'failed'
                    error_kind = 'cancelled'
                    error = 'invocation cancelled'
                result = RunResult(
                    outcome=outcome,
                    harness=adapter.name,
                    model=partial.model,
                    session_id=partial.session_id,
                    exit_status=code,
                    text=partial.text,
                    structured_output=None,
                    permission_notices=partial.permission_notices,
                    stderr_tail=partial.stderr_tail,
                    usage=partial.usage,
                    error=error,
                    error_kind=error_kind,
                    confirmed_inactive=confirmed_inactive,
                    had_activity=partial.had_activity,
                    replied=partial.replied,
                )
                if args.attempt_dir:
                    atomic_json(attempt / 'terminal.json', result.to_dict())
                print(json.dumps(result.to_dict(), ensure_ascii=False))
                return 1

            atomic_json(attempt / 'exit.json', {
                'exit_status': code,
                'session_id': expected_session,
                'harness': adapter.name,
                'schema_required': schema_required,
                'schema_file': 'schema.json' if schema is not None else None,
                'confirmed_inactive': confirmed_inactive,
            })
            result = finalize_result(
                adapter, output, stderr, code, expected_session,
                schema_required=schema_required, schema=schema,
            )
            parsed_result = result
            result.confirmed_inactive = confirmed_inactive
            if confirmed_inactive is False:
                result.outcome = 'indeterminate'
                result.error_kind = 'harness_error'
                result.error = 'descendant processes remained active after harness exit'
            if args.result and (result.outcome == 'completed' or result.text):
                result_path = Path(args.result)
                try:
                    result_path.parent.mkdir(parents=True, exist_ok=True)
                    result_path.write_text(result.text, encoding='utf-8')
                    result.result_file = str(result_path)
                except OSError as exc:
                    result.outcome = 'failed'
                    result.error_kind = 'result_write_failed'
                    result.error = f'harness completed (exit {code}), but failed to write --result file {args.result}: {exc}'
            if args.attempt_dir:
                atomic_json(attempt / 'terminal.json', result.to_dict())
            print(json.dumps(result.to_dict(), ensure_ascii=False))
            return 0 if result.outcome == 'completed' else 1
        except Exception as exc:
            if launched_proc is not None and (launched_proc.poll() is None or (separate_group and not _group_is_dead(launched_proc.pid))):
                confirmed_inactive = _terminate_child(launched_proc, separate_group)
            elif launched_proc is not None and separate_group and confirmed_inactive is None:
                confirmed_inactive = _group_is_dead(launched_proc.pid)
            preserved_session = (parsed_result.session_id if parsed_result and parsed_result.session_id else expected_session)
            preserved_model = parsed_result.model if parsed_result else None
            preserved_usage = parsed_result.usage if parsed_result else {}
            preserved_text = parsed_result.text if parsed_result else ''
            preserved_activity = parsed_result.had_activity if parsed_result is not None else (launched_proc is not None)
            result = RunResult(
                outcome='indeterminate',
                harness=adapter.name,
                model=preserved_model,
                session_id=preserved_session,
                exit_status=code if code is not None else (launched_proc.poll() if launched_proc is not None else None),
                text=preserved_text,
                usage=preserved_usage,
                error=f'Post-launch runner failure: {type(exc).__name__}: {exc}',
                error_kind='harness_error',
                confirmed_inactive=confirmed_inactive if separate_group else None,
                had_activity=preserved_activity,
                replied=parsed_result.replied if parsed_result is not None else launched_proc is not None,
            )
            if args.attempt_dir:
                try:
                    atomic_json(attempt / 'terminal.json', result.to_dict())
                except OSError:
                    pass
            print(json.dumps(result.to_dict(), ensure_ascii=False))
            return 1
    finally:
        if temp_dir is not None:
            temp_dir.cleanup()


def main(argv=None):
    args = parse_args(argv)
    if args.protocol_version:
        print(json.dumps({'protocol_version': PROTOCOL_VERSION, 'harnesses': list(HARNESSES)}))
        return 0
    if args.parse_attempt:
        return parse_attempt_dir(args)
    try:
        adapter, settings = validate_and_build_settings(args)
    except (ValueError, OSError) as exc:
        return usage_error(str(exc), args.harness or '')
    if args.check:
        print(json.dumps({
            'ok': True,
            'protocol_version': PROTOCOL_VERSION,
            'harness': adapter.name,
            'mode': settings['mode'],
            'web': settings['web'],
        }))
        return 0
    return execute_run(args, adapter, settings)


if __name__ == '__main__':
    sys.exit(main())
