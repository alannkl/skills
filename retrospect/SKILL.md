---
name: retrospect
description: Find repeated corrections and friction in recent agent sessions across projects and harnesses, and turn the lessons and memory entries the user picks into durable fixes where each belongs.
disable-model-invocation: true
argument-hint: "[project <path>] [since <date>] [focus <topic>]"
---

# Retrospect

Run bundled scripts by absolute path, using `<skill-dir>` for this skill's installed directory.

## Workflow

1. Index the window. Scope is every project unless the user names one. A `focus <topic>` keeps only findings and memory entries whose signal or proposed fix bears on the topic; every collector work order names it. Pass it as `--focus <slug>`: the slug of an existing `~/.agents/retrospect-last-run-<slug>` naming the same topic, asking when unsure, else a new kebab-case slug of the topic.
   - Run `python3 <skill-dir>/scripts/collect-messages.py`. `--project <path>` keeps that directory and its subdirectories; `--since <ISO date or time>` overrides the window, which otherwise starts at the later of 14 days ago, the time in `~/.agents/retrospect-last-run` and, with `--focus`, the time in `~/.agents/retrospect-last-run-<slug>`; `--slices <n>` sets the slice count (default 3); `--out <dir>` replaces the default `~/.tmp/retrospect/<UTC time>/`.
   - It reads Claude Code, Codex, Cursor CLI and Antigravity CLI logs read-only, drops injected, subagent and headless prompts and every session that invokes retrospect (this one included) with its subagents, and writes `slice-<n>.json` files, each holding its messages and the sessions active in its time range.
   - Each message carries `provenance`: `typed`, or `uncertain` when the log cannot show that a person typed it. Messages from an app that embeds Claude Code or Codex also carry `app`, and sessions list theirs in `apps`. `~/.agents/retrospect-apps` holds the user's answer per app, one `<app> typed` or `<app> not-typed` line each, with the name exactly as `apps` gives it, spaces included: `typed` makes its messages typed, `not-typed` drops them, and no line leaves them uncertain.
   - Stdout is a JSON summary: `window` (`since`, `until`, `source`), per-harness `status` (`read`, `absent`, `unrecognized`) with session, headless, subagent, unrecognized-file, message and `uncertain_messages` counts, known `limits` and any `gap`, `apps` (each embedding app's `status`, sessions and messages), `app_answer_problems` when the answers file has unusable lines, `excluded_sessions`, message counts per project, and the slice files. Exit 2 means an unusable `--since` or `--focus`.
   - When a slice holds more than about 300 messages, rerun with more slices.
   - Never open the slice files or transcripts yourself; collectors read them.
   - Read the running harness's memory for every project in scope, such as `~/.claude/projects/<slug>/memory/` for Claude Code; the window does not apply to it.

2. Report coverage: the window and its source, each harness read or skipped with the reason, unrecognized files, limits, gaps, uncertain messages, each embedding app with its status, answer problems, and the memory entries read, or that the harness has none. An unrecognized harness is a coverage gap; never read its files by hand or guess their format. With no messages, skip step 3; with no memory entries either, report and go to step 8.

3. Mine. Load `delegate` and dispatch one collector per slice. Each work order names the slice file and `<skill-dir>/references/harness-logs.md`, and asks for these signals:
   - **Correction:** a message in the slice that redirects, rejects, or repeats an instruction the agent should already have followed.
   - **Friction**, needing no correction, from any transcript the slice lists, subagent and headless ones included: a long search for a file or fact; a mistake a lint, type check or test could have caught; expensive tool calls that could be streamlined; crucial information the agent could not reach, such as logs or read-only services.
   - **Workflow:** the user typing the same multi-step instructions or prompt in several sessions, in any wording or split across messages.
   - Collectors search for signals before reading and return per finding: harness, project, session, transcript path, time, the message's `provenance` and `app`, signal kind, a one-line paraphrase without quoted chat text, and the candidate lesson; never raw transcript text.

4. Qualify lessons. Cluster findings across slices. A lesson qualifies as a standing rule when its pattern appears in two or more distinct sessions or tasks, counting retries within one task once, or when the user stated it as one in a `typed` message, such as with "always", "by default" or "from now on"; an `uncertain` message never qualifies a lesson by that statement. Propose any other lesson as a single case, with its paraphrase and location, and let the user say how far it holds. A memory entry is the agent's own note, never confirmed by the user: qualify its lessons the same way, and mark each as the user's quoted correction or the agent's own inference. Merge matching findings into a memory entry's lesson.
   - Keep from each lesson only what guides future work: rules, checks, mechanisms and standing facts. Drop records of past work: task status (progress, plans, open threads), incident dates and windows, worked examples, sample counts, errata about past commits, and rules that restate a decision the code already carries. Carry the open items of dropped status to the report, saved nowhere, and propose deleting a memory entry that held nothing else.
   - Check each lesson against what is already persisted: the global and project instruction files (`AGENTS.md`, `CLAUDE.md`), the project's READMEs and docs, and the text of the skills involved. A persisted lesson goes to the "already captured" list with where it is saved, and its memory entry is proposed for deletion; if the window shows it still being violated, the lesson becomes why the saved rule did not hold.
   - For a repeated workflow, check the installed skills (`~/.agents/skills/`, `~/.claude/skills/`, the project's `.agents/skills/` and `.claude/skills/`) and both lock files first. A covering skill that did not trigger makes the lesson about its description or invocation, not a new skill.

5. Interview. Ask one short structured round, with the ask-question tool when available, to catch intent the logs missed: which lessons matter, misread evidence, and context behind a correction.
   - Ask also, for each app whose `status` is `uncertain`, whether the user types the prompts it sends. Only an explicit answer about that app, never acceptance of a lesson, sets its line in `~/.agents/retrospect-apps`, replacing any earlier line for it; then requalify this run's findings from that app.

6. Propose, then stop for the user's pick; change nothing before it except the app answers of step 5. For each lesson give the statement, evidence locations (harness, project, session, time), destination per Destinations, and the proposed fix. Order by severity: wrong or destructive results first, then repeated user corrections and rework, then wasted agent effort.
   - A mechanical violation (a fixed syntactic pattern, banned API, import shape, or file-location rule) gets a deterministic check such as a lint rule, hook or CI job; prose rules are for judgment calls only.
   - Before proposing a check, inspect the target's existing check commands and CI. An existing check that is unwired or silently broken is the finding, and a repo with no guardrail at all (no pre-commit hook and no CI running its checks) is a finding in itself.
   - Give a memory entry's file as its evidence location. Add the entries proposed for deletion, already captured or holding only records of past work, to the same pick.
   - An empty proposal list is a complete result.

7. Apply only the picked lessons; unpicked ones are not recorded and come back if they keep repeating, and unpicked memory entries stay. Load `write-agent-instructions` to edit or create a skill or an instruction file. Make no commits, sends or other external actions.
   - Apply directly only when the session runs inside the destination repo or project; otherwise write a hand-off brief: destination repo and file, the lesson, the fix, how to check it, and for a skill or instruction file, that the edit goes through `write-agent-instructions`.
   - Anything written outside the project a lesson came from (skill source, the constitution, briefs for other repos) states the lesson generically: no project names, code or quoted chat text. Session locations appear only in the proposal list.
   - Once every lesson in a picked memory entry is in a file, written this run or already there, re-read the entry to confirm, then delete it and its index line, such as in `MEMORY.md`. Keep an entry routed to a brief until a later run finds it captured.

8. Report: coverage; lessons applied, with paths; memory entries deleted; briefs, ready to paste; lessons not picked; open items from dropped task status; and the "already captured" list with where each is saved, which needs no pick.
   - After an all-projects run reaches this report, picked lessons or not, run `mkdir -p ~/.agents && printf '%s\n' <window.until> > ~/.agents/retrospect-last-run`, writing `~/.agents/retrospect-last-run-<slug>` instead for a focus run. Skip it for runs narrowed by `--project`, runs whose `--since` started later than the default window, and aborted runs.

## Destinations

- **Universal collaboration rule:** the `constitution` skill's source file, by in-place compression, never by splitting or pruning.
- **Lesson about a skill:** the skill's source repo, never an installed copy under `~/.agents/skills/` or `~/.claude/skills/`. A skill listed in a lock file (`~/.agents/.skill-lock.json` globally, `<project>/skills-lock.json` per project, each entry under `skills.<name>` with `source`, `sourceUrl` and `skillPath`) is an installed copy: route to its source, naming `source` and `skillPath` in the brief. The session is inside the source repo when its git remote matches `sourceUrl`. A project skill not listed in a lock file is project source.
- **Project-specific lesson:** the project's environment. A check for a mechanical violation; its `AGENTS.md` only for what every session in the project needs; domain rules and reference facts in the README or docs of the code they govern; a project skill under `.agents/skills/` or `.claude/skills/` for a workflow only some tasks need.
- **New skill:** a workflow repeated in two or more distinct sessions or tasks, counting retries within one task once, that no existing skill covers. A skill useful across projects goes to the user's skills source repo, one useful in a single project becomes a project skill. Name the skill, its job, and whether it should be user-invoked.
- **Personal preference:** the running harness's global instruction file, such as `~/.claude/CLAUDE.md` for Claude Code, applied directly from any session and flagged as visible to that harness only. If the harness has none, say so and ask for the destination.
