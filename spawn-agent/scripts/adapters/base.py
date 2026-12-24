"""Shared adapter base, result schema, JSON Schema validation, and error classification."""
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import uuid

PROTOCOL_VERSION = 1

VALID_JSON_TYPES = {'null', 'boolean', 'integer', 'number', 'string', 'array', 'object'}

DENIAL_PATTERN = re.compile(
    r'permission check failed|permission denied|approval denied|sandbox denied|'
    r'not permitted|requires approval|soft-denied|rejected by policy',
    re.IGNORECASE,
)
SANDBOX_ERROR_PATTERN = re.compile(
    r'sandbox.*(error|fail|unavailable|unsupported)',
    re.IGNORECASE,
)
QUOTA_PATTERN = re.compile(
    r'\b(?:rate[\s_-]?limit(?:ed|s)?|quota\s+(?:exceeded|exhausted|limit|reached)|'
    r'out\s+of\s+usage|usage\s+limit|insufficient[_\s]quota|too\s+many\s+requests|'
    r'http\s*429|status(?:\s+code)?[:\s]+429|error\s*429|'
    r'capacity\s+(?:exceeded|exhausted|limit)|credit\s+balance|billing\s+limit)\b',
    re.IGNORECASE,
)
AUTH_PATTERN = re.compile(
    r'\b(?:not\s+logged\s+in|authentication\s+required|unauthorized|login\s+required|'
    r'invalid\s+api\s+key|auth\s+login|http\s*401|status(?:\s+code)?[:\s]+401)\b',
    re.IGNORECASE,
)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    with temp.open('w', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def session_uuid():
    return str(uuid.uuid4())


def structured(text):
    text = text.strip()
    if text.startswith('```json\n') and text.endswith('\n```'):
        text = text[8:-4]
    elif text.startswith('```\n') and text.endswith('\n```'):
        text = text[4:-4]
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError('final response must be one JSON object')
    return value


def validate_schema_definition(schema, path='$'):
    """Validate that a caller-supplied JSON Schema object is structurally well-formed before launch."""
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        raise ValueError(f'{path}: schema must be a JSON object or boolean')
    if 'type' in schema:
        t = schema['type']
        if isinstance(t, str):
            if t not in VALID_JSON_TYPES:
                raise ValueError(f'{path}.type: unknown JSON type {t!r}')
        elif isinstance(t, list) and t and all(isinstance(item, str) and item in VALID_JSON_TYPES for item in t):
            pass
        else:
            raise ValueError(f'{path}.type must be a JSON type name or nonempty list of type names')
    if 'enum' in schema:
        if not isinstance(schema['enum'], list) or not schema['enum']:
            raise ValueError(f'{path}.enum must be a nonempty list')
    if 'required' in schema:
        req = schema['required']
        if not isinstance(req, list) or any(not isinstance(item, str) for item in req):
            raise ValueError(f'{path}.required must be a list of strings')
    if 'properties' in schema:
        props = schema['properties']
        if not isinstance(props, dict):
            raise ValueError(f'{path}.properties must be an object')
        for key, sub in props.items():
            validate_schema_definition(sub, f'{path}.properties.{key}')
    if 'additionalProperties' in schema:
        addl = schema['additionalProperties']
        if not isinstance(addl, (bool, dict)):
            raise ValueError(f'{path}.additionalProperties must be a boolean or schema object')
        if isinstance(addl, dict):
            validate_schema_definition(addl, f'{path}.additionalProperties')
    if 'items' in schema:
        items = schema['items']
        if not isinstance(items, (bool, dict)):
            raise ValueError(f'{path}.items must be a boolean or schema object')
        if isinstance(items, dict):
            validate_schema_definition(items, f'{path}.items')
    for bound in ('minLength', 'maxLength', 'minItems', 'maxItems'):
        if bound in schema:
            val = schema[bound]
            if type(val) is not int or val < 0:
                raise ValueError(f'{path}.{bound} must be a non-negative integer')
    for bound in ('minimum', 'maximum'):
        if bound in schema:
            val = schema[bound]
            if type(val) not in (int, float):
                raise ValueError(f'{path}.{bound} must be a number')


def _matches_json_type(value, expected):
    if expected == 'null':
        return value is None
    if expected == 'boolean':
        return type(value) is bool
    if expected == 'integer':
        return type(value) is int
    if expected == 'number':
        return type(value) in (int, float)
    if expected == 'string':
        return isinstance(value, str)
    if expected == 'array':
        return isinstance(value, list)
    if expected == 'object':
        return isinstance(value, dict)
    return True


def _json_equal(a, b):
    if type(a) is bool or type(b) is bool:
        return type(a) is type(b) and a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    return a == b


def validate_schema(value, schema, path='$'):
    """Dependency-free validator for standard JSON Schema object/array/primitive/enum/const/boolean constraints."""
    if schema is True:
        return
    if schema is False:
        raise ValueError(f'{path}: value disallowed by false schema')
    if not isinstance(schema, dict):
        raise ValueError(f'{path}: invalid schema node')
    if 'type' in schema:
        expected = schema['type']
        types = expected if isinstance(expected, list) else [expected]
        if not any(_matches_json_type(value, t) for t in types):
            raise ValueError(f'{path}: expected type {expected!r}, got {type(value).__name__}')
    if 'const' in schema and not _json_equal(value, schema['const']):
        raise ValueError(f'{path}: expected constant {schema["const"]!r}')
    if 'enum' in schema and not any(_json_equal(value, item) for item in schema['enum']):
        raise ValueError(f'{path}: value {value!r} not in enum {schema["enum"]!r}')
    if isinstance(value, str):
        if 'minLength' in schema and len(value) < schema['minLength']:
            raise ValueError(f'{path}: string shorter than minLength {schema["minLength"]}')
        if 'maxLength' in schema and len(value) > schema['maxLength']:
            raise ValueError(f'{path}: string longer than maxLength {schema["maxLength"]}')
    if type(value) in (int, float):
        if 'minimum' in schema and value < schema['minimum']:
            raise ValueError(f'{path}: {value} < minimum {schema["minimum"]}')
        if 'maximum' in schema and value > schema['maximum']:
            raise ValueError(f'{path}: {value} > maximum {schema["maximum"]}')
    if isinstance(value, list):
        if 'minItems' in schema and len(value) < schema['minItems']:
            raise ValueError(f'{path}: array shorter than minItems {schema["minItems"]}')
        if 'maxItems' in schema and len(value) > schema['maxItems']:
            raise ValueError(f'{path}: array longer than maxItems {schema["maxItems"]}')
        if 'items' in schema:
            items_schema = schema['items']
            for idx, item in enumerate(value):
                validate_schema(item, items_schema, f'{path}[{idx}]')
    if isinstance(value, dict):
        for req in schema.get('required') or ():
            if req not in value:
                raise ValueError(f'{path}: missing required property {req!r}')
        props = schema.get('properties') if isinstance(schema.get('properties'), dict) else {}
        addl = schema.get('additionalProperties', True)
        for key, prop_val in value.items():
            if key in props:
                validate_schema(prop_val, props[key], f'{path}.{key}')
            elif addl is False:
                raise ValueError(f'{path}: unexpected property {key!r}')
            elif isinstance(addl, dict):
                validate_schema(prop_val, addl, f'{path}.{key}')


def tail(text, lines=5):
    kept = [line for line in text.splitlines() if line.strip()]
    return kept[-lines:]


def stderr_notices(stderr):
    return [line.strip()[:200] for line in stderr.splitlines() if DENIAL_PATTERN.search(line)]


def classify_error_kind(error, stderr=''):
    combined = f'{error}\n{stderr}'
    if QUOTA_PATTERN.search(combined):
        return 'quota_exhausted'
    if AUTH_PATTERN.search(combined):
        return 'authentication'
    if SANDBOX_ERROR_PATTERN.search(combined):
        return 'sandbox_error'
    return 'harness_error'


@dataclass
class RunResult:
    outcome: str = 'failed'
    harness: str = ''
    model: str | None = None  # exact model the harness confirmed, never the requested one
    session_id: str | None = None
    exit_status: int | None = None
    text: str = ''
    structured_output: dict | None = None
    result_file: str | None = None
    permission_notices: list[str] = field(default_factory=list)
    stderr_tail: list[str] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    error: str = ''
    error_kind: str | None = None
    confirmed_inactive: bool | None = None
    had_activity: bool = False
    replied: bool = True  # whether the model said anything; true unless the captured output shows it did not
    protocol_version: int = PROTOCOL_VERSION

    def to_dict(self):
        return asdict(self)


class HarnessAdapter:
    name = ''
    supported_modes = ('read-only', 'edit', 'full', 'bypass')
    settings_keys = {'model', 'effort', 'executable'}

    def check(self, settings):
        mode = settings.get('mode', 'read-only')
        if mode not in self.supported_modes:
            raise ValueError(
                f'{self.name} does not support --mode {mode}; supported modes: {", ".join(self.supported_modes)}'
            )

    def environment(self, settings):
        return None

    def prepare_prompt(self, prompt, settings):
        return prompt

    def session_unavailable(self, stderr, session_id):
        return False

    def command(self, session_id, settings):
        raise NotImplementedError

    def parse(self, output, code, session_id, *, stderr='', schema_required=False):
        raise NotImplementedError

    def is_reply(self, event):
        """Whether one native output event carries words or a structured answer from the model; reasoning and tool use do not."""
        raise NotImplementedError

    def replied(self, output):
        for line in filter(str.strip, output.splitlines()):
            try:
                event = json.loads(line)
                if not isinstance(event, dict) or self.is_reply(event):
                    return True
            except (ValueError, TypeError, AttributeError, KeyError):
                return True  # a damaged line may be the reply
        return False

    def structured_reply(self, text, native=None):
        """The reply object from the harness's structured output field, else from its text; ValueError if neither parses."""
        return native if isinstance(native, dict) else structured(text)

    def block(self, result, notices, error, *, native=None, schema_required=False):
        """Mark a turn with denied tool calls as blocked, keeping whatever reply it still gave."""
        result.permission_notices = notices
        result.outcome = 'blocked'
        result.error_kind = 'permission_denied'
        result.error = error
        if schema_required:
            try:
                result.structured_output = self.structured_reply(result.text, native)
            except ValueError:
                pass
        return result


def finalize_result(adapter, output, stderr, code, expected_session, *, schema_required=False, schema=None):
    require_schema = schema_required or (schema is not None)
    result = adapter.parse(output, code, expected_session, stderr=stderr, schema_required=require_schema)
    result.harness = adapter.name
    result.protocol_version = PROTOCOL_VERSION
    result.replied = adapter.replied(output)
    if schema is not None and (result.outcome == 'completed' or result.structured_output is not None):
        try:
            validate_schema(result.structured_output, schema)
        except ValueError as exc:
            if result.outcome == 'blocked' and not result.text.strip():
                # The reply exists nowhere else, and a blocked one is evidence even when incomplete.
                result.text = json.dumps(result.structured_output, ensure_ascii=False)
            result.structured_output = None
            if result.outcome == 'completed':
                result.outcome = 'failed'
                result.error_kind = 'invalid_output'
                result.error = f'Structured output failed JSON Schema validation: {exc}'
    if (
        expected_session
        and code != 0
        and not output.strip()
        and result.outcome == 'failed'
        and adapter.session_unavailable(stderr, expected_session)
    ):
        result.session_id = expected_session
        result.outcome = 'session_unavailable'
        result.error_kind = 'session_unavailable'
        result.error = 'Saved session is no longer available for resume'
    notices = stderr_notices(stderr)
    if notices:
        result.permission_notices = list(result.permission_notices) + notices
    result.stderr_tail = tail(stderr)
    if result.outcome == 'failed' and code != 0 and not output.strip() and stderr.strip():
        result.error_kind = classify_error_kind(result.error, stderr)
        result.error = f'{adapter.name} exited with status {code}: {result.stderr_tail[-1]}'
    if result.outcome != 'completed' and not result.error_kind:
        if result.outcome == 'blocked':
            result.error_kind = 'permission_denied'
        elif result.outcome == 'session_unavailable':
            result.error_kind = 'session_unavailable'
        elif result.outcome == 'timed_out':
            result.error_kind = 'timed_out'
        else:
            result.error_kind = classify_error_kind(result.error, stderr)
    return result
