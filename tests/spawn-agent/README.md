# Spawn-agent tests

Run from the repository root:

```bash
python3 -m unittest discover -s tests/spawn-agent -v
```

`fixtures/` holds real headless output captured from each supported CLI answering "Reply with exactly the word OK", trimmed to the fields `run.py` parses. Failure, mode, lean, timeout, and recovery cases are built in `test_run.py` by editing those samples and exercising `run.py` against local executable fixtures. Recapture a fixture when a harness changes its output protocol.
