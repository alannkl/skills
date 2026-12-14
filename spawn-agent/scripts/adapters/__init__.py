"""Bundled headless harness adapters for spawn-agent."""
from .antigravity import AntigravityAdapter
from .claude import ClaudeAdapter
from .codex import CodexAdapter
from .cursor import CursorAdapter

ADAPTERS = {
    'antigravity': AntigravityAdapter,
    'claude': ClaudeAdapter,
    'codex': CodexAdapter,
    'cursor': CursorAdapter,
}

HARNESSES = tuple(sorted(ADAPTERS))


def get_adapter(harness):
    cls = ADAPTERS.get(harness)
    if cls is None:
        raise ValueError(f'Unknown harness: {harness}')
    return cls()
