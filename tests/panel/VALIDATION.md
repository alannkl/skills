# Implementation and validation record

Current interface: the brief defines the work and result; `execution` defines access and checks. Runtime task profiles have been removed. Earlier entries below record the implementation history, not current configuration.

Target: design v5, SHA-256 `437778778421b895f4fcfe334114c71b1e17fb3826362d2b448806e764fb92a7`.

## Plan and evidence

- Use Python 3.10+ and its standard library. Keep the scheduler independent of adapters; use asyncio tasks as completion handles and process groups for cancellation.
- Implement independent + discussion first, then leader + members and flat peers as data presets. Use three simulated participants, including shared adapters, before live runs.
- Pin behavior scenarios in `tests/test_panel.py` before executable bodies. Exercise durable delivery, revision approval, deadlines and cancellation through public runner/adapter seams with failure injection. The new API has no pre-change implementation to run against; use persistence assertions and real subprocess checks for the consequential cases.
- Preserve design documents. Store runtime artifacts outside the package. Independence is procedural; filesystem isolation and a comparative quality experiment are not claimed.

## Progress

- Read handoff, design v5, review status, repository instructions and harness references. Verified design hash. Created `feat/agent-panel`. The handoff's editor swap file was absent at initial inspection.
- Recorded 19 behavior scenarios before implementation.
- Independent + discussion passed its three-participant session, visibility, cutoff and exact-approval check before the other preset files were added.
- All 27 tests passed, with no skips, including all three presets through the actual CLI and executable harness fixtures. Real subprocess cancellation confirmed both parent and child exit. Command: `python3 -m unittest discover -s agent-panel/tests -v`.
- Sandbox limitation reproduced independently: Python asyncio's wake-up socket receives `PermissionError: [Errno 1] Operation not permitted`, delaying child-exit delivery. The subprocess suite passed outside that sandbox in 12.2 seconds. No product polling workaround was added.
- Installed Claude CLI help lists `dontAsk`; the initial design run selected that explicit mode. The `default` alias was not exercised. The initial design adapter used `dontAsk` with Read/Grep/Glob only. Existing spawn-agent files remained untouched; the final permission policy is recorded below.
- Final offline suite: 36 tests passed with no skips in 17.8 seconds. This includes bounded cancellation when an adapter stalls, corrupt recovery output, native permission denials, candidate tampering, and stopping while the host channel is paused. Python compilation and CLI help checks passed.
- Approval sensitivity check: a disposable copy changed the final gate to accept only the first two reviewers. `test_revision_invalidates_approval` failed as expected. The working implementation retained the full required-approver gate. Evidence: `/tmp/agent-panel-mutation-1ppzt1x1/result.txt`.

## Bounded live evidence

Run directory: `/tmp/agent-panel-live-kbq_s9vb/run`.

The exercise designed a short operator workflow from the v5 source document. It did not revise v5 or repeat its approval process. The configured models were Claude `fable` and Codex `gpt-6-astra`, both at high effort, using existing authentication. Limits were two draft/review cycles, 180 seconds per turn and 900 seconds for the run. No credentials or account settings were changed.

- Twelve native dispatches completed across separate persistent sessions, with independent designs, reciprocal critique, a first draft/review, clarification, and a second draft/review.
- Claude session: `f4d77646-e445-4779-89d4-68fda7aca397`.
- Codex session: `01a086db-68bc-7dd2-85a2-9171a5ea01b3`.
- Codex objected to the first candidate's word count and recovery wording. The runner withheld agreement, retained the objection, and collected fresh reviews after revision.
- Both participants approved `b1-r2`, SHA-256 `6ae7e6f7c83c413a79a93841aa56826814fe53814c0a5099301d6048391840e9`. The final candidate contains 435 whitespace-delimited words. Persisted session IDs, dispatch count, both review cycles, and candidate bytes were checked directly.
- Final live report: `/tmp/agent-panel-live-kbq_s9vb/run/report.json`.
- Both sessions were then resumed for a disposable cancellation check. Each native process was active before cancellation; both completion handles resolved and process exit was confirmed. Claude returned 143; Codex returned 0 after cancellation. The exit-zero result was not treated as a valid design contribution.
- Cancellation evidence: `/tmp/agent-panel-live-kbq_s9vb/cancellation/report.json`.

