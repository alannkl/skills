# Consult mode

## Open consultants

Unless the user names a harness or model, take consultants in order from the default pool in `SKILL.md`, skipping the host's family; if the first remaining entry shares the host's harness, move the first entry on another harness ahead of it. Further unnamed consultants repeat that order. Each follows Default roster in `SKILL.md` for model, effort and fallbacks.

Before opening, report each consultant's harness, model and effort, the directories it may read, web access and the turn timeout, reusing existing authorization and confirming only what falls outside it. Open each consultant once per chat in its own directory under one consultation directory used by no other chat, such as `/absolute/consult/astra`, with the same brief stating the goal, scope, acceptance criteria and first question; `round` and `ask` continue it. Run from this skill's directory:

```bash
python3 scripts/consult.py open /absolute/consult/astra --harness codex --model MODEL --effort high \
  --brief /absolute/brief.md --read /absolute/repo
python3 scripts/consult.py round /absolute/consult/astra /absolute/consult/fable --share-replies \
  --question /absolute/question.md --attach /absolute/plan.md --attach /absolute/consult/host-note.md
```

Only a stop, a reset or the user removing that consultant closes it: `python3 scripts/consult.py close /absolute/consult/astra`. To add a consultant mid-chat at the user's request, open it with a brief carrying the recorded decisions. Adding or removing one leaves the others' sessions in place and needs no reset.

## Consultations

Choose consultations by their purpose, without a fixed count per task. A single exchange, without a sign-off, serves:

- **Focused question**, or a request only for an opinion, such as "ask Fable what it thinks": relay the second opinion.
- **Approach**, an early direction the host chose or started: ask for objections, risks and alternatives, before committing where possible, stating any work already done. Relay the reply and record how each objection was handled.
- **Routed follow-up**, unless it changes a signed-off version. It does not restart completed reviews.

Rounds ending in a sign-off serve:

- **Plan.**
- **Design question** the user left open, when costly or hard to reverse; otherwise a single exchange.
- **Deliverable.** Final review is required when the user invokes this skill for deliverable work in consult mode, explicitly or by default, and whenever review was requested or promised. Advice on one question does not promise review of all subsequent work.

### Host's pass

In every consultation, unless the user waives it, complete your own full pass on the same question, sized to it. Dispatch first and work while the consultants do. Save the pass (answer, main reasons and uncertainties, or what evidence is missing) in a host note, and only then read any reply, however early it arrives. For a plan or deliverable, check it against the acceptance criteria and list known weaknesses. On a later round or follow-up, cover the new question or what changed.

Keep the note in the consultation directory, outside the repo and every `--read` directory. After the replies, add what they changed and why, including every disagreement, leaving the pass intact.

### What consultants receive

Every consultant receives the same question and attachments, except that an explicit request naming some consultants, such as "get Fable's opinion", goes only to those. For an Antigravity consultant, which can only read files by path, include a file list.

Single exchanges and opening rounds are independent: no consultant sees the host's position, or another's reply unless reconsulting on a disputed finding. A focused question sends the question, evidence and constraints. A design question states the original goal, context and hard constraints and asks each consultant for its own complete solution, the best and cleanest, never a fixed menu of options or an interim "A or B" framing. An approach, plan or deliverable review sends the direction or artifact with its acceptance criteria.

### Rounds and sign-off

In every round and sign-off question, define an **objection** as something that would make the result wrong or unsafe, and ask for everything else under notes.

1. **Opening round.** `open` the consultants, or send `round` without `--share-replies` to those already open.
2. **Later rounds.** Revise: combine the best parts of the solutions, and fix each finding or answer it with a reason. Freeze that version and send it with `round --share-replies`, the host note and a list of what changed. Ask each consultant to critique the version and the other replies and update its position. The version stays fixed during its round; new user decisions wait for the next one unless they make the round pointless.
3. **Sign-off.** Once a later round leaves no objection, settle open user choices, send the exact version with `round --sign-off FILE`, then run `check-sign-off` with every consultant taking part. Any change after that needs a new sign-off from all. Sign finished work of several files as one patch, new files included, exported against a named commit; before claiming approval, export it again and run `check-sign-off` on the new export.
4. **Stop** when all approve. An objection at sign-off starts another later round. After three later rounds, or sooner when an objection repeats with nothing new, take both sides to the user. The host never overrules an objection. The user can: complete the sign-off with that objection standing and report the user's override, never unanimity.

### Running and failures

Run each `consult.py` call as a background command whose exit notifies the host, launching all `open` calls together, and act on the notifications rather than polling. Pass a longer `--timeout` when a turn needs it.

A required consultation needs a usable reply from every consultant; the rules that follow apply to each consultant separately, and the others' replies stand. If a required turn in an open consultation has no usable reply, confirm the turn is recorded and the prior invocation has stopped, inspect its effects if `had_activity` is `true`, then retry once through `ask` with the same question, attachments and `--sign-off`, also attaching each `<consultant>/turns/tN/reply.md` its `shared_replies` names, or that turn's text from `log.jsonl` when an older turn has no such file. Never retry a permission, quota, authentication or unsupported-capability failure unchanged: fix the cause first. A blocked turn's text is unapproved evidence, usable when disclosed; it never completes a required consultation or a sign-off, so rerun it or have the user waive it. If only another harness or model can answer, open a fresh consultant there with the recorded context, within the user's authorization, and report the change; pass `--replaces` with the failed consultant's directory, so its sign-off can stand in. That is refused when the consultant objected, or said anything in a sign-off attempt that gave no valid decision: take that sign-off to the user; a session ID never moves between harnesses. If termination is uncertain, report the consultation blocked without launching another invocation. After a second failure of the same turn, report a failed consultation and leave completion pending unless the user waives it. Before the consultation exists, a failure such as an unknown harness or unreadable brief is a configuration error: fix it, then open.

