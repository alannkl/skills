# Agent-panel tests

Run from the repository root:

```bash
python3 -m unittest discover -s tests/panel -v
```

The suite uses local fixtures, including disposable Git repositories and subprocesses. It does not call live model services. Tests and their fixtures stay outside the installable `panel/` skill.

`test_continuation.py` covers repeated questions with the same three participants across all presets, shared history, fresh approvals and limits, retained workspaces, stop/reopen/reset, terminal session replacement, fresh sessions with history supplied by reference, failed resumes, crash recovery, version-3 continuation and separate CLI invocations. Chat-message routing and the stop/solo interpretation are host instructions; the offline suite verifies the runner commands they use.

`test_consult.py` covers consultation reopening, retained settings and history, writer exclusion, unfinished records and terminal session replacement. `consult_fixture.py` runs the real `consult.py` against every bundled harness's fixture and steers each consultant separately. On it, `test_consult_records.py` covers what a turn prints and saves, blocked turns, pinned Claude aliases and older records; `test_rounds.py` covers one frozen package sent to several consultants and shared replies; `test_sign_off.py` covers sign-off turns and `check-sign-off`. `test_replacement.py` covers stand-ins for consultants that broke. Adapter fixtures distinguish definitive session loss from transient errors, denied permissions and misleading successful content.

For live testing, use only Claude Sonnet (`sonnet`) on Claude Code, GPT Luna (`gpt-6-luna`) on Codex, Gemini 4 Hydrogen (`gemini-4-hydrogen`) on Antigravity and Composer 2.5 (`composer-2.5`) on Cursor. Never run a GPT or Claude model on Cursor. Include reasoning effort in the proposed roster before launching. This testing constraint does not restrict models available for normal panel work.

See [validation history](VALIDATION.md) for recorded live checks and limitations.