The live exercise covered independent + discussion with two agents. Leader + members and flat peers were exercised with three offline participants through both the adapter contract and executable CLI fixtures. No comparative quality experiment or enforced filesystem-isolation claim is made.

## Packaging checks and limits

- The bundled system `quick_validate.py` rejects `compatibility` and `disable-model-invocation`; it does not recognize those authoring-guide fields. Validation passed for the core frontmatter in a disposable copy, and the two fields were separately checked for their expected types and values. Local documentation links and preset JSON also passed.
- Run state stays outside the skill. Recovery reconciles an unfinished run and returns incomplete without automatic redispatch. Native usage is recorded when available; hard whole-run token or dollar ceilings are not claimed.
- The design v5 hash remains unchanged. Scope is the new `agent-panel/` package and the README inventory entry. No staging, commit, push, or installed-skill update was performed. The handoff's swap file was absent at both initial and final inspection.

## User-directed extension after design v5

The user clarified that agent-panel must coordinate research, reviews, implementation, debugging, writing and other tasks. Design discussion is the first test case, not the product boundary. Preserve the hashed v5 document; this instruction supersedes its design-only execution scope.

The extension keeps the N-participant scheduler, presets, delivery records and exact-approval gate. Task profiles determine phase instructions, capabilities, output fields and completion checks. Writable tasks use isolated worktrees at an explicit Git revision; the designated integrator assembles the result, the runner checks the assembled changes, and a non-integrating participant must approve them. The caller's checkout is not an integration target. Ten general-task behavior scenarios were pinned in `tests/test_tasks.py` before implementation.

- General-task checks passed for all three presets with three simulated participants, including shared adapters, real private Git clones/worktrees, integrated patches and executable checks. Read-only task checks covered research, reviews, writing and general deliverables. Debugging covered diagnosis with an expected failing reproduction and a corrected implementation in fix mode.
- The first two live implementation attempts stopped with native Claude permission denials during source inspection. Adding shell read grants alone did not resolve the second denial. A focused probe of the identical command succeeded with the same `dontAsk` mode and explicit `--add-dir` for source evidence. The adapter now declares source/check directories and grants peer snapshot access after reveal. No bypass or user permission-setting change was used.
- A general-task correction also freezes each file contribution before reveal; later working-copy edits cannot change another participant's fixed-round evidence. Diagnose mode checks source immutability after every participant round, including review.
- The user asked about ACP, then explicitly chose to finish the current implementation before deciding on a transport change. ACP remains deferred; this branch uses the two CLI adapters.


## Final verification