## Relay and deliver

Open every relay with the host's final conclusion, marked as the host's: the one conclusion the user can act on, reached after weighing the replies. With two or more consultants, it addresses each disagreement and is followed by where they agree and disagree. Then relay each consultant under its own `Second opinion from MODEL` heading, such as `Second opinion from Fable`, as concise advice: the points that changed or challenged the host's plan and every explicit disagreement, quoted verbatim only when the user asks. Consultants' advice is evidence: the host weighs their reasons rather than counting votes and stays accountable. Their approval covers the candidate only; it never permits an action, replaces the user's approval or changes what the user decided.

Deliver routed work through the consultation ledger: list the current task's consultation turns by consultant and turn number, each with the host's pass, the consultant's verdict, what changed and why, and every disagreement; add the signed version's SHA-256 and `check-sign-off` result, and link each consultant's `log.jsonl`. The ledger must match the log; writing it requires no further consultation. A focused question may fold the ledger into its second-opinion relay.

## Consultant commands

`scripts/consult.py` runs one read-only participant per directory.

| Command | Behavior |
| --- | --- |
| `open DIR --harness H --model M [--effort E] [--web \| --no-web] --brief FILE [--replaces DIR] [--attach FILE ...] [--read DIR ...]` | Start a session and answer the brief. `--replaces` names a failed consultant in the same consultation directory that this one stands in for. Web retrieval defaults to enabled; `--no-web` disables it. Cursor rejects `--effort`; Antigravity and Cursor reject `--no-web`. A fresh consultation requires a new directory. Pass `--spawn-agent-dir DIR` (or set `SPAWN_AGENT_DIR`) before the subcommand if `spawn-agent` is not installed beside `panel`. |
| `ask DIR --question FILE [--sign-off FILE] [--attach FILE ...] [--read DIR ...]` | Resume one saved session. Also retries a failed opening turn, since a second `open` rejects that directory. Rejects closed consultations. |
| `round DIR ... --question FILE [--share-replies] [--sign-off FILE] [--attach FILE ...] [--read DIR ...]` | Send one question to several open consultations in parallel. `--share-replies` gives each the latest usable replies of the other listed consultants from before the round, and its own if its session was replaced since. |
| `check-sign-off FILE DIR ...` | Exit 0 only when every listed consultant's latest sign-off attempt approves `FILE` as it is now and nobody ever asked to sign in the same consultation directory is left out; otherwise exit 1 with each reason. A replaced consultant counts as covered while its replacement approves, and is listed with `replaced_by`: name it when reporting the sign-off. A removed one still counts: report that approval as the user's decision, not as unanimous. A consultant with a turn in progress does not count. |
| `close DIR` | Close the consultation on stop or reset. |
| `reopen DIR --question FILE [--attach FILE ...] [--read DIR ...]` | Reopen a closed consultation and answer the new question with the saved session, model, effort and permissions. |

Files are read once at dispatch and inlined into the question; a `--sign-off` file must be UTF-8 text. Bundled harnesses run through `spawn-agent`'s `run.py` in `read-only` mode: `--read` grants directory access through `--add-dir` on Claude and Cursor, per-run `read_file` rules on Antigravity, or Codex's read-only sandbox. No harness grants the consultant write capability; consultants keep file reads, skills, subagents and web when enabled, and can read installed skills. Register external harnesses with `--adapter NAME=FILE`, as described under Additional harnesses in `references/panel-mode.md`.

A schema requires each reply's `text`, plus `decision` (`approve` or `object`), `blocking_objections` and `version`, the first 12 characters of the file's SHA-256, on a sign-off turn. `--timeout` defaults to 600 seconds and cancels a turn that never returns, leaving the session open. For a turn, stdout carries one JSON object with `ok`, `status`, the turn number, the count of `permission_notices` and the path of the saved `reply`, never its text; the log holds the notices themselves; `round` lists one per consultant under `consultants`. Exit 2 means at least one consultant gave no usable reply, or a command failed; `status` and `error_kind` distinguish a timeout, failed turn or configuration error. After dispatch, `error` only points to `log.jsonl` and the attempt directory, which hold the cause. `not_run` means nothing was sent; `record_failed` means a result was not saved, so reconcile the attempt with the log before resuming. An unconfirmed timeout cancellation warns that the process may still be running.

`DIR/consult.json` records the harness, model, session and readable directories. `DIR/log.jsonl` records every question and reply; `DIR/turns/tN/` holds native captures, `reply.md`, headed `UNAPPROVED` for a blocked turn, and the signed copy.

Every command except `check-sign-off` takes a writer lock and can be refused while a check reads the records. Before dispatch, the runner records `pending_turn`, cleared only once a determinate outcome is recorded. Active writers, missing completion records, unfinished turns and uncertain termination block every command that takes the lock. Reconcile the saved records and confirm termination before resuming; changing the closed/open flag does not resolve these conditions.

A terminal session-loading failure starts one fresh session within the same turn timeout. It retains prior questions, captured attachments and replies as context and records `replacement` in the reply and log, with the old session under `retired_sessions` in the manifest. The original attempt stays in `turns/tN/`; the fresh attempt uses `turns/tN/fresh/`. Normal follow-ups then use the replacement session. A missing saved session ID is an incomplete record, not proof of a terminal native failure.
