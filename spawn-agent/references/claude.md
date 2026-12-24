# Claude Code (`claude`)

## Model selection

- `--model` takes `fable`, `opus` or `sonnet` as an alias for that family's newest version; there is no listing command. `--effort` takes `low|medium|high|xhigh|max`.

## Environment & lean mode

- Reuses the existing interactive login and discovers hooks, skills, plugins, MCP servers, auto memory, and `CLAUDE.md` from `--cwd` and `~/.claude`. Never add `--bare` or set `ANTHROPIC_API_KEY` / `apiKeyHelper` to make a run work; that skips OAuth and switches billing.
- `--lean` suppresses MCP servers (`--strict-mcp-config`), slash commands/skills (`--disable-slash-commands`), and automatic skill-root `--add-dir` grants.
- Piped stdin is capped at 10 MB; pass large inputs as file paths.

## Permissions & bounds

- `read-only` limits tools to file reads, skills/subagents (omitted under `--lean`), and web when enabled; it enables `--strict-mcp-config` to block mutating MCP tools and restricts `--allow` to read-only rules.
- `edit` uses `--permission-mode dontAsk` with `--setting-sources ""` and `Edit`/`Write`/`NotebookEdit` rules scoped to `--cwd` (and `--scratch-dir`), plus read-only path rules for `--read-dir` and skill roots, so inherited `permissions.allow` and `permissions.additionalDirectories` cannot widen writes; add shell grants with `--allow` and keep a space before `*` in shell prefix rules (`Bash(git diff *)`, not `Bash(git diff*)`).
- `full` uses native `auto` policy without `--tools` restriction; `bypass` uses `bypassPermissions`.
- Claude can skip an unapproved tool call and still exit 0; `run.py` blocks on `permission_denials` and surfaces stderr notices.
- Supports `--max-turns`, `--max-budget-usd` (API-billed runs), `--prompt-cache-ttl` (`5m` or `1h`; `FORCE_PROMPT_CACHING_5M` overrides `1h` with a warning), and `--append-system-prompt`.

## Authentication & install

- `Not logged in`: have the user run `claude auth login`.
- Install: <https://code.claude.com/docs/en/setup>.

## Gotchas

- Resume from the same `--cwd`: session lookup is scoped to the project directory and its git worktrees.
- Do not use `claude mcp serve` to run a subtask; it exposes tools to an MCP client.
- For tool-approval hooks or native message objects, point the user at the Claude Agent SDK.
- Docs: <https://code.claude.com/docs/en/headless> and <https://code.claude.com/docs/en/cli-reference>.
