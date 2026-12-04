# Google Antigravity CLI (`agy -p`)

## Environment inheritance

- The current directory is the workspace. Cached auth and settings come from `~/.gemini/antigravity-cli/settings.json`.
- Run from the intended workspace. Repeat `--add-dir <path>` only for extra workspace roots. Workspace reads and writes are auto-allowed, so each added directory broadens access.
- Pass `--model <model-id>` and `--effort low|medium|high|xhigh|max` explicitly (levels vary by model). Discover model IDs with `agy models`; do not copy an ID from an example. Never select a Claude model on Antigravity; run Claude through Claude Code.
- Pass `--agent <name>` only when the caller requests a configured agent. List configured agents with `agy agents`.
- Print mode expands slash commands and skills by default. Add `--disable-slash-commands` when automation must treat the prompt literally.
- Lean start: add `--disable-slash-commands`. No per-run flag skips MCP servers, plugins, or tool definitions.

## Permissions

- Headless runs cannot prompt. An operation left at `ask` is soft-denied. The run can continue, exit 0, and write only a notice to stderr. Pre-authorize every required operation and inspect stderr even after apparent success.
- Prefer narrow `action(target)` entries under `permissions.allow` and `permissions.deny`, either per run with `--settings '<json-or-path>'` or in `~/.gemini/antigravity-cli/settings.json`. Actions include `read_file`, `write_file`, `read_url`, `execute_url`, `download_url`, `command`, `unsandboxed`, and `mcp`. Deny overrides ask, which overrides allow.
- Do not silently rewrite a developer's persistent permission settings. Pass per-run rules with `--settings`, or have the caller provision persistent rules.
- `--mode plan` only for a read-only plan. `--mode accept-edits` auto-approves workspace edits; `--mode auto` also approves outside-workspace reads and safe commands on personal accounts with a terminal sandbox, falling back to `default` when unavailable. Shell, web, MCP, and outside-workspace writes still need permission rules.
- There is no read-only flag for Q&A; deny `write_file(*)` and `command(*)` via `--settings`, or use an external read-only mount, container, or disposable copy, not the prompt.
- `--sandbox` restricts terminal commands when the host supports it. It does not approve commands or replace fine-grained rules.
- `--dangerously-skip-permissions` is the fully unattended bypass grant, approving every tool call including writes and commands.

## Bounding

- Always set `--print-timeout <duration>`; otherwise print mode has no time limit (`0s`). Set the host's timeout slightly higher so the CLI can emit its terminal result first.

## Output

- Always pass `--output-format` explicitly. Use `text` only for human-readable output.
- `--output-format json` emits one JSON object after completion. Accept it only when the process exits 0, the object parses, and `.status == "SUCCESS"`. Retain `.conversation_id` if continuation may be needed. Final text is `.response`; schema-constrained data is `.structured_output`.
- `--output-format stream-json` emits NDJSON. Require one initial `init` event and exactly one terminal `result` event whose `.result.status` is `SUCCESS`. Reject malformed streams, missing or duplicate terminal events, and every other terminal status.
- Read response deltas only from `step_update` events with `step_type` `agent_response`; concatenate `text_delta` with no extra separators. Ignore unknown event fields.
- Keep stdout and stderr separate: responses and machine-readable events on stdout; diagnostics, permission notices, and authentication errors on stderr.
- Treat every terminal status other than `SUCCESS` as failure: `ERROR`, `CANCELED`, `INTERRUPTED`, `INVALID`, `WAITING`, `RUNNING`.
- Add `--json-schema '<schema-or-path>'` with JSON or streaming JSON when the caller needs typed output. In streaming mode, the schema applies to the terminal `result` event.

## Resume

- Capture `conversation_id` from JSON output or the streaming `init`/`result` event. Continue with `--conversation "$conversation_id"`; use `--continue` (`-c`) only for the most recent conversation.
- Resume from the intended workspace and repeat model, effort, additional directories, execution mode, sandbox, timeout, and output settings. A resumed run does not restore the caller's flags.

## Templates

Set `agy_model_id` to an ID returned by `agy models`. These examples assume the required fine-grained permission rules are already present.

```bash
agy_model_id='replace-with-a-current-model-id'

# Produce a bounded read-only implementation plan
timeout 330 agy -p "Plan a minimal fix for the failing authentication tests; do not edit files" \
  --mode plan --model "$agy_model_id" --effort medium \
  --output-format json --print-timeout 5m

# Apply a bounded edit and stream progress; allow required test commands separately
timeout 930 agy -p "Fix the failing tests in tests/unit; do not change public APIs and do not spawn other agents" \
  --mode accept-edits --sandbox --model "$agy_model_id" --effort medium \
  --output-format stream-json --print-timeout 15m

# Request a schema-constrained result without prompt expansion
timeout 330 agy -p "Parse semantic version v2.14.3 into major, minor, and patch integers" \
  --disable-slash-commands --model "$agy_model_id" --effort low \
  --output-format json --print-timeout 5m \
  --json-schema '{"type":"object","properties":{"major":{"type":"integer"},"minor":{"type":"integer"},"patch":{"type":"integer"}},"required":["major","minor","patch"]}' \
  | jq '.structured_output'
```

## Authentication

- An `authentication required` error is fixed by the user launching `agy` interactively and completing browser or SSH authentication.
- Install docs: <https://antigravity.google/docs/cli/install>. Its installer is remote; leave running it to the user.

## Antigravity-specific gotchas

- `agy` without `-p`, `--print`, or `--prompt` launches the interactive TUI. Always use print mode for a headless subtask.
- `--mode` selects `plan`, `accept-edits`, or `auto`; it is not a complete permission policy. Fine-grained rules still govern tool access.
- `--sandbox` restricts terminal execution; it does not make workspace file access read-only.
- Official docs: <https://antigravity.google/docs/cli/headless>, <https://antigravity.google/docs/cli/permissions>, and <https://antigravity.google/docs/cli/install>.
