---
name: spawn-agent
description: "Runs a headless coding-agent CLI (`agy`, `claude`, `agent`, or `codex`) for one scoped subtask through a unified runner that handles flags, permissions, timeouts, and output verification. Use when the user asks to delegate work to another agent instance, run an agent CLI non-interactively, automate a headless agent in a script or CI step, or fan work out across isolated sessions. Do not use for interactive sessions or when the host's built-in subagent tool already fits."
---

# Spawn agent

## Supported harnesses

| Harness                | CLI      | Reference                   |
| ---------------------- | -------- | --------------------------- |
| Google Antigravity CLI | `agy`    | `references/antigravity.md` |
| Claude Code            | `claude` | `references/claude.md`      |
| Cursor Agent           | `agent`  | `references/cursor.md`      |
| Codex CLI              | `codex`  | `references/codex.md`       |

If the user names an unsupported harness, say so and offer a supported one.

## Workflow

1. **Decide whether to spawn.**
   - Spawn when the subtask needs another harness, an isolated context or worktree, a scriptable CI/build step, or settings the host's built-in subagent tool does not support.
   - Prefer the host's built-in subagent tool when it fits; keep interactive or TUI work in the host.

2. **Select harness, model and effort.**
   - Honor an explicitly requested harness, except never run GPT or Claude models on `cursor`.
   - Run Claude models on `claude`; `antigravity` runs one only when the user asks.
   - Otherwise use the host's own CLI if supported, then another installed supported CLI. Confirm availability with `command -v <cli>`; if missing, stop with the reference's install link rather than installing unprompted or substituting silently.
   - Load `references/<harness>.md` for model listing, authentication, permission caveats, and harness gotchas.
   - Resolve the model by the **family rule**. A family is a model line named without a version, such as `opus`, `astra`, `neon` or `grok`; it means the line's newest version. An explicit user pin wins. Resolve once, when a session opens:
     1. On Claude Code, pass the family as the alias.
     2. Elsewhere, read the CLI's listing once per run. Keep the family's IDs; drop sibling lines and special variants (mini, fast, lite, flash) nobody named.
     3. Among IDs without a preview, date or extended-context tag, take the highest version, comparing each number as an integer (6.10 beats 6.9). Only when none exists, take the newest tagged ID and say so.
     4. Apply the effort by flag or ID suffix, never both. Never change an effort the user set: report it unavailable. Move a default to the nearest listed level, lower first, and say so.
     5. On no match or a tie, report it and follow the calling skill's fallback; never invent an ID.
     6. Report the family and exact ID. Resume with that ID, or for an alias, the exact ID its first turn confirmed.

3. **Write a self-contained prompt.**
   - Include the goal, relevant paths, constraints, and exact expected output; pass large inputs as file paths, not inline text.
   - Instruct the spawned run to do the work itself without launching further agents unless nested delegation was requested.

4. **Run the bundled launcher** (Python 3.10+, no packages), by absolute path with `<skill-dir>` for this skill's installed directory:
   ```bash
   python3 <skill-dir>/scripts/run.py --harness <antigravity|claude|codex|cursor> --model <model-id> \
     [--effort <level>] [--mode <read-only|edit|full|bypass>] [--cwd <dir>] \
     [--read-dir <dir>]... [--scratch-dir <dir>] [--allow <rule>]... \
     [--web | --no-web] [--lean] [--resume <session-id>] [--schema <json-or-file>] \
     [--append-system-prompt <text-or-file>] [--timeout <seconds>] \
     [--max-turns <n>] [--max-budget-usd <usd>] [--prompt-cache-ttl <5m|1h>] \
     [--attempt-dir <dir>] [--result <file>] [--prompt <text> | --prompt-file <file>]
   ```
   - **Defaults:** `--mode read-only`, `--web`, `--cwd` current directory, prompt read from stdin when neither `--prompt` nor `--prompt-file` is passed, no runner timeout unless `--timeout` is set.
   - **Modes:** `read-only` (reads and web only; blocks mutating MCP access and rejects non-read `--allow` rules), `edit` (workspace writes scoped to `--cwd` and `--scratch-dir`, plus caller `--allow` rules where supported; rejected on `cursor`), `full` (full native toolset without unrestricted bypass), `bypass` (unattended bypass — use only in a sandbox, container, or disposable worktree, and say so).
   - **Options:** `--lean` enables lean-start flags and skips automatic skill-root read grants; `--schema` takes a JSON Schema object, validates standard constraints (`type`, `enum`, `const`, `required`, `properties`, `additionalProperties`, `items`, bounds, and boolean subschemas) into `structured_output`, and persists `schema.json` for offline `--parse-attempt`; `--check` validates flags and capabilities without launching; `--parse-attempt <dir>` re-parses persisted `stdout`/`stderr`/`exit.json` offline. Use a fresh `--attempt-dir` per invocation.
   - **Output & exit codes:** prints one JSON object (`protocol_version`, `outcome`, `harness`, `model` (the exact ID the harness confirmed, else null), `session_id`, `exit_status`, `text`, `structured_output`, `result_file`, `permission_notices`, `stderr_tail`, `usage`, `error`, `error_kind`, `confirmed_inactive`, `had_activity`, `replied` (false only when the captured output shows the model said nothing)). A blocked reply that breaks the schema stays in `text`, with `structured_output` null. Exit `0` means `outcome == "completed"`; exit `1` means `failed`, `blocked`, `session_unavailable`, `timed_out`, or `indeterminate` (including `result_write_failed`, which preserves `session_id` and `exit_status`); exit `2` means invalid arguments or an unsupported capability before launch.

5. **Handle failures by `outcome` and `error_kind`.**
   - `authentication`: stop and give the reference's login command; never authenticate on the user's behalf or inline credentials.
   - `blocked` (`permission_denied`): in `read-only`, which accepts only read grants, supply the missing evidence or fix the prompt, then rerun. In other modes, add the missing grant and rerun instead of switching to `bypass`. Inspect `permission_notices` even on exit `0`.
   - Never retry `authentication`, `permission_denied`, `quota_exhausted` or `unsupported_capability` unchanged.
   - Switch harness only within the user's authorization, in a fresh session, and report it; a session ID never moves between harnesses.
   - `had_activity: true`, `indeterminate` or `confirmed_inactive: false`: inspect process and workspace state before replaying.

6. **Verify the task and resume cleanly.**
   - Protocol completion proves only output validity, not task completion: verify artifacts with `git status`, `git diff`, tests, or direct file inspection.
   - Continue a session with `--resume <session_id>`, keeping the same harness, `--cwd`, exact model ID, and capability flags.

## Gotchas

- Start long-lived servers from the host; background processes started by a spawned run are torn down when it ends.
