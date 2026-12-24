# Cursor Agent (`agent`)

## Model selection

- `agent models` lists the account's IDs and display names; read the version from the display name when the ID abbreviates it. Effort is the ID's suffix, such as `-high`; `run.py` rejects `--effort`.
- Never select a GPT or Claude model on Cursor; `run.py` rejects them. Run those on Codex or Claude Code.

## Environment & lean mode

- Loads `.cursor/rules`, root `AGENTS.md` and `CLAUDE.md`, and configured MCP servers from `--cwd`.
- `--lean` omits MCP and plugin flags (already off by default); Cursor has no per-run flag to skip rules, skills, or tool definitions.

## Permissions & bounds

- Headless invocation passes `--trust` for `--cwd`; run only against workspaces you trust.
- `read-only` uses `--mode ask`.
- Rejects `--mode edit` and `--allow`: Cursor has no edit-only mode or per-tool allowlist without `--force`. Use `--mode full` (or `bypass`) in a trusted workspace when edits or commands are required.
- Rejects `--no-web`: Cursor has no per-run switch that disables web search.
- Sandbox startup errors on stderr fail the run (`error_kind: "sandbox_error"`) even if the process exits 0.

## Authentication & install

- Login error: have the user run `agent login` (`agent status` for troubleshooting).
- In CI, let the existing secret manager provide `CURSOR_API_KEY` rather than passing `--api-key`.
- Install: <https://cursor.com/docs/cli/installation>.

## Gotchas

- `cursor` is the editor; the Agent CLI binary is `agent`.
- Resuming a session Cursor no longer holds silently starts an empty session under the same ID rather than returning `session_unavailable`.
- `--schema` is appended to the prompt and validated locally against standard JSON Schema constraints after the run; Cursor has no native schema flag.
- Docs: <https://cursor.com/docs/cli/headless> and <https://cursor.com/docs/cli/using>.