- Final offline suite: **50 tests passed, no skips**, in 31.0 seconds. Command: `python3 -m unittest discover -s agent-panel/tests -v`. The suite includes all seven task kinds, all three presets, repeated adapters, isolated worktrees, frozen contribution files, exact result hashes, executable checks, source preservation, recovery and cancellation.
- Successful live implementation run: `/tmp/agent-panel-implementation-live-i2t7znfc/run6/report.json`. Claude `fable` and Codex `gpt-6-astra` completed six native dispatches under `leader-members`, integrated `slug.py`, passed the five immutable acceptance tests, and both approved `b1-r1` at hash `e0f3aa045e79dba8ebc4f17cea3d0406ed8ce698b61aed4bfb0baeb6832b5852`.
- Persisted checks confirmed that only `slug.py` changed, the acceptance script and `.gitignore` matched the source snapshot, the caller's checkout stayed clean, both sessions stayed separate across resume, and the frozen result hash matched both approvals.
- Intermediate live attempts returned incomplete on native permission denials for source-directory access, complex shell programs, or directory-qualified Git commands. An ad-hoc permission probe also reported a Unicode assertion failure; it was not counted as a successful task check. These records remain in the same temporary validation directory.
- The user subsequently chose automatic tool permissions for all agents. The final Claude adapter uses native `auto` with prompts disabled and no Bash command allowlist. Codex retains `approval_policy="never"` and the task's sandbox. Task tool availability, source-edit restrictions and final reviewer approval remain separate from automatic tool permission decisions.
- Live verification of the final permission policy resumed both successful implementation sessions. Both executed the smoke check, returned the expected JSON result and retained their session IDs. Evidence: `/tmp/agent-panel-implementation-live-i2t7znfc/auto-permission-check/report.json`.
- Design discussion and leader/member implementation have live acceptance evidence. Research, review, writing and general tasks have offline checks across all presets; debugging covers diagnose/fix through independent discussion. No broader task-quality comparison or enforced filesystem-isolation claim is made.
- Source compilation, CLI help, frontmatter checks, JSON data checks, documentation links and whitespace checks passed. The bundled validator's two-field limitation remains documented above.
- Changes remain uncommitted on `feat/agent-panel`. The design v5 hash is unchanged. No push or installed-skill update was performed. ACP remains deferred by the user's direction.


## Task-independent runner

- Removed the runtime category registry, profile JSON files and category-specific prompt/result handling. Optional examples now live in `references/brief-examples.md` and are never loaded by the runner.
- Replaced `task` configuration with explicit `execution` settings. These describe workspace access, web access and checks without inferring them from the brief's subject. The result envelope accepts arbitrary structured `data`; text, data and file changes remain bound to exact-revision approval.
- The manifest format is version 3. Completed older reports remain readable; an unfinished earlier-format run requires a new run. Old `task` configuration fails with a migration message instead of silently changing permissions.
- All **53 tests passed with no skips** in 31.5 seconds. They retain the existing scheduling, permission, worktree, verification, recovery and cancellation coverage and add unfamiliar briefs, arbitrary result data and fresh approval after data changes.
- A bounded live flat-peer run used Claude `fable` and Codex `gpt-6-astra` with automatic tool permissions. With no task category or profile supplied, they completed the observation-allocation brief and approved identical structured output. Evidence: `/tmp/agent-panel-brief-live-obub3q7y/run/report.json`.
- The live result's data, both approvals and content hash were verified directly. Compilation, documentation links and whitespace checks passed. Design v5 remains unchanged as a historical reference; ACP remains deferred.

## Adapter registration and repository-only tests

- The CLI now accepts repeated `--adapter NAME=FILE` registrations for trusted modules exporting `create_adapter()`. Another harness can use the existing adapter contract without editing the scheduler. Claude and Codex remain the two bundled production integrations.
- An external subprocess adapter passed all three presets through the CLI with three participants and distinct resumed sessions. Invalid module paths, duplicate names and invalid contracts fail before dispatch.
- Tests, fixtures and this validation record moved to `tests/agent-panel/`. The installable skill contains runtime files and references only.
- All **55 tests passed with no skips** after relocation. Run `python3 -m unittest discover -s tests/agent-panel -v` from the repository root.

## Read-only evidence and roster fixes

- The ACP discussion exposed a capability mismatch: the shared prompt declared `shell: false`, so Codex declined to use its sandboxed shell to read evidence. Removed that tool-availability claim, declared `file_reads: true`, and explicitly permitted read-only inspection through the harness's file-reading mechanism. Native read-only sandbox/tool settings remain unchanged.
- The regression failed before the fix. Both new tests now pass across all presets, including checks that Codex starts/resumes read-only and Claude retains its read tools. The full suite passed **57 tests with no skips**.
- Live evidence: `/tmp/agent-panel-readonly-regression-uqfjrdv7/run/report.json`. Both participants returned the generated initial marker and the separate review-stage marker, neither of which appeared in the brief. Codex's captured native command events show successful reads of both files. The source hash stayed unchanged and both reviewers approved the same candidate.
- The live run skipped one timed-out Codex critique after confirmed process exit, then resumed that participant for successful final review. This was an agreed result with the skipped contribution recorded, not a failure-free run.
- Added an explicit roster-confirmation step that includes models and reasoning effort. Reuse an already-provided or approved roster/effort default; reconfirm material roster or effort changes.
- The user subsequently restricted live testing to Claude Sonnet and GPT Luna. The earlier run was already complete when checked; no additional Fable/Astra test invocation was launched. Future live testing follows the model restriction in this directory's README.

