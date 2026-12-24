#!/usr/bin/env python3
"""Indexes the messages the user typed in recent agent sessions, across harnesses.

Reads Claude Code, Codex, Cursor CLI and Antigravity CLI logs under $HOME
read-only and drops injected context, tool results, subagent and headless
prompts. Each message kept is marked typed, or uncertain when its log cannot
show that a person typed it. Splits them into time slices for collectors and
lists every session active in each slice. Message text goes to files only;
stdout carries counts and paths. Files that lack a format's markers are counted
as unrecognized, never guessed.
"""
import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

DEFAULT_DAYS = 14
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
INVOCATION = re.compile(r"^\s*(?:<command-message>retrospect</command-message>|\[?[/$]retrospect\b)")
LIMITS = {
    "claude-code": "an embedding app can send prompts nobody typed with the same tags as typed ones, and command-line "
                   "runs started from inside an app can carry its name",
    "codex": "an embedding app can send prompts nobody typed, such as scheduled ones, that look the same as typed ones",
    "cursor": "headless runs (agent -p) are indistinguishable from typed sessions, so every message is uncertain; "
              "tool results are not logged",
    "antigravity": "tool-call and subagent steps are unverified",
}


def main():
    args = parse_args()
    home = Path.home()
    until = dt.datetime.now(dt.timezone.utc)
    try:
        window = resolve_window(args.since, stamp_paths(home, args.focus), until)
    except ValueError as error:
        print(json.dumps({"error": str(error)}))
        return 2
    project = str(Path(args.project).expanduser().resolve()) if args.project else None
    since = window["since"]
    answers, answer_problems = read_app_answers(home / ".agents" / "retrospect-apps")

    readers = {"claude-code": lambda home, since: read_claude(home, since, answers),
               "codex": lambda home, since: read_codex(home, since, answers),
               "cursor": read_cursor, "antigravity": read_antigravity}
    harvests, harnesses, messages, sessions = {}, {}, [], []
    for name, reader in readers.items():
        harvest = harvests[name] = reader(home, since)
        harnesses[name] = harvest.report(LIMITS.get(name))
        messages += harvest.messages
        sessions += harvest.sessions

    messages = [m for m in messages if m["time"] >= since and matches_project(m["project"], project)]
    spoken_in = {m["transcript"] for m in messages}
    sessions = [s for s in sessions if s["last"] >= since
                and (s["transcript"] in spoken_in or matches_project(s["project"], project))]
    invoking = lambda item: harvests[item["harness"]].invoking_session(item["session"])
    excluded = sorted({(item["harness"], invoking(item)) for item in messages + sessions if invoking(item)})
    messages = sorted((m for m in messages if not invoking(m)), key=lambda m: m["time"])
    sessions = [s for s in sessions if not invoking(s)]
    for name in harnesses:
        kept = [m["provenance"] for m in messages if m["harness"] == name]
        harnesses[name].update(messages=len(kept), uncertain_messages=kept.count("uncertain"))

    out = Path(args.out).expanduser() if args.out else home / ".tmp" / "retrospect" / until.strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    summary = {
        "window": {**window, "since": iso(since), "until": iso(until)},
        "project": project,
        "harnesses": harnesses,
        "apps": count_apps(messages, sessions, answers),
        "excluded_sessions": [{"harness": h, "session": s} for h, s in excluded],
        "projects": count_projects(messages),
        "slices": write_slices(out, messages, sessions, args.slices, since, until),
        "out": str(out),
    }
    if answer_problems:
        summary["app_answer_problems"] = answer_problems
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return 0


