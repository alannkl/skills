# Google Antigravity CLI (`agy`)

## Model selection & routing

- Discover available model IDs and supported `--effort` levels (`low|medium|high|xhigh|max`) with `agy models`; never copy an ID from an example.
- For any Claude model Antigravity supports (such as Opus or Sonnet), prefer `antigravity` first; fall back to `claude` if `agy` is unavailable, out of usage, or incompatible with the run's settings (such as `--no-web`). Run other Claude models on `claude`.

## Environment & lean mode

- Cached auth and settings come from `~/.gemini/antigravity-cli/settings.json`; `--cwd` is the workspace.
- `--lean` disables slash-command expansion (`--disable-slash-commands`) and skips automatic skill-root grants; no per-run flag skips MCP servers, plugins, or tool definitions.

## Permissions & bounds

- Headless runs cannot prompt: an operation left at `ask` is soft-denied and can exit 0 with only a stderr notice. `run.py` blocks on denied tool steps and surfaces stderr notices.
- `read-only` allows declared `--read-dir` paths and `read_url(*)` while denying `write_file(*)`, `command(*)`, `execute_url(*)`, `download_url(*)`, and `mcp(*)`, and restricts `--allow` to `read_file(...)` and `read_url(...)`.
- `read-only` can only read files by path and use the web: no shell, file search, or directory listing. Give it the paths or a file list; `run.py` adds a notice of these limits to the prompt.
- `edit` uses `--mode accept-edits` with writes scoped to `--cwd` and `--scratch-dir` plus caller `--allow` rules (`action(target)` syntax such as `command(pytest *)`); `full` also allows `command(*)`; `bypass` uses `--dangerously-skip-permissions`.
- Rejects `--no-web`: Antigravity has no per-run switch that disables web search.

## Authentication & install

- `authentication required`: have the user launch `agy` interactively and complete browser or SSH login.
- Install: <https://antigravity.google/docs/cli/install> (remote installer; leave running it to the user).

## Gotchas

- `--mode` is not a complete permission policy; fine-grained `--settings` rules govern tool access, and `run.py` passes them per run without rewriting the user's persistent settings.
- Docs: <https://antigravity.google/docs/cli/headless> and <https://antigravity.google/docs/cli/permissions>.