## Persistent chat continuation, 2026-09-10

- Invocation now keeps the panel active for the current chat. Follow-ups use `--continue RUN_DIR --follow-up FILE`, retaining participant sessions, shared discussion, decisions and working directories. The host records the active panel across turns and compaction. Stop/solo closes routing; reset starts fresh participants in a new directory.
- Each discussion renews the saved limits and requires fresh exact-revision approval. Version-4 manifests separate conversation state from answer outcome. Per-discussion reports preserve earlier answers; completed version-3 panels can be explicitly continued without replacing their sessions.
- Ten behavior scenarios were declared before their executable bodies. The suite exercises three participants and repeated follow-ups under every preset, CLI continuation in separate processes, persisted edits, stale approvals, failed resumes, stop/reset, uncertain delivery, crash recovery and report-publication failures.
- The report-publication regression failed for both crash points before the final guard: continuation accepted a stale latest report. It now requires recovery before advancing. A failed resume returning a different session ID also leaves the saved participant identity unchanged.
- Final command: `python3 -m unittest discover -s tests/agent-panel -v`. Result: **67 tests passed, no skips**, in 45.618 seconds. `panel.py --help`, metadata checks, 11 local documentation links and `git diff --check` passed.
- The stock skill validator rejects the existing `disable-model-invocation` field. Its supported-field checks passed against a disposable copy omitting only that field; the real file retains it and its boolean value was checked separately.
- These are offline checks with deterministic adapters, subprocess fixtures and disposable repositories. Live model continuation and the host's automatic routing of natural-language follow-ups were not exercised. No installed-skill update, commit or push was performed.

## Live progress inside a turn, 2026-09-11

- The Claude adapter now launches with `--output-format stream-json --verbose`, so native events land in the attempt's `stdout` as the turn runs; the parser accepts exactly one `result` event and still reads old single-object captures. Codex already streamed under `--json`.
- New `scripts/progress.py RUN_DIR [--follow]` prints each participant's reasoning and messages in turn order from those captures, unwrapping protocol envelopes to their text or review decision and skipping tool activity. `--follow` exits when the runner writes `report.json`.
- Two behavior scenarios were declared before their bodies: a completed two-harness run printing both participants' reasoning and unwrapped messages without tool events, and a live follow that prints complete lines as they land, holds a torn line, and exits on the report. The parser test gained streamed, duplicate-result and missing-result cases. Fixtures emit reasoning and tool events in both dialects.
- Final command: `python3 -m unittest discover -s tests/agent-panel`. Result: **69 tests passed, no skips**, in 47.6 seconds. `git diff --check` passed.
- Live evidence: one Sonnet turn through the real adapter with the full flag set returned `completed` with a matching session ID while `progress.py --follow` printed the unwrapped message before the process exited. Sonnet's thinking block arrived empty, so no reasoning line printed; the usage note records this. No full live panel was run.

## Turn recovery, limits on continue and longer defaults, 2026-09-11

