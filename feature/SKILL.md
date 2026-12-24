---
name: feature
description: "Take a goal from direction to an open, reviewed PR, unattended after the first plan review, then walk through the provisional decisions and verify the deploy after merge."
disable-model-invocation: true
argument-hint: "[goal]"
---

# Feature

Take the goal in the argument, else the conversation, from direction to an open, reviewed PR; whether to build is settled. The run is unattended from round 1's end to step 7's stop.

## Record

At the panel's opening, create `session.md` at `plans/{yyyy-mm-dd}-{slug}/session.md` or in the repo's established planning location; `grill-to-plan` reuses it. In it, record each provisional decision as it arises, triage deferrals and rejections included. Keep a Run state block there from the start, updated at each stage boundary and stop: stage, approved plan revision and SHA-256, panel directory and status, PR URL, last reviewed commit, open verification results. Resume from it when the user returns; after compaction, reload this skill and resume from it.

## Authority

`/feature` authorizes pushing the branch, opening the PR, fixing accepted findings and PR check failures the change caused, closing a panel this run opened, and reopening the plan consultation for a material design change. Merge stays with the user.

## Workflow

1. **Direction, then grill.** Once goal and scope are clear, open a consult-mode panel through `panel` unless one is open and put the direction to it as a design question in a single exchange, without a sign-off, marking any user-named approach as a candidate, not a constraint. Run `brainstorm` to one picked direction when the user asks or when no direction is named and several are viable, announcing an inferred start with a cheap override; hold the panel's directions until divergence ends, then include them in convergence. Otherwise relay the panel's directions, asking which to take only when a material alternative arises. Then grill with `grill-to-plan` in documented mode, linking any idea file from `session.md`. Keep grill exchanges solo; until plan approval, route user follow-ups to the panel only if high-stakes or asked. `plan.md` lists the **anchor**, the direction and the user's own decisions, apart from **provisional** ones, made without their explicit pick. When merge deploys, its acceptance criteria include a **deployed check** against the deployed environment, with target, deploy-completion signal and command.
2. **Confirm the anchor** in one question listing its items, without re-walking the grill; only an explicit yes counts. Settle any edit or question, then ask again.
3. **Round 1.** Open a consult-mode panel through `panel` unless one is open, and send it `plan.md`, with the anchor settled, as the opening round of a plan consultation. Put all its changes, anchor challenges included, to the user in one batch, recommended options first; anything left undecided is provisional.
4. **Iterate to approval.** Revise and continue through `panel`'s later rounds and sign-off until **approved**: every consultant signs off on the same `plan.md`, or the user overrides each standing objection to that version, recorded in `session.md` as an override; never your own conclusion. Provisional decisions count as settled for sign-off. Stop with the open objections when one persists without new evidence or a viable revision or needs an anchor change, or after 3 unattended rounds beyond round 1. On approval, close a panel this run opened; `panel` covers planning only: built code gets no consultant review or sign-off. Build nothing before approval.
5. **Build, then gate.** Build with subagents even where `delegate` would go inline; follow it otherwise. Gate the result yourself: run build and tests, check the diff against the plan's decisions, units, non-goals and acceptance criteria without hunting bugs, and run the deployed check on any local or preview environment. Builders close gaps and the gate reruns; stop if gaps remain after two rounds. A deliberate deviation is provisional if an implementation choice and stops if it changes the anchor; one that materially changes the reviewed design reopens the closed consultation through `panel`'s reopen and step 4 before proceeding. Leave simplify and document passes to the repo's precommit.
6. **Review.** Commit the build. Give either route the approved `plan.md`, to be checked only after the code findings are in. Where the repo has its own PR workflow, open the PR through it; it reviews, triages and fixes. Otherwise run `review-panel review-only` on `<target>...HEAD`, with branch, tier and effort by risk: `standard` by default, `frontier` for cross-service, schema or contract changes or a large diff; at any tier, add `adversarial` for security, stored state, concurrency or money. Then triage with `review-triage` and fix accepted findings. An escalation stops. Each PR gets one of these routes; steps 7 and 8 are its only later checks.
7. **Verify, then stop.** Verify fixes with `review-panel`'s step 7, this session as parent and Authority as auto-fix approval; accepted findings unresolved at its cap block the run: stop. Without a repo PR workflow, open the PR with `gh` once verification resolves. Fix check failures the change caused, verifying likewise; stop on others. Stop once the PR is open, checks pass and verification is resolved.
8. **Walkthrough.** Go through every provisional decision and open question, code-changing ones first, recording changed decisions in `plan.md` as the user's, outside the sign-off. A code change passes step 5's gate; then re-review the commits since the last review as the repo's PR workflow directs, else by step 6's `review-panel` route on that range and step 7.
9. **After merge**, where merge deploys: wait for the deploy, confirm it contains the merged commit, and run the deployed check. On failure, build a repair that reproduces the failed check; it passes all of step 5, then enters step 6 as its own PR.