def parse_args():
    parser = argparse.ArgumentParser(
        description="Index the user's messages from recent agent sessions into time slices.",
        epilog="Exits 0 with a JSON summary on stdout (window, per-harness status and counts, embedding apps, excluded "
               "sessions, message counts per project, slice files); 2 for an unusable --since or --focus. The window "
               f"starts at the later of {DEFAULT_DAYS} days ago, the time in ~/.agents/retrospect-last-run and, with "
               "--focus, the time in ~/.agents/retrospect-last-run-<slug>, unless --since is given. "
               "Sessions that invoke retrospect are excluded with their subagents. ~/.agents/retrospect-apps holds one '<app> typed' or "
               "'<app> not-typed' line per app that embeds Claude Code or Codex; an app without a line is uncertain. "
               "Each slice-<n>.json holds its messages and the sessions active in its time range; message text never "
               "reaches stdout.",
    )
    parser.add_argument("--since", help="Window start, ISO 8601 date or time; naive values are local time")
    parser.add_argument("--project", help="Keep only sessions in this directory or below it")
    parser.add_argument("--focus", metavar="SLUG", help="Kebab-case topic slug whose last-run stamp also bounds the window")
    parser.add_argument("--slices", type=int, default=3, help="Number of time slices (default 3)")
    parser.add_argument("--out", help="Output directory; default ~/.tmp/retrospect/<UTC time>/")
    return parser.parse_args()


def stamp_paths(home, focus):
    """The full-run stamp, plus the focus topic's own stamp when a slug is given."""
    if focus is not None and not SLUG.fullmatch(focus):
        raise ValueError(f"--focus is not a kebab-case slug: {focus!r}")
    stamps = home / ".agents"
    return [stamps / "retrospect-last-run"] + ([stamps / f"retrospect-last-run-{focus}"] if focus else [])


def resolve_window(since_arg, stamp_paths, until):
    if since_arg:
        try:
            return {"since": parse_time(since_arg), "source": "argument"}
        except ValueError:
            raise ValueError(f"--since is not an ISO 8601 date or time: {since_arg!r}")
    window = {"since": until - dt.timedelta(days=DEFAULT_DAYS), "source": f"default {DEFAULT_DAYS} days"}
    notes = []
    for path in stamp_paths:
        if not path.exists():
            continue
        try:
            stamp = parse_time(path.read_text().strip())
        except ValueError:
            notes.append(f"{path} is not an ISO 8601 time; ignored")
            continue
        if stamp > window["since"]:
            window.update(since=stamp, source=f"last run stamp {path}")
    if notes:
        window["note"] = "; ".join(notes)
    return window