- Evidence from live runs under `~/.agent-panel-runs`: Fable 5.1 research turns at high effort with web access completed in 163 to 463 seconds under a 600-second cap, and two runs under 180 or 240 seconds ended `incomplete` when one opening turn was killed. One further failure was a syntactically invalid envelope from a clean exit, not a timeout.
- A turn killed at its deadline, or exiting without a valid envelope, is now resumed once in the same session with a `RUNNER NOTICE` naming the reason; the retry shares the turn ID, and its dispatch event carries `retry_reason`. Blocked and indeterminate results are not retried. Defaults rose to 600 seconds per turn and 3,600 per discussion.
- `--continue` accepts `--turn-seconds`, `--run-seconds`, `--max-cycles` and `--report-seconds`; the revised limits are validated, saved to the manifest with a recomputed round cap, and recorded on the `discussion_start` event. `--recover` and `--stop` still reject limits.
- Four behavior scenarios were declared before their bodies: a deadline kill resumed once under the same turn ID, an invalid envelope resumed once, a blocked turn not retried, and a follow-up changing limits with invalid values rejected. Three existing expectations changed because a failed turn now records two attempts, and the CLI continuation test now expects `--run-seconds` to be accepted. The fake adapter records its session at launch so recovery after a kill can name it.
- Final command: `python3 -m unittest discover -s tests/agent-panel`. Result: **73 tests passed, no skips**, in 57 seconds. `git diff --check` passed.
- Live evidence: a Sonnet turn was killed by the adapter after 16 seconds and its session resumed with the notice; the resume returned `{"text": "resumed"}` in the same session within 6 seconds. The resumed capture carried two `result` events, an empty one flushing a pending background-task notice and then the answer, so the parser now takes the last `result` event as terminal instead of requiring exactly one. The killed first attempt had already written a successful `result` before its process exited, because a background task kept the process alive; a kill after a complete result still counts as a failed attempt and relies on the retry. No full live panel was run.

## Discussion clock bounds unattended work only, 2026-09-11

- The discussion deadline now restarts on every host input: each `--continue` (already the case) and each decision at a `--pause-between-rounds` boundary. The wait for a host decision is no longer charged, so a discussion can never end `incomplete` while waiting for a person, and participants can run unattended for at most `--run-seconds` before the next human input.
- One behavior scenario was declared before its body: a host that takes longer than the discussion deadline to decide, after which the run still completes on a fresh clock. The fresh-limits continuation test now patches only the engine clock, where the deadline logic lives.
- Final command: `python3 -m unittest discover -s tests/agent-panel`. Result: **74 tests passed, no skips**, in 55 seconds. `git diff --check` passed. No live run was needed; the change is scheduling logic exercised by deterministic adapters.

## Idle bound replaces the per-turn cap; explicit unbounded mode, 2026-09-11

- `--idle-seconds` (default 300) replaces `--turn-seconds`. A turn is killed only after that long with nothing new written under its attempt directory, which both bundled harnesses stream to as they work; there is no cap on a turn's total time. Checks keep the same value as a plain wall-clock cap. Panels saved with `turn_seconds` adopt it as their idle window on continue.
- `--unbounded` is an explicit opt-in that removes the discussion deadline; the idle bound and round cap still apply, and it is saved like other limits so a later `--run-seconds` restores a ceiling. The default stays 3,600 seconds. The skill tells the host to use it only when the user asks by name.
- Three behavior scenarios were declared before their bodies: a turn that keeps writing past the idle window is never killed; a saved per-turn cap becomes the idle window; an unbounded discussion survives a clock jump while a stalled participant is still killed and invalid limits rejected. The CLI continuation test covers `--unbounded` on and off across follow-ups and its conflict with `--run-seconds`.
- Final command: `python3 -m unittest discover -s tests/agent-panel`. Result: **77 tests passed, no skips**, in 59 seconds. `git diff --check` and `panel.py --help` passed. Liveness on a real Claude turn rests on the earlier live check in this file, where the progress follower printed a message from the attempt's stdout before the process exited.

## Schema-enforced envelope and peer-nominated integrator, 2026-09-11

