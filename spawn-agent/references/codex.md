# Codex CLI (`codex`)

## Model selection

- `codex debug models` prints about 1 MB of JSON. Extract only `slug` (the ID), `description` and `supported_reasoning_levels[].effort` from `models[]` entries whose `visibility` is `list`.

## Environment & lean mode

- Loads user and trusted-project configuration, instructions, skills, plugins, hooks, and MCP servers.
- `--lean` disables memories and skill listings; Codex has no per-run flag that skips MCP servers or built-in tool definitions.

## Permissions & bounds

- Uses `approval_policy="never"` so headless runs fail closed instead of prompting.
- `read-only` uses `--sandbox read-only` and disables every enabled MCP server reported by `codex mcp list --json` for `--cwd`; `edit` and `full` use `workspace-write` (without network access by itself), adding `--scratch-dir` to `writable_roots` when supplied; `bypass` uses `--dangerously-bypass-approvals-and-sandbox`.
- Rejects `--allow`: Codex governs access through sandbox modes and writable roots, not per-tool allowlists.
- Rejects Claude-only bounds (`--max-turns`, `--max-budget-usd`, `--prompt-cache-ttl`, `--append-system-prompt`).

## Authentication & install

- Authentication error: have the user run `codex login`.
- In CI, let the existing secret manager expose `CODEX_API_KEY` only to the `codex` process.
- Install: <https://learn.chatgpt.com/docs/codex/cli>.

## Gotchas

- `run.py` passes `--skip-git-repo-check`, reads the prompt from stdin, and switches from `--cd`/`--sandbox` on start to `-c sandbox_mode=...` on resume.
- Do not use `codex mcp-server` to run a subtask; it exposes Codex as an MCP server.
- Docs: <https://learn.chatgpt.com/docs/non-interactive-mode> and <https://learn.chatgpt.com/docs/developer-commands?surface=cli#cli-codex-exec>.
