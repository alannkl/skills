# Model tiers and cost inputs

Opinionated working preferences as of 2026-12-22, not benchmark results. A listed family is a preferred line, not a verdict on each release: a new release's tier and price are unverified until reviewed. At a review, check the tier placements against observed results on each role's tasks, update the defaults, fallback order and the cost weights under Cost inputs, then refresh the dates. A model's name alone does not establish its tier.

## Capability tiers

| Harness | Frontier | Strong | Routine |
| --- | --- | --- | --- |
| Claude Code | Claude Fable | Claude Opus | Claude Sonnet |
| Codex | GPT Astra | GPT Sol | No separate default |
| Cursor | No default | Grok at `high`; Grok at `medium` | Composer |
| Antigravity | Gemini Neon at `xhigh` | Gemini Neon | Gemini Hydrogen |

Routine covers bounded retrieval and specified procedures. Strong covers general work and synthesis that preserves qualifications and relationships between supplied facts. Frontier covers demanding work that stays within the role's scope and cheap to verify. A stronger model does not expand a role's authority or replace the host's acceptance check.

Rank choices within the active harness; a shared tier does not make two harnesses' models interchangeable. The Codex roster has no cheaper family, so GPT Sol also takes routine work.

## Family rule

A family is a model line named without a version; it means the line's newest version. An explicit user pin wins. Resolve once, when a session opens, outside the cost estimate:

1. On Claude Code, pass the family as the alias.
2. Elsewhere, read the active harness's listing at most once per run: `agy models`, `agent models`, or `codex debug models`, whose large JSON needs filtering to `slug` and `supported_reasoning_levels[].effort` where `visibility` is `list`. Keep the family's IDs; drop sibling lines and special variants (mini, fast, lite, flash) nobody named.
3. Among IDs without a preview, date or extended-context tag, take the highest version, comparing each number as an integer (6.10 beats 6.9). Only when none exists, take the newest tagged ID and say so.
4. Apply the effort by flag or ID suffix, never both; Cursor takes only the suffix. Never change an effort the user set: report it unavailable. Move a default to the nearest listed level, lower first, and say so.
5. On no match or a tie, report it and follow Availability fallbacks; never invent an ID.
6. Report the family and exact ID. Resume with that ID, or for an alias, the exact ID its first turn confirmed.

## Role defaults

| Role | Claude Code | Codex | Cursor | Antigravity |
| --- | --- | --- | --- | --- |
| `collector` | `sonnet` at `medium` | `sol` at `low` | `composer` | `hydrogen` at `medium` |
| `runner` | `sonnet` at `medium` | `sol` at `low` | `grok` at `medium` | `hydrogen` at `medium` |
| `digester` | `opus` at `medium` | `sol` at `medium` | `grok` at `high` | `neon` at `medium` |
| `implementer` | `opus` at `high` | `astra` at `medium` | `grok` at `high` | `neon` at `high` |

Pass the effort where supported. Where Claude Code's native Agent tool takes no effort, it inherits the session's effort unless a custom agent definition sets one; estimate and record that inherited effort. Composer has no separate effort setting.

Start with the role default: a suitable starting choice, not a minimum. For harder synthesis within the same scope, a stronger listed model or higher supported effort is fine while the result stays cheap to check and the revised estimate still favors delegation. A demonstrated reasoning failure follows Escalate by cause in `references/dispatch.md`, which returns the step to the host.

## Availability fallbacks

Honor the user's explicit model and effort choices; fall back only within the flexibility they allow. A model is available when the active tool exposes it or the CLI's listing shows it. A native tool with fixed selectors offers only those selectors, whatever its CLI supports. Stay on the active harness: unavailability alone never justifies moving to another.

When the role default is unavailable:

1. From the same harness's roster, choose the available model you already judge sufficient for the task with the lowest expected total cost, verification and retry risk included. A lower tier qualifies when known task requirements support it; record that reason. Judge from existing context, without exploratory calls.
2. If suitability is uncertain, try the higher populated capability tiers, nearest first. On Cursor the order is Composer, Grok at `medium`, then Grok at `high`, continuing after the unavailable model.
3. If the chain reaches the host's own model, stop and do the step inline, reporting it as inline because the fallback reached the host model. Match by family, not tier: versions, aliases, context-window suffixes and effort variants count as the same model, so Grok at `medium` and at `high` match. Use the host's runtime-confirmed model, or its requested model if unconfirmed. This stop applies only to fallbacks; the initial role-default dispatch uses the decision rule in `SKILL.md` step 3.
4. Before dispatch, rerun that decision rule with the fallback's weights and speed. If no selectable choice still pays, do the step inline.

The fallback keeps the role's capability limits and its effort, except where Capability tiers or the Cursor order names one.

## Cost inputs

Cold start-up per spawn. For an unlisted harness, use the corresponding Codex CLI figure: native subagent or headless lean.

| Harness and agent type       | Cold start-up per spawn |
| ---------------------------- | ----------------------- |
| Claude Code, general-purpose | about 72,000 tokens     |
| Claude Code, Explore         | about 56,000 tokens     |
| Codex CLI, native subagent   | about 19,000 tokens     |
| Claude Code, headless lean   | about 10,000 tokens     |
| Codex CLI, headless lean     | about 13,000 tokens     |

Token weights, in units of one Claude Sonnet input token, checked against vendor pricing on 2026-12-24. Use the selected family's known rates, including after a fallback.

| Model             | Input | Cache write | Cache read | Output |
| ----------------- | ----- | ----------- | ---------- | ------ |
| Claude Fable      | 4     | 5           | 0.1        | 20     |
| Claude Opus       | 2     | 2.5         | 0.1        | 10     |
| Claude Sonnet     | 1     | 1.25        | 0.05       | 5      |
| GPT Astra         | 4     | 5           | 0.2        | 20     |
| GPT Sol           | 1     | 1.25        | 0.05       | 5      |
| Composer          | 0.25  | —           | 0.1        | 1.25   |
| Grok              | 1     | —           | 0.25       | 3      |
| Gemini Neon       | 1.5   | —           | 0.075      | 7.5    |
| Gemini Hydrogen   | 0.75  | —           | 0.0375     | 3.75   |

A dash in cache write means bill new context at the input weight. Each row covers every effort level. Above 256k input tokens, double the Grok row, up to 500k. Above 272k, double the GPT rows, except output, which rises by half.

Estimate each unknown rate from the model's capability tier with the table below, rather than doing the step inline only because a rate is unknown. Mark estimated rates in the dispatch record. Each row is the Sonnet weights times the tier's multiplier. These are estimation weights, not provider prices; effort changes the expected token count, not the multiplier.

| Tier     | Multiplier | Input | Cache write | Cache read | Output |
| -------- | ---------- | ----- | ----------- | ---------- | ------ |
| Frontier | 4          | 4     | 5           | 0.2        | 20     |
| Strong   | 2          | 2     | 2.5         | 0.1        | 10     |
| Routine  | 1          | 1     | 1.25        | 0.05       | 5      |

## Example

Extract the configuration keys from a 30,000-token reference on Claude Code, with 20 session turns to follow. The delegate is an Explore collector on Sonnet that reads the reference and returns a 1,500-token record; the main agent writes a 400-token work order, spot-checks 2,000 tokens of cited locations, and carries a 10% retry risk.

| Path                                                                                                                  | Main on Fable                                                                | Main on Sonnet                                                             |
| --------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| Inline: read 30,000 tokens as cache write, then re-read them as cache read on 20 turns                                | 150,000 + 60,000 = 210,000                                                   | 37,500 + 30,000 = 67,500                                                   |
| Delegated: start-up, delegate read, delegate reply, then the work order, record, re-reads, spot check, and retry risk | 70,000 + 37,500 + 7,500 + 8,000 + 7,500 + 3,800 + 10,000 + 12,000 = 156,300  | 70,000 + 37,500 + 7,500 + 2,000 + 1,900 + 1,900 + 2,500 + 12,000 = 135,300 |
| Decision                                                                                                              | delegate                                                                     | inline                                                                     |

The main agent's tier decides: the same step pays on Fable and does not on Sonnet.