- Motivation from session `c1ac32da`: a 14 KB draft envelope from Fable had a JSON syntax error at character 12,264, the draft phase is required, so the discussion ended `incomplete` and the host hand-wrote a follow-up to re-emit it.
- The engine now builds a JSON schema per dispatch: identity and kind pinned by enum, closed objects, every property required, the review schema pinning the exact revision and content hash, the assign schema requiring every roster ID. Claude receives it through `--json-schema` and returns `structured_output`; Codex receives a strict copy through `--output-schema` in which `data` is a JSON-encoded string, decoded by the adapter. Live probes showed Codex rejects an open `data` object (`invalid_json_schema`) and accepts the string form.
- `flat-peers` responsibilities contributions carry an `integrator` nomination. A unanimous nomination by the required peers makes that peer the drafter for the discussion and the runner announces it as a message every peer sees before contributing; split or missing nominations, or a working-copy run that would leave no other approver, fall back to the roster's declared drafter, which stays the saved fallback across follow-ups.
- Three behavior scenarios were declared before their bodies: unanimous, split and absent nominations; per-phase schema contents; adapter flag handling and Codex `data` decoding. The existing flat-peers test now expects the runner's integrator announcement among contribute inputs.
- Final command: `python3 -m unittest discover -s tests/agent-panel`. Result: **80 tests passed, no skips**, in 68 seconds. `git diff --check` passed.
- Live evidence: one Sonnet and one GPT Luna turn through the real adapters with a contribution schema both returned `completed` with valid envelopes, directed messages, `data` as an object and the nomination field set. No full live panel was run.

## Consultant for second opinions, 2026-09-11

- `scripts/consult.py` keeps one read-only participant outside any panel: `open` with a brief, `ask` with a question and optional attachments and readable directories, `close`. Replies are schema-enforced text; a turn that never returns is cancelled at `--timeout` and the session stays open. The host relays replies verbatim under a `Second opinion` heading and stays accountable.
- Two behavior scenarios were declared before their bodies: open, ask with an attachment and close on both bundled harnesses through the subprocess fixture, checking one session, granted read directories, schema flags and no edit tool; and a consultant that never answers, cancelled and reported without closing the consultation. The Codex adapter now rewrites `data` only when the schema has that field.
- Final command: `python3 -m unittest discover -s tests/agent-panel`. Result: **82 tests passed, no skips**. `git diff --check` passed.
- Live evidence: a two-turn GPT Luna consultation with read access to the runner's scripts directory answered the brief and a follow-up in one session. Its second opinion on the idle bound was substantive: file-activity is a noisy liveness signal, a runner-written heartbeat would be stronger, and it argued for a 600-second default over 300 because a false kill costs more than five minutes of waiting.

## Partial-message streaming for the idle bound, 2026-09-11

- The Claude adapter now passes `--include-partial-messages`, so reasoning and text deltas land in the capture as they are generated. A long thinking call no longer looks idle. The parser and the progress script ignore `stream_event` lines; the resume test pins the flag.
- Live evidence: a Haiku probe with the flag emitted `thinking_delta` and `text_delta` events alongside the full `assistant` messages and a single `result`; the adapter parsed the capture as `completed`. An earlier probe under a one-turn cap ended `error_max_turns` because the model needed a second turn for structured output, unrelated to the flag.

## Feature review fixes: paused allowance, adapter idle windows, relay, pair contract, nomination default, 2026-09-11

