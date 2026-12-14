# Agent-panel tests

Run from the repository root:

```bash
python3 -m unittest discover -s tests/panel -v
```

The suite uses local fixtures, including disposable Git repositories and subprocesses. It does not call live model services. Tests and their fixtures stay outside the installable `panel/` skill.

`test_continuation.py` covers repeated questions with the same three participants across all presets, shared history, fresh approvals and limits, retained workspaces, stop/reopen/reset, terminal session replacement, fresh sessions with history supplied by reference, failed resumes, crash recovery, version-3 continuation and separate CLI invocations. Chat-message routing and the stop/solo interpretation are host instructions; the offline suite verifies the runner commands they use.

`test_consult.py` covers consultation reopening, retained settings and history, writer exclusion, unfinished records and terminal session replacement. Adapter fixtures distinguish definitive session loss from transient errors, denied permissions and misleading successful content.

For live testing, use only Claude Sonnet (`sonnet`) on Claude Code (or Antigravity when testing Antigravity Claude routing), GPT Luna (`gpt-6-luna`) on Codex, Gemini 4 Hydrogen (`gemini-4-hydrogen`) on Antigravity and Composer 2.5 (`composer-2.5`) on Cursor. Never run a GPT or Claude model on Cursor. Include reasoning effort in the proposed roster before launching. This testing constraint does not restrict models available for normal panel work.

See [validation history](VALIDATION.md) for recorded live checks and limitations.
