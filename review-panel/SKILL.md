---
name: review-panel
description: Reviews a diff, branch, pull request, or named files with a panel of parallel reviewer models, then merges and triages their findings and optionally applies approved fixes. Use only when the user asks for a panel, multi-model, or multi-agent review, since it spawns several agent sessions; for an ordinary review use code-review.
---

# Review panel

Run the pipeline: scope → brief → panel → merge → triage → findings report → approval gate → fix → verify → final report.

Set the **approval mode** when the run starts. The default is **gated**. `/review-panel auto-fix` sets **auto-fix**, which grants standing approval for findings triaged with a **fix** disposition. Auto-fix never selects an **escalate** option; escalations always require a later user decision. `/review-panel review-only` sets **review-only**, which ends the run at step 4.

Arguments combine in any order: approval mode, branch, tier, and effort (`/review-panel review-only adversarial frontier xhigh`).

## 1. Scope

Load `code-review` once, now. Step 1 of its `SKILL.md` documents the resolver, its scopes, and its exit codes; use it to resolve one frozen scope for the whole panel. Use a user-named scope exactly, without adjacent changes. If the scope is empty, stop and say so. Put the resolver's `excluded` files in the brief so no voice flags or tests code that is mid-edit.

## 2. Brief and evidence

Collect the acceptance criteria from the conversation, ticket, or commit messages. Write the **review brief** to the scratchpad. Include the intent, requirements satisfied, deliberate trade-offs, known limitations, and declared non-goals, stating trade-offs and non-goals as claims with their basis. Keep it to one page. Scope exclusions belong in the brief; verdicts do not: never tell a voice what not to flag or cap a severity — triage decides. The brief is done when a stranger could reject an out-of-scope finding by citing it.

When the caller or user supplies a **plan**, leave design decisions and their reasons, trade-offs included, out of the brief; keep the scope, acceptance criteria, known limitations, and non-goals.

Give every voice the same **evidence**:

- the brief
- the patch, or the named files
- `scope.json`, which the resolver writes beside the patch; a supplied diff or named files have none
- a file list of the repository in its reviewed state

When the checkout differs from the reviewed state (another head, or anything in `excluded`) or the change touches guidance files, add one snapshot of the reviewed state and the base version of the guidance files, made with the commands in step 1 of `code-review`, and tell every voice to read them instead of the checkout. A `worktree` scope needs no snapshot: the checkout is its reviewed state. Remove a worktree you made once verification is done, or when the run ends without it.

## 3. Panel

The parent, meaning this session's harness and model, always runs `code-review` inline on the resolved scope (the **parent voice**), even under a composition the user spells out. Add the **fresh voices** of the user's **branch** and **tier**, each defaulting independently to `normal standard`. A spelled-out composition replaces both. Fresh eyes come from the context, not the model. A fresh context using the parent's model is still a fresh reviewer.

| Branch             | Each fresh voice runs                                   |
| ------------------ | ------------------------------------------------------- |
| `normal` (default) | `code-review`                                           |
| `adversarial`      | `code-review` and `adversarial-review`, in two contexts |

| Tier                 | Fresh voices                                                                                                 |
| -------------------- | ------------------------------------------------------------------------------------------------------------ |
| `quick`              | the first rival                                                                                              |
| `standard` (default) | GPT Astra (medium), Gemini Neon, Claude Opus, skipping the parent's family                                   |
| `frontier`           | first 3 from Claude Fable, GPT Astra, Gemini Neon (xhigh), Claude Opus (xhigh), skipping the parent's family |

Roster, in rank order within each tier:

| Member        | Harness     | Tier     | Sibling       |
| ------------- | ----------- | -------- | ------------- |
| Claude Fable  | claude      | frontier | Claude Opus   |
| GPT Astra     | codex       | frontier | GPT Sol       |
| GPT Sol       | codex       | strong   | GPT Terra     |
| Claude Opus   | claude      | strong   | Claude Fable  |
| Gemini Neon   | antigravity | strong   | Gemini Carbon |
| Grok          | cursor      | named    | GLM           |