- Motivation: a pair-mode feature review of the five post-merge commits (GPT-6 Astra consulting) found that the discussion clock renewed on every host decision, including the host agent's own under `--pause-between-rounds`; that 300 seconds of silence is a weak liveness signal for Codex; that verbatim relay of every block, and of every consultant reply, spends the user's attention (measured over 42 captured live turns: reasoning redacted to at most 48 words, messages 400 to 1,755 words per turn); that pair mode closed its consultant at delivery against the chat-persistent contract; and that peer nomination fired blind before proposals were visible. The user decided: keep 3,600 seconds as a ceiling between human interventions, fix the idle bound, fix the relay and pair contracts, keep the declared drafter as the default with unanimous reassignment for a reason, and add plain-name modes with pair as the default mode.
- Clock: a boundary wait pauses the allowance and resumes the remainder; `continue` and `brief` never renew it; only `--continue` starts a fresh allowance. Idle: each bundled adapter declares `idle_seconds` (Claude 300, Codex 600, provisional), external adapters fall back to 300, `--idle-seconds` overrides all and is saved; a null saved limit means adapter windows. Progress: default to the current discussion, `--all` for every discussion, headers carry the attempt, reviews keep revision and hash, `--follow` exits on a finished manifest even when the run ended before it attached. Nomination: participants receive `declared_drafter`; a nomination needs `integrator_reason`; the announcement carries reasons. SKILL.md: pair is a mode with its own prepare and delivery, kept open across follow-ups, two required consultations plus a delivery ledger, conditional retry on failure, concise relay, background execution with notification; plain-name modes; pair by default unless a preset or a panel is requested.
- Seven behavior scenarios were declared before their bodies: paused allowance across `continue` and `brief`, exhaustion across boundaries, adapter idle window versus explicit limit, nomination reason and declared drafter, current-discussion progress with `--all`, follower exit on a finished run, adapter windows surviving follow-ups. The consultant's deliverable review then found that an invalid adapter window was rejected after launch and leaked the running handle; the window is now resolved before any launch, pinned by an eighth scenario. Its other findings were instruction conflicts, all corrected: the Run example no longer overrides adapter windows, reassignment needs every required peer in both documents, retry through `ask` is limited to a failed turn in an existing consultation, plain-name modes map explicitly, `close` is shown as stop or reset only, pair states its own preparation report, follow-up routing is mode-specific, the ledger covers the current task's turns, and general completion duties stay in force for pair. Existing expectations changed for the attempt in progress headers, the review render, nomination reasons, and the follow test's finish signal.
- Final command: `python3 -m unittest discover -s tests/agent-panel`. Result: **89 tests passed, no skips**, in 66 seconds. `git diff --check`, `panel.py --help`, `progress.py --help` and compilation passed. Sensitivity: six targeted mutants (renew at boundary, ignore adapter windows, accept a nomination without a reason, replay every discussion, never finish following, tolerate an invalid window) each made its scenario fail.
- Not exercised live: a full panel under adapter idle windows; the host-level behaviours in pair mode (concise relay, acting on the completion notification) are host instructions that runner tests cannot establish. This change set was itself produced in pair mode: the approach and deliverable checkpoints ran as background commands and the host acted on their completion notifications.

## Mode-specific instruction loading; pair mode renamed consult mode, 2026-10-23

- `SKILL.md` now holds only what both modes need: mode selection, routing and the working record, Default roster and shared delivery rules. Pair-mode instructions and the `consult.py` command reference moved to `references/consult-mode.md`; panel preset choice, preparation, running, host view, panel delivery and the runner reference moved to `references/panel-mode.md`, formerly `references/usage.md`. A run loads `SKILL.md` and its mode's file: about 2,500 words for consult mode and 5,300 for panel mode, down from 7,000 for either. Rules restated across files were merged; no rule was removed.
- Pointers in `references/brief-examples.md` and `references/skill-collaboration.md` follow the new files. After context compaction the host reloads the skill and the active mode's file, so the working record names the mode.
- Final command: `python3 -m unittest discover -s tests/panel`. Result: **111 tests passed, no skips**, in 95 seconds. No script reads the instruction files, so the change is prose-only; the consult and panel read paths were not exercised live.
- Pair mode is now consult mode, matching `consult.py` and its consultants now that it can run more than two agents; "pair" still selects it. Earlier entries keep the old name.

## Bundled Cursor adapter, 2026-11-26

- `adapters/cursor.py` runs `agent -p --output-format stream-json`: `--mode ask` for consultants, `--force` for participants, `--add-dir` for declared and scratch directories, `--resume` for follow-ups. The prompt and schema travel on stdin. Effort is rejected through `settings_keys`; `web: false` is rejected by the adapter's `check`, which `consult.py open` and panel setup run before creating any state.
- Final command: `python3 -m unittest discover -s tests/panel`. Result: **112 tests passed, no skips**. The fixture gained a Cursor dialect; adapter loops now branch per harness.
- Live evidence with GPT-5.6 Luna low on Cursor: a two-turn consultation read a `--read` file and answered the follow-up in one session; a full-tools turn wrote a file in its scratch directory and returned a valid envelope. Resuming an unknown UUID exited 0 and started an empty session under that ID, with a stream identical to a real resume, so session loss is undetectable and never triggers replacement. Thinking deltas streamed during reasoning.
- Not exercised live: a full panel with a Cursor participant.