def read_app_answers(path):
    """The user's answer per embedding app, plus a report of each line that gives no usable answer."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return {}, []
    except OSError as error:
        return {}, [f"{path} is unreadable: {error.strerror}"]
    given, problems = {}, []
    for number, line in enumerate(lines, 1):
        words = line.strip().rsplit(None, 1)
        if len(words) == 2 and words[1] in ("typed", "not-typed"):
            given.setdefault(words[0], set()).add(words[1])
        elif words:
            problems.append(f"{path} line {number} is not '<app> typed' or '<app> not-typed'; ignored")
    problems += [f"{path} answers both typed and not-typed for {app}; ignored"
                 for app, seen in given.items() if len(seen) > 1]
    return {app: seen.pop() for app, seen in given.items() if len(seen) == 1}, problems


class Harvest:
    """What one harness reader found: messages, sessions, file counts and any gap in its evidence."""

    def __init__(self, root):
        self.root = root
        self.messages, self.sessions = [], []
        self.files = self.unrecognized = self.headless = self.subagent = 0
        self.gap = None
        self.invoked, self.parents = set(), {}

    def note_invocation(self, session, texts):
        if any(INVOCATION.match(text) for text in texts):
            self.invoked.add(session)

    def invoking_session(self, session):
        """The session or the nearest ancestor of a subagent that invokes retrospect, else None."""
        while session and session not in self.invoked:
            session = self.parents.get(session)
        return session

    def add_session(self, harness, session, project, transcript, role, times, apps=()):
        if not times:
            return
        self.files += 1
        self.headless += role == "headless"
        self.subagent += role == "subagent"
        self.sessions.append({"harness": harness, "session": session, "project": project, "transcript": str(transcript),
                              "role": role, "first": min(times), "last": max(times),
                              **({"apps": sorted(apps)} if apps else {})})

    def add_message(self, harness, session, project, transcript, time, text, provenance, app=None):
        text = text.strip()
        if text:
            self.messages.append({"harness": harness, "session": session, "project": project,
                                  "transcript": str(transcript), "time": time, "text": text,
                                  "provenance": provenance, **({"app": app} if app else {})})

    def report(self, limits):
        if not self.root.is_dir():
            return {"status": "absent", "root": str(self.root)}
        status = "unrecognized" if self.unrecognized and not self.files else "read"
        report = {"status": status, "root": str(self.root), "sessions": self.files, "headless": self.headless,
                  "subagent": self.subagent, "unrecognized_files": self.unrecognized}
        if limits:
            report["limits"] = limits
        if self.gap:
            report["gap"] = self.gap
        return report


# Claude Code: ~/.claude/projects/<slug>/<session>.jsonl, subagents in <session>/subagents/.
IDE_BLOCK = re.compile(r"<ide_[a-z_]+>.*?</ide_[a-z_]+>\s*", re.S)


def read_claude(home, since, answers):
    harvest = Harvest(home / ".claude" / "projects")
    for path in recent(harvest.root.glob("*/*/subagents/*.jsonl"), since):
        records = list(jsonl(path))
        harvest.parents[path.stem] = path.parents[1].name
        harvest.note_invocation(path.stem, claude_prompts(records))
        harvest.add_session("claude-code", path.stem, first_value(records, "cwd"), path, "subagent", claude_times(records))
    for path in recent(harvest.root.glob("*/*.jsonl"), since):
        records = list(jsonl(path))
        session = first_value(records, "sessionId") or path.stem
        for name in {session, path.stem}:  # subagent directories carry the file's name
            harvest.note_invocation(name, claude_prompts(records))
        entrypoints = {r["entrypoint"] for r in records if r.get("entrypoint")}
        if not claude_identified(records, entrypoints):
            harvest.unrecognized += 1
            continue
        only_entrypoint = min(entrypoints) if len(entrypoints) == 1 else None
        senders = [(r, claude_sender(r, only_entrypoint, answers)) for r in records]
        prompts = [(r, *sender) for r, sender in senders if sender]
        kept = [prompt for prompt in prompts if prompt[1] != "not-typed"]
        role = "interactive" if kept else "headless"
        harvest.add_session("claude-code", session, first_value(records, "cwd"), path, role, claude_times(records),
                            {app for _, _, app in prompts if app})
        for record, provenance, app in kept:
            harvest.add_message("claude-code", session, record.get("cwd"), path, parse_time(record["timestamp"]),
                                claude_text(record), provenance, app)
    return harvest


def claude_item(record):
    """What holds a record's origin and prompt markers: a user record itself, a queued message's attachment, else {}."""
    if record.get("type") == "user":
        return record
    attachment = record.get("attachment") or {}
    return attachment if record.get("type") == "attachment" and attachment.get("type") == "queued_command" else {}


def claude_prompts(records):
    """Text of every prompt, whoever sent it; injected text, such as a notification or a skill body, asks for nothing."""
    for record in records:
        item = claude_item(record)
        if (item and not claude_injected({**record, "isSidechain": False}) and not item.get("isMeta")
                and origin_kind(item) in (None, "human") and item.get("turnOrigin") != "task_notification"
                and item.get("commandMode") in (None, "prompt")):
            yield claude_text(record)


def claude_identified(records, entrypoints):
    """Whether the log can show who sent its prompts: an origin, a headless run, or an entrypoint with a prompt marker."""
    items = [item for item in map(claude_item, records) if item]
    marked = any(item.get("promptSource") or item.get("turnOrigin") or item.get("commandMode") for item in items)
    return (not items or any(item.get("origin") for item in items) or any(e.startswith("sdk-") for e in entrypoints)
            or bool(entrypoints) and marked)


def claude_sender(record, only_entrypoint, answers):
    """The (provenance, app) of a prompt a person may have sent, from its own record; None for any other record.

    A prompt without a human origin belongs to an embedding app when it is tagged, or queued as a prompt: a queued
    prompt has no user record of its own, and queued notifications and messages from other agents carry an origin.
    """
    item, entrypoint = claude_item(record), record.get("entrypoint") or ""
    if not item or item.get("isMeta") or claude_injected(record) or entrypoint.startswith("sdk-"):
        return None
    if origin_kind(item) == "human":
        return "typed", None
    if item.get("origin") or not (app_tagged(item) or item.get("commandMode") == "prompt"):
        return None
    app = entrypoint or only_entrypoint
    if app and app.startswith("sdk-"):
        return None
    return answers.get(app, "uncertain"), app


def app_tagged(record):
    return record.get("promptSource") == "sdk" or record.get("turnOrigin") == "sdk"


def origin_kind(item):
    return (item.get("origin") or {}).get("kind")


def claude_injected(record):
    content = (record.get("message") or {}).get("content")
    return bool(record.get("isSidechain") or record.get("isMeta") or record.get("isCompactSummary")
                or record.get("toolUseResult") is not None
                or isinstance(content, list) and content and content[0].get("type") == "tool_result")


def claude_text(record):
    item = claude_item(record)
    content = item.get("prompt") if item is not record else (record.get("message") or {}).get("content")
    return IDE_BLOCK.sub("", block_text(content))


def claude_times(records):
    return [parse_time(r["timestamp"]) for r in records if r.get("timestamp")]


# Codex: ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl, one session_meta per file, whose originator names the
# client: codex* (any case) for Codex's own, anything else for an embedding app.
def read_codex(home, since, answers):
    harvest = Harvest(home / ".codex" / "sessions")
    for path in recent(harvest.root.glob("*/*/*/*.jsonl"), since):
        records = list(jsonl(path))
        meta = next((r.get("payload") or {} for r in records if r.get("type") == "session_meta"), None)
        if meta is None:
            harvest.unrecognized += 1
            continue
        session, source, originator = meta.get("id", path.stem), meta.get("source"), meta.get("originator") or ""
        harvest.parents[session] = meta.get("parent_thread_id")
        prompts = [(r, codex_text(item.get("content"))) for r in records if (item := codex_user_message(r))]
        inputs = [codex_text(r["payload"].get("content")) for r in records  # a subagent logs no UserMessage
                  if isinstance(source, dict) and r.get("type") == "response_item"
                  and (r.get("payload") or {}).get("role") == "user"]
        harvest.note_invocation(session, [text for _, text in prompts] + inputs)
        app, provenance = None, "typed"
        if isinstance(source, dict):
            role = "subagent"
        elif originator == "codex_exec" or source == "exec":
            role = "headless"
        elif originator.lower().startswith("codex"):
            role = "interactive"
        else:
            app = originator or None
            role = "headless" if answers.get(app) == "not-typed" else "interactive"
            provenance = answers.get(app, "uncertain")
        times = [parse_time(r["timestamp"]) for r in records if r.get("timestamp")]
        harvest.add_session("codex", session, meta.get("cwd"), path, role, times, [app] if app else [])
        if role != "interactive":
            continue
        for record, text in prompts:
            if not text.startswith("<send_user_message_question_reply>"):
                harvest.add_message("codex", session, meta.get("cwd"), path, parse_time(record["timestamp"]), text,
                                    provenance, app)
    return harvest


def codex_user_message(record):
    payload = record.get("payload") or {}
    item = payload.get("item") or {}
    completed = record.get("type") == "event_msg" and payload.get("type") == "item_completed"
    return item if completed and item.get("type") == "UserMessage" else None


def codex_text(content):
    text = block_text(content)
    return text.partition("## My request:\n")[2] if text.startswith("# Context from my IDE") else text


# Cursor CLI: ~/.cursor/projects/<slug>/agent-transcripts/<chat>/<chat>.jsonl; no per-record time or cwd.
USER_QUERY = re.compile(r"<user_query>(.*?)</user_query>", re.S)
CURSOR_TIME = re.compile(r"<timestamp>\w+, (\w+ \d+, \d+, \d+:\d+ [AP]M) \(UTC([+-])(\d+)(?::(\d+))?\)</timestamp>")


def read_cursor(home, since):
    harvest = Harvest(home / ".cursor" / "projects")
    resolved = {}
    for path in recent(harvest.root.glob("*/agent-transcripts/*/**/*.jsonl"), since):
        slug = path.relative_to(harvest.root).parts[0]
        if slug not in resolved:
            resolved[slug] = resolve_cursor_slug(slug)
        project, modified = resolved[slug], file_time(path)
        texts = [block_text((r.get("message") or {}).get("content")) for r in jsonl(path) if r.get("role") == "user"]
        queries = [(text, USER_QUERY.search(text)) for text in texts]
        subagent = "subagents" in path.parts  # its prompt carries no query tag; elsewhere untagged text is injected
        harvest.note_invocation(path.stem, [query.group(1) if query else text for text, query in queries if query or subagent])
        if subagent:
            harvest.parents[path.stem] = path.relative_to(harvest.root).parts[2]
            harvest.add_session("cursor", path.stem, project, path, "subagent", [modified])
            continue
        typed = [(cursor_time(text) or modified, query.group(1)) for text, query in queries if query]
        if not typed:
            harvest.unrecognized += 1
            continue
        harvest.add_session("cursor", path.stem, project, path, "interactive", [modified, *(t for t, _ in typed)])
        for time, text in typed:
            harvest.add_message("cursor", path.stem, project, path, time, text, "uncertain")
    return harvest


def cursor_time(text):
    match = CURSOR_TIME.search(text)
    if not match:
        return None
    for month in ("%b", "%B"):
        try:
            local = dt.datetime.strptime(match.group(1), f"{month} %d, %Y, %I:%M %p")
            break
        except ValueError:
            continue
    else:
        return None
    sign = 1 if match.group(2) == "+" else -1
    offset = dt.timedelta(hours=int(match.group(3)), minutes=int(match.group(4) or 0)) * sign
    return local.replace(tzinfo=dt.timezone(offset)).astimezone(dt.timezone.utc)


def resolve_cursor_slug(slug):
    """Finds the existing directory whose path Cursor turned into slug ('/' became '-', '.' dropped)."""
    def walk(base, rest):
        if not rest:
            return str(base)
        try:
            entries = sorted((e for e in os.scandir(base) if e.is_dir()), key=lambda e: -len(e.name))
        except OSError:
            return None
        for entry in entries:
            key = entry.name.replace(".", "")
            if key and (rest == key or rest.startswith(key + "-")):
                found = walk(Path(entry.path), rest[len(key) + 1:])
                if found:
                    return found
        return None

    return walk(Path("/"), slug) or f"cursor-slug:{slug}"


# Antigravity CLI: ~/.gemini/antigravity-cli/brain/<id>/.system_generated/logs/transcript_full.jsonl,
# workspace in conversations/<id>.db, prompts entered in the interactive CLI in history.jsonl.
USER_REQUEST = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.S)


def read_antigravity(home, since):
    harvest = Harvest(home / ".gemini" / "antigravity-cli")
    history = antigravity_history(harvest.root / "history.jsonl")
    if history is None:
        harvest.gap = f"{harvest.root / 'history.jsonl'} is missing or unreadable; every conversation is uncertain"
    shown = set().union(*(history or {}).values()) - {""}
    transcripts = harvest.root.glob("brain/*/.system_generated/logs/transcript_full.jsonl")
    for path in recent(transcripts, since):
        conversation = path.parents[2].name
        records = list(jsonl(path))
        try:
            workspace = antigravity_workspace(harvest.root / "conversations" / f"{conversation}.db")
        except (sqlite3.Error, ValueError, IndexError, UnicodeDecodeError):
            harvest.unrecognized += 1
            continue
        if not any("type" in r and "source" in r for r in records):
            harvest.unrecognized += 1
            continue
        prompts = [(r, antigravity_prompt(r)) for r in records
                   if r.get("type") == "USER_INPUT" and r.get("source") == "USER_EXPLICIT"]
        entered = (history or {}).get(conversation)
        harvest.note_invocation(conversation, [text for _, text in prompts] + list(entered or ()))
        known = history is None or entered is not None or any(one_line(text) in shown for _, text in prompts)
        role = "interactive" if known else "headless"
        times = [parse_time(r["created_at"]) for r in records if r.get("created_at")]
        harvest.add_session("antigravity", conversation, workspace, path, role, times)
        if role != "interactive":
            continue
        for record, text in prompts:
            harvest.add_message("antigravity", conversation, workspace, path, parse_time(record["created_at"]),
                                text, "typed" if entered and one_line(text) in entered else "uncertain")
    return harvest


def antigravity_prompt(record):
    content = record.get("content") or ""
    request = USER_REQUEST.search(content)
    return request.group(1) if request else content


def antigravity_history(path):
    """Prompt texts of the interactive CLI by conversation ID (None: no ID); None when the file cannot tell."""
    try:
        entries = [r for r in jsonl(path) if isinstance(r.get("display"), str)]
        if not entries and path.stat().st_size:
            return None
    except OSError:
        return None
    history = {}
    for entry in entries:
        history.setdefault(entry.get("conversationId"), set()).add(one_line(entry["display"]))
    return history


def one_line(text):
    return " ".join(text.split())


def antigravity_workspace(db_path):
    """Workspace path from trajectory_metadata_blob field 1.1, or None; headless runs can carry one too."""
    if not db_path.exists():
        raise ValueError(f"missing {db_path}")
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as db:
        row = db.execute("select data from trajectory_metadata_blob").fetchone()
    outer = proto_field(row[0], 1) if row else None
    uri = proto_field(outer, 1) if outer else None
    return uri.decode().removeprefix("file://") if uri else None


def proto_field(data, number):
    """First length-delimited value of a top-level protobuf field."""
    i = 0
    while i < len(data):
        key, i = varint(data, i)
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, i = varint(data, i)
        elif wire == 2:
            length, i = varint(data, i)
            value, i = data[i:i + length], i + length
        elif wire in (1, 5):
            i += 8 if wire == 1 else 4
            continue
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
        if field == number and wire == 2:
            return value
    return None


def varint(data, i):
    result = shift = 0
    while True:
        byte = data[i]
        i += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return result, i


def write_slices(out, messages, sessions, count, since, until):
    """Splits messages into contiguous time slices of near-equal size covering the whole window."""
    count = max(1, min(count, len(messages)))
    size, extra = divmod(len(messages), count)
    groups, start = [], 0
    for index in range(count):
        end = start + size + (index < extra)
        groups.append(messages[start:end])
        start = end
    slices = []
    for index, group in enumerate(groups):
        begin = since if index == 0 else group[0]["time"]
        end = until if index == count - 1 else groups[index + 1][0]["time"]
        active = [s for s in sessions if s["first"] <= end and s["last"] >= begin]
        path = out / f"slice-{index + 1}.json"
        path.write_text(json.dumps({"from": iso(begin), "to": iso(end), "messages": group, "sessions": active},
                                   indent=1, default=iso))
        slices.append({"file": str(path), "from": iso(begin), "to": iso(end), "messages": len(group),
                       "sessions": len(active)})
    return slices


def matches_project(value, project):
    if project is None:
        return True
    if value and value.startswith("cursor-slug:"):
        slug = project.strip("/").replace("/", "-").replace(".", "")
        value = value.removeprefix("cursor-slug:")
        return value == slug or value.startswith(slug + "-")
    return bool(value) and (value == project or value.startswith(project.rstrip("/") + "/"))


def count_projects(messages):
    counts = {}
    for message in messages:
        counts[message["project"]] = counts.get(message["project"], 0) + 1
    return dict(sorted(counts.items(), key=lambda item: -item[1]))


def count_apps(messages, sessions, answers):
    apps = {app for s in sessions for app in s.get("apps", ())} | {m["app"] for m in messages if "app" in m}
    return [{"app": app, "status": answers.get(app, "uncertain"),
             "sessions": sum(app in s.get("apps", ()) for s in sessions),
             "messages": sum(m.get("app") == app for m in messages)}
            for app in sorted(apps)]


def recent(paths, since):
    return sorted(p for p in paths if file_time(p) >= since)


def jsonl(path):
    with open(path, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict):
                yield record


def block_text(content):
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or []
                     if isinstance(b, dict) and b.get("type") in ("text", "input_text"))


def first_value(records, key):
    return next((r[key] for r in records if r.get(key)), None)


def file_time(path):
    return dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc)


def parse_time(value):
    return aware(dt.datetime.fromisoformat(value.replace("Z", "+00:00")))


def aware(value):
    return value if value.tzinfo else value.astimezone()


def iso(value):
    return value.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    sys.exit(main())