- Resolve each family to a model by the family rule in step 2 of `spawn-agent`'s `SKILL.md`.
- **First rival** is the first of `standard`'s voices, skipping the parent's family, whose harness is not the parent's. With no usable rival harness, use the parent's sibling, or else the **twin**: the parent's own model in a fresh context.
- **Harness limits.** Claude models run on `claude`; `antigravity` runs one only when the user asks. Never select GPT or Claude models on `cursor`.
- `named` members join only when named.
- A named member or stand-in matching the parent's family runs as its twin; a version the user pinned runs as pinned.
- An unavailable member's sibling stands in. When a voice's run fails, follow step 5 of `spawn-agent`'s `SKILL.md`; a member that still cannot run is unavailable.

With an Opus parent in a full environment, `quick` uses Astra (medium), `standard` uses Astra (medium) and Neon, and `frontier` uses Fable, Astra and Neon (xhigh); `adversarial` runs each in both roles. Step 7 verification goes to the first rival or its stand-in, whatever the tier.

Rules:

- `adversarial-review` runs only in fresh contexts, never in the parent context. A member named twice runs as two separate fresh contexts.
- **Effort.** The most specific choice wins: the user's level for a member, the user's level for the run, the level set in the tier, then `high`. The family rule covers a missing level. A member selected twice by a tier or stand-in runs once. The parent voice keeps the session's own effort.
- **Missing member.** When a tier or user-named member is unavailable with no stand-in, stop and recommend a composition built from the available members. Proceed only after the user chooses. Sibling and twin stand-ins need no confirmation.
- Route a voice through the parent harness's built-in subagent tool when it runs on the parent's harness and that tool supports the requested model and effort; route every other voice through `spawn-agent` (`run.py --mode read-only`, passing `--read-dir` for evidence outside the repo). Either way, pass the reviewing skill's `SKILL.md` path in the prompt as its charter. Tell the voice to perform the review itself, without spawning agents or invoking `review-panel`.
- The user may name members beyond the roster: any harness or model the environment can run. For a harness `spawn-agent` does not support, run a headless CLI session by that harness's own conventions (its `--help` is the source of truth); if it cannot be run, treat it as a missing member.
- Before launching, report the resolved scope, the intent from the brief, and the panel composition to the user. Report and continue; do not wait for approval.
- Send every voice the same evidence verbatim. Launch the fresh voices in parallel and run the parent pass while they work. Collect every report unedited; do not soften or pre-judge findings. On a re-run over the same scope, pass the previous run's final report to every voice as prior findings.
- **No shell.** Tell a voice without a shell to treat the patch as authoritative for changed code, read the rest by path, and report checks it could not run, and callers it could not search for, as not run. Read-only `antigravity` cannot search or list files at all.
- **Plan.** With a plan, every `code-review` voice reviews the code first and the plan second. `adversarial-review` contexts never get the plan.
  - The first turn asks only for the code review. When the patch or file list contains the plan, leave it out of everything this turn supplies where practical; otherwise disclose that the voice saw it.
  - After the voice returns its findings, a second turn in the same session sends the plan's text and asks for mismatches and missing pieces. The plan can add a note to an earlier finding but never remove one; triage decides.
  - The parent voice writes its code findings before checking the plan; disclose that it already knew the plan.
  - A voice that cannot resume gets both steps, in order, in one prompt; disclose it.
  - If the second turn fails, the first findings stand; disclose that the voice did not check the plan.

## 4. Merge

Merge the reports into one findings list. Collapse findings with the same root cause and remedy into one, listing every affected location; keep independently actionable defects separate. Keep the highest severity, the most concrete failure scenario, and a **concurrence** tag (`flagged by 2/3 voices`). Origin carries no weight. The parent voice's findings count like any other, while concurrence signals credibility and feeds triage's confidence. Merging is done when no two findings share a root cause and remedy.

Give each merged finding a new ID, unique in the run and stable through triage, the decision round, verification, and reruns, with each source voice and its own ID beside it: `M1 (parent F2, Astra F1)`. Two voices' `F1` are different findings. Findings from verification continue the series.

In review-only mode, present the merged findings with the panel composition, any substitutions, the plan disclosures, and the checks not run; the pipeline ends there.

## 5. Triage

Invoke `review-triage` on the merged findings inline in this session. Keeping triage here preserves the conversation, review brief, and any author context recovered during the review.