## Cursor adapter review fixes, 2026-11-26

- A review panel (Opus parent, Sol high, Fable medium, Gemini 4 Neon high) found that the first entry was wrong: print mode reads the prompt from stdin when no prompt argument is given. The earlier check passed a `-` argument, which disables stdin. A live Luna run confirmed stdin delivery for new and resumed sessions.
- The same live run showed the `result` event joins every assistant message of the turn, so narration before a tool call precedes the JSON. The adapter now takes the last `assistant` event, which without `--stream-partial-output` is a complete message, and keeps `result` for success, session and usage. Every event carries `session_id`, so a turn cut off before its result event keeps its session.
- Reasoning arrives as `thinking` events (`delta`, then `completed`) with or without partial output; `progress.py` joins the deltas and prints them on completion. Partial output was dropped because each text delta arrived as its own `assistant` event.
- Completed `tool_call` events carry a `result` keyed `success`, `error`, `rejected` or `permissionDenied` (installed bundle, 2026.11.22); the last two mark the turn blocked, as Claude and Codex denials do.
- `consult.py` records a reply without a string `text` as a failed turn instead of raising, so the consultation stays usable.
- Final command: `python3 -m unittest discover -s tests/panel`. Result: **114 tests passed, no skips**.
---

Renamed from `agent-panel` to `panel` on 2026-09-11. Earlier entries keep the old paths.

## Three-harness consult test, 2026-11-26

- Consult mode opened three consultants on one brief in the default order for a Claude Code host: Codex Luna (`gpt-6-luna`, low), Claude Sonnet (low) and Cursor Luna (`gpt-5.6-luna-low`). Each returned a valid reply in one turn. The Codex provider rejected `gpt-5.6-luna` and `gpt-6.1-luna` as unknown. The user then ruled out GPT and Claude models on Cursor; the README now names `gpt-6-luna` for Codex and Composer 2.5 for Cursor live tests.
- Their advice on the Cursor reply rule changed it: the adapter joins the assistant text after the last tool call instead of taking the last assistant event, so a trailing event without text or a reply split across events still parses.
- Final command: `python3 -m unittest discover -s tests/panel`. Result: **114 tests passed, no skips**.

## Bundled Antigravity adapter and default pool, 2026-12-04

- `adapters/antigravity.py` runs `agy --input-format text --output-format stream-json` with `--model`, `--effort`, `--json-schema`, `--conversation` on resume, and per-run `--settings` permissions (`--mode accept-edits` plus `cwd`/`scratch_dir` writes and `command(*)` for participants; `write_file(*)` and `command(*)` denied for consultants). `web: false` is rejected before creating state because `search_web` still ran with `read_url(*)` denied.
- Live checks with `gemini-4-hydrogen` low on `agy 1.5.24`: confirmed stdin delivery with `--input-format text`, read-only write denial (`step_update` tool `ERROR` -> `blocked`), full-tools scratch write and shell execution, `--conversation` resume, missing-conversation pre-turn `ERROR` result (`session_unavailable`), `search_web` surviving `read_url(*)` deny, and single-field `{"text": ...}` unwrapping when `--json-schema` wraps a JSON consult reply. A two-turn `consult.py` run read a `--read` file and answered the follow-up in one session.
- Final command: `python3 -m unittest discover -s tests/panel -v && python3 -m unittest discover -s tests/spawn-agent -v`. Result: **115 panel tests and 16 spawn-agent tests passed, no skips**.
- Not exercised live: a full multi-participant panel with an Antigravity participant.
