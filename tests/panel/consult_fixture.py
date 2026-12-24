"""Real consult.py runs against harness_fixture.py, which stands on PATH under every harness's own name."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

SCRIPT = str(Path(__file__).resolve().parents[2] / 'panel' / 'scripts' / 'consult.py')
HARNESSES = {'claude': 'claude', 'codex': 'codex', 'antigravity': 'agy', 'cursor': 'agent'}


def until(condition, seconds=10):
    limit = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < limit, 'condition not reached'
        time.sleep(.01)


class Consultations:
    def __init__(self, root):
        self.root = root
        (root / 'bin').mkdir()
        for command in HARNESSES.values():
            (root / 'bin' / command).symlink_to(Path(__file__).resolve().with_name('harness_fixture.py'))
        self.env = dict(os.environ, PATH=f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}")

    def file(self, name, content):
        path = self.root / name
        path.write_text(content)
        return str(path)

    def start(self, *args):
        return subprocess.Popen([sys.executable, SCRIPT, *map(str, args)], env=self.env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def finish(self, process, expect=0):
        self.stdout, stderr = process.communicate(timeout=30)
        assert process.returncode == expect, f'exit {process.returncode}: {self.stdout}{stderr}'
        return json.loads(self.stdout)

    def run(self, *args, expect=0):
        return self.finish(self.start(*args), expect)

    def steer(self, name, **controls):
        """Controls for this consultant's next turns, replacing earlier ones. All optional:
        text, decision, objections, version: the reply; raw: its text form; native: its structured output field;
        denied: one denied tool call; warn: a stderr line; fail: exit 1 without output; exit: status after a full stream;
        stall: hang after that many events; missing: a resumed session is gone; wait_for: files to await;
        resolves: requested Claude model to confirmed ID."""
        (self.root / name).mkdir(parents=True, exist_ok=True)
        (self.root / name / 'started').unlink(missing_ok=True)  # the fixture touches it as each turn starts
        (self.root / name / 'fixture.json').write_text(json.dumps(controls))

    def open(self, name, harness='claude', model='fixture', expect=0, **controls):
        self.steer(name, **controls)
        return self.run('open', self.root / name, '--harness', harness, '--model', model,
                        '--brief', self.file('brief.md', 'BRIEF: keep the API stable.'), expect=expect)

    def ask(self, name, question='Next question.', *flags, expect=0, **controls):
        self.steer(name, **controls)
        return self.run('ask', self.root / name, '--question', self.file('question.md', question), *flags, expect=expect)

    def manifest(self, name):
        return json.loads((self.root / name / 'consult.json').read_text())

    def log(self, name):
        return [json.loads(line) for line in (self.root / name / 'log.jsonl').read_text().splitlines()]

    def argv(self, name, turn):
        return json.loads((self.root / name / 'turns' / f't{turn}' / 'command.json').read_text())['argv']

    def prompt(self, name, turn):
        return (self.root / name / 'turns' / f't{turn}' / 'input.txt').read_text()


@contextmanager
def consultations():
    with tempfile.TemporaryDirectory() as directory:
        yield Consultations(Path(directory).resolve())