Present the complete triage report, including every disposition, proposed fix, escalation, and recording edit.

In gated mode, follow the report with a **decision round** over every **fix** and **escalate** finding and every **recording edit**, defined below. Deferred and rejected dispositions stand as reported; the user can override one through the same round. Collect the decisions through the harness's multiple-choice question tool, one question per finding or recording edit, batched up to the tool's limit; with no such tool, ask in prose. Each question carries its case in its own text, so the user decides without scrolling back to the report. For a finding:

- the problem, in one or two lines
- the proposed fix
- the fix's estimated cost: files and functions touched, rough lines changed, and any risk the fix itself introduces

A **fix** finding offers **approve fix** (marked recommended), **defer**, and **reject**; an **escalate** finding offers triage's options with its recommendation marked. A recording edit's question gives its text and destination and offers **approve** and **skip**. A rejection needs the user's reason — take it from the free-text option or ask — and it travels with the finding into the final report.

In auto-fix mode, proceed with every **fix** disposition after presenting the report; if the report contains an **escalate** disposition, stop before any fix work and put its options to the user through the same decision-round format. A `/review-panel` invocation without `auto-fix` authorizes review, triage, and the decision round; only the round's answers authorize edits.

**Record durable decisions in the artifact native to each kind.** A rejection whose reason is local and non-obvious gets a comment at the finding's site stating the code's rationale — the confusion that produced the finding is itself a defect, and the comment is its fix. For a deferral, follow triage's planned comment or ticket; evidence-pending deferrals stay in the report only. A decided escalation gets an ADR when the repo keeps an ADR log. Scope rejections live in the final report only. Write each comment as the code's own voice ("validated at the parse boundary"), not as review history. List these **recording edits** apart from the fixes. The decision round also covers those its answers create, and runs for recording edits alone when no finding needs a decision. Auto-fix leaves them proposed in the report. Apply one only when the user approved that edit; approving a fix does not. They need no step 7 ruling.

If no finding has a **fix** or **escalate** disposition, the triage report and any recording edits the user approves complete the pipeline.

## 6. Fix

In gated mode, the decision round's answers define the approved set. In auto-fix mode, all **fix** dispositions are already approved. Apply the approved fixes as one batch, honoring triage's scope: nothing beyond the approved findings and escalation options. Unapproved findings remain pending.

Parallel fixers need isolation chosen by file overlap. Partition the batch into disjoint file-ownership lists before launching; only a clean partition may share the working tree, and each fixer edits only the files it owns. Overlapping files, or a fixer that needs destructive git operations (a mutation check that reverts a file), get sequential waves or per-fixer worktrees instead. On a shared tree, treat mid-flight full-suite results as noise — neighbors' half-edited files fail tests that are not failures; the gate that counts is one full-suite run on the assembled tree after every fixer lands.

## 7. Verify the fixes

Verification is a closed check, not a re-review. Send it to one fresh first-rival context, not the whole panel, and never to the parent: by this step the parent authored the fix batch, and an author's own `resolved` ruling is the one check that always passes.

Assemble the evidence in the parent so the verifier reads instead of re-derives:

- the approved findings, each mapped to the diff hunks that claim to fix it
- the fix diff
- the full-suite result on the assembled tree, which the parent runs before handing off

For each finding, require `resolved` or `unresolved` with concrete evidence, plus any blocking issues introduced by the fixes. Send unresolved and fix-introduced blocking findings through `review-triage`, present its report, and return to step 5's approval gate: gated mode runs another decision round, while auto-fix mode may take one further **fix** batch automatically. **Two post-fix verification passes is the cap.** Report findings still open at the cap instead of fixing them.

## 8. Report

Report:

- approved findings resolved and still open, including at the cycle cap, and the fixes applied
- panel composition, with any substitutions, plan disclosures, and checks not run
- findings left unapproved
- deferred and rejected findings, each with its evidence
- escalations and how they were decided
- recording edits, applied and proposed

The pipeline is complete when every approved finding is verified resolved or explicitly reported open. Recommend a fresh `/review-panel` run on the new state only when the fix batch resolved several high-or-critical findings or reworked a large share of the scope. The user re-invoking is the outer loop.
