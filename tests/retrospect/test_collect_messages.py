"""collect-messages.py indexes the user's messages from every harness log in the window and marks how sure it is."""
import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "retrospect" / "scripts" / "collect-messages.py"
NOW = dt.datetime.now(dt.timezone.utc)


def ago(days):
    return (NOW - dt.timedelta(days=days)).isoformat().replace("+00:00", "Z")


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def claude_typed(text, cwd="/work/app", session="s1", days=1):
    return {"type": "user", "origin": {"kind": "human"}, "message": {"content": text}, "cwd": cwd,
            "sessionId": session, "timestamp": ago(days)}


SDK_TAGS = {"promptSource": "sdk", "turnOrigin": "sdk"}


def embedded(text, app="paper-desk", session="s1", days=1, tags=SDK_TAGS, **fields):
    """A user record written by an app that embeds Claude Code."""
    return {"type": "user", "entrypoint": app, "message": {"content": text}, "cwd": "/work/app",
            "sessionId": session, "timestamp": ago(days), **tags, **fields}


def queued(text, app="paper-desk", mode="prompt", session="s1", record=None, **fields):
    """An attachment for a message queued while the agent was working."""
    return {"type": "attachment", "entrypoint": app, "cwd": "/work/app", "sessionId": session, "timestamp": ago(1),
            "attachment": {"type": "queued_command", "commandMode": mode, "prompt": text, **fields}, **(record or {})}


INVOKE = "<command-message>retrospect</command-message>\n<command-name>/retrospect</command-name>"


class CollectMessages(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)

    def run_script(self, *args):
        completed = subprocess.run([sys.executable, str(SCRIPT), "--out", str(self.home / "out"), *args],
                                   capture_output=True, text=True, env={**os.environ, "HOME": str(self.home)})
        summary = json.loads(completed.stdout)
        slices = [json.loads(Path(s["file"]).read_text()) for s in summary.get("slices", [])]
        return completed, summary, slices

    def messages(self, *args):
        _, summary, slices = self.run_script(*args)
        return summary, [m for s in slices for m in s["messages"]]

    def claude_session(self, records, slug="-work-app", session="s1"):
        write_jsonl(self.home / ".claude" / "projects" / slug / f"{session}.jsonl", records)

    def claude_subagent(self, name, parent="s1", slug="-work-app"):
        write_jsonl(self.home / ".claude" / "projects" / slug / parent / "subagents" / f"{name}.jsonl", [
            {"type": "user", "isSidechain": True, "message": {"content": "subagent prompt"}, "cwd": "/work/app",
             "sessionId": parent, "timestamp": ago(1)}])

    def cursor_chat(self, name, text, parent=None):
        chat = self.home / ".cursor" / "projects" / "gone" / "agent-transcripts" / (parent or name)
        write_jsonl((chat / "subagents" if parent else chat) / f"{name}.jsonl", [
            {"role": "user", "message": {"content": [{"type": "text", "text": f"<user_query>\n{text}\n</user_query>"}]}}])

    def answer_apps(self, text):
        answers = self.home / ".agents" / "retrospect-apps"
        answers.parent.mkdir(exist_ok=True)
        answers.write_text(text)
        return answers

    def codex_session(self, name, meta, text):
        write_jsonl(self.home / ".codex" / "sessions" / "2026" / "10" / "09" / f"rollout-{name}.jsonl", [
            {"timestamp": ago(1), "type": "session_meta", "payload": {"id": name, "cwd": "/work/app", **meta}},
            {"timestamp": ago(1), "type": "response_item", "payload": {
                "type": "message", "role": "user",
                "content": [{"type": "input_text", "text": "# AGENTS.md instructions for /work/app"}]}},
            {"timestamp": ago(1), "type": "event_msg", "payload": {
                "type": "item_completed", "item": {"type": "UserMessage", "content": [{"type": "text", "text": text}]}}},
        ])

    def antigravity_conversation(self, name, requests, workspace="/work/ag"):
        root = self.home / ".gemini" / "antigravity-cli"
        (root / "conversations").mkdir(parents=True, exist_ok=True)
        uri = f"file://{workspace}".encode()
        inner = b"\x0a" + bytes([len(uri)]) + uri
        blob = b"\x0a" + bytes([len(inner)]) + inner if workspace else b"\x12\x00"
        with sqlite3.connect(root / "conversations" / f"{name}.db") as db:
            db.execute("create table trajectory_metadata_blob (id text, data blob)")
            db.execute("insert into trajectory_metadata_blob values ('main', ?)", (blob,))
        write_jsonl(root / "brain" / name / ".system_generated" / "logs" / "transcript_full.jsonl", [
            *({"step_index": i, "type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": ago(1),
               "content": f"<USER_REQUEST>\n{request}\n</USER_REQUEST><ADDITIONAL_METADATA>m</ADDITIONAL_METADATA>"}
              for i, request in enumerate(requests)),
            {"step_index": len(requests), "type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": ago(1), "content": "sure"},
        ])
        return root / "history.jsonl"

    def test_claude_code_keeps_typed_and_queued_messages_only(self):
        """Given a Claude Code session with a typed prompt wrapped in IDE blocks, a mid-turn queued message, a tool result, a skill body, a task notification and a subagent file, when collected, then only the two typed texts are indexed, IDE blocks stripped, with the record cwd as project."""
        base = {"cwd": "/work/app", "sessionId": "s1", "timestamp": ago(1)}
        self.claude_session([
            {**claude_typed(None), "message": {"content": [
                {"type": "text", "text": "<ide_opened_file>The user opened a.py</ide_opened_file>"},
                {"type": "text", "text": "stop adding comments"}]}},
            {**base, "type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}},
            {**base, "type": "user", "message": {"content": [{"type": "tool_result", "content": "tool output"}]}},
            {**base, "type": "user", "isMeta": True, "message": {"content": "Base directory for this skill"}},
            {**base, "type": "user", "origin": {"kind": "task-notification"}, "message": {"content": "agent done"}},
            {**base, "type": "attachment", "attachment": {"type": "queued_command", "origin": {"kind": "human"},
                                                          "prompt": [{"type": "text", "text": "use pnpm not npm"}]}},
        ])
        write_jsonl(self.home / ".claude" / "projects" / "-work-app" / "s1" / "subagents" / "agent-a.jsonl",
                    [{**base, "type": "user", "isSidechain": True, "message": {"content": "subagent prompt"}}])

        summary, messages = self.messages()

        self.assertEqual(sorted(m["text"] for m in messages), ["stop adding comments", "use pnpm not npm"])
        self.assertEqual({m["project"] for m in messages}, {"/work/app"})
        self.assertEqual(summary["harnesses"]["claude-code"]["subagent"], 1)

    def test_codex_skips_injected_headless_and_subagent_input(self):
        """Given an interactive Codex session with injected AGENTS.md and an IDE-wrapped request, plus an exec session and a subagent session, when collected, then only the request text after '## My request:' is indexed and the exec and subagent sessions are counted as excluded."""
        self.codex_session("c1", {"originator": "codex_vscode", "source": "vscode"},
                           "# Context from my IDE setup:\n\n## Active file: a.py\n\n## My request:\nrun the tests first")
        self.codex_session("c2", {"originator": "codex_exec", "source": "exec"}, "You are a managed task participant.")
        self.codex_session("c3", {"originator": "codex_vscode", "source": {"subagent": {"thread_spawn": {"parent_thread_id": "c1"}}}},
                           "copied parent message")

        summary, messages = self.messages()

        self.assertEqual([(m["text"], m["provenance"]) for m in messages], [("run the tests first", "typed")])
        codex = summary["harnesses"]["codex"]
        self.assertEqual((codex["headless"], codex["subagent"]), (1, 1))

    def test_cursor_extracts_user_query_with_local_timestamp(self):
        """Given a Cursor transcript whose first user record is injected context and whose second holds a <user_query> with a UTC+8 <timestamp>, plus a subagent transcript, when collected, then one message is indexed as uncertain with its UTC time and the slug resolved to the existing project directory."""
        project = self.home / "work" / "my.app"
        project.mkdir(parents=True)
        slug = str(project).strip("/").replace("/", "-").replace(".", "")
        sent = (NOW - dt.timedelta(days=1)).replace(second=0, microsecond=0)
        local = sent.astimezone(dt.timezone(dt.timedelta(hours=8)))
        stamp = f"{local:%A}, {local:%b} {local.day}, {local.year}, {local.hour % 12 or 12}:{local:%M %p} (UTC+8)"
        chat = self.home / ".cursor" / "projects" / slug / "agent-transcripts" / "chat1"
        write_jsonl(chat / "chat1.jsonl", [
            {"role": "user", "message": {"content": [{"type": "text", "text": "<user_info>OS linux</user_info><rules>r</rules>"}]}},
            {"role": "user", "message": {"content": [{"type": "text", "text":
                f"<timestamp>{stamp}</timestamp>\n<user_query>\nkeep answers short\n</user_query>"}]}},
            {"role": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}},
            {"type": "turn_ended", "status": "success"},
        ])
        write_jsonl(chat / "subagents" / "sub1.jsonl",
                    [{"role": "user", "message": {"content": [{"type": "text", "text": "<user_query>subagent work</user_query>"}]}}])

        _, messages = self.messages()

        self.assertEqual([(m["text"], m["project"]) for m in messages], [("keep answers short", str(project))])
        self.assertEqual((messages[0]["time"], messages[0]["provenance"]), (sent.isoformat().replace("+00:00", "Z"), "uncertain"))

    def test_antigravity_history_decides_who_typed(self):
        """Given conversations that all carry a workspace, one whose ID and prompt share a history line up to whitespace, resumed with a prompt history lacks and one it holds under another conversation's ID, one known only by a slash command, one with a prompt matching a history line only by its text, one that only contains a history line's text and one matching nothing, plus one without a workspace whose ID and prompt share a line, when collected, then prompts matched by ID and text are typed, the other prompts of known or text-matched conversations are uncertain and the last two conversations with a workspace are headless."""
        self.antigravity_conversation("by-id", ["explain the\n diff", "Review this branch", "what is a slug"])
        self.antigravity_conversation("by-slash", ["Reply with the word OK"])
        self.antigravity_conversation("by-text", ["rename the\n  helper", "and its tests"])
        self.antigravity_conversation("part-text", ["rename the helper and report"])
        self.antigravity_conversation("no-match", ["Reply with exactly the word OK"])
        history = self.antigravity_conversation("by-id-no-workspace", ["what is a slug"], workspace=None)
        write_jsonl(history, [
            {"display": "/model", "timestamp": 1, "workspace": "/work/ag", "type": "slash_command", "conversationId": "by-slash"},
            {"display": "explain the diff ", "timestamp": 1, "workspace": "/work/ag", "conversationId": "by-id"},
            {"display": "rename the helper ", "timestamp": 2, "workspace": "/work/ag"},
            {"display": "what is a slug", "timestamp": 3, "workspace": "/work/ag", "conversationId": "by-id-no-workspace"},
        ])

        summary, messages = self.messages()

        self.assertEqual(sorted((m["session"], m["text"], m["project"], m["provenance"]) for m in messages if m["project"]), [
            ("by-id", "Review this branch", "/work/ag", "uncertain"),
            ("by-id", "explain the\n diff", "/work/ag", "typed"),
            ("by-id", "what is a slug", "/work/ag", "uncertain"),
            ("by-slash", "Reply with the word OK", "/work/ag", "uncertain"),
            ("by-text", "and its tests", "/work/ag", "uncertain"),
            ("by-text", "rename the\n  helper", "/work/ag", "uncertain")])
        self.assertEqual([(m["session"], m["provenance"]) for m in messages if not m["project"]],
                         [("by-id-no-workspace", "typed")])
        antigravity = summary["harnesses"]["antigravity"]
        self.assertEqual((antigravity["headless"], antigravity["uncertain_messages"]), (2, 5))
        self.assertNotIn("gap", antigravity)

    def test_antigravity_without_usable_history_is_uncertain_and_reported(self):
        """Given a conversation and a history.jsonl that is missing, cannot be opened, or holds no history line, when collected, then the conversation is indexed as uncertain and the harness report names the file as a gap."""
        history = self.antigravity_conversation("g1", ["explain the diff"])
        cases = {"missing": lambda: None, "not a file": history.mkdir,
                 "no history line": lambda: (history.rmdir(), history.write_text("not json\n"))}
        for name, prepare in cases.items():
            with self.subTest(name):
                prepare()
                summary, messages = self.messages()
                self.assertEqual([(m["text"], m["provenance"]) for m in messages], [("explain the diff", "uncertain")])
                self.assertIn(str(history), summary["harnesses"]["antigravity"]["gap"])

    def test_antigravity_with_empty_history_is_headless(self):
        """Given a conversation and an empty history.jsonl, when collected, then the conversation is headless and no gap is reported."""
        self.antigravity_conversation("h1", ["Reply with exactly the word OK"]).touch()

        summary, messages = self.messages()

        self.assertEqual(messages, [])
        antigravity = summary["harnesses"]["antigravity"]
        self.assertEqual((antigravity["headless"], "gap" in antigravity), (1, False))

    def test_window_starts_at_later_of_stamp_and_fourteen_days(self):
        """Given a stamp three days old, when collected, then the window starts at the stamp and older messages are left out; given no stamp, it starts fourteen days ago; given --since, that time wins."""
        self.claude_session([claude_typed("fifteen days", days=15), claude_typed("five days", days=5),
                             claude_typed("one day", days=1)])

        _, messages = self.messages()
        self.assertEqual([m["text"] for m in messages], ["five days", "one day"])

        _, messages = self.messages("--since", ago(20))
        self.assertEqual([m["text"] for m in messages], ["fifteen days", "five days", "one day"])

        (self.home / ".agents").mkdir()
        (self.home / ".agents" / "retrospect-last-run").write_text(ago(3) + "\n")
        summary, messages = self.messages()
        self.assertEqual([m["text"] for m in messages], ["one day"])
        self.assertEqual(summary["window"]["since"], ago(3))

    def test_focus_window_starts_at_latest_of_full_and_focus_stamps(self):
        """Given a full-run stamp three days old and a focus stamp two days old, when collected with that focus, then the window starts at the focus stamp; without --focus or with another slug, at the full-run stamp; with a focus stamp older than the full-run stamp, at the full-run stamp; an invalid slug exits 2."""
        self.claude_session([claude_typed("five days", days=5), claude_typed("2.5 days", days=2.5),
                             claude_typed("one day", days=1)])
        stamps = self.home / ".agents"
        stamps.mkdir()
        (stamps / "retrospect-last-run").write_text(ago(3) + "\n")
        (stamps / "retrospect-last-run-shortcuts").write_text(ago(2) + "\n")
        (stamps / "retrospect-last-run-old-topic").write_text(ago(10) + "\n")

        summary, messages = self.messages("--focus", "shortcuts")
        self.assertEqual([m["text"] for m in messages], ["one day"])
        self.assertEqual(summary["window"]["source"], f"last run stamp {stamps / 'retrospect-last-run-shortcuts'}")

        for args in [(), ("--focus", "new-topic"), ("--focus", "old-topic")]:
            summary, messages = self.messages(*args)
            self.assertEqual([m["text"] for m in messages], ["2.5 days", "one day"], args)
            self.assertEqual(summary["window"]["source"], f"last run stamp {stamps / 'retrospect-last-run'}")

        completed, summary, _ = self.run_script("--focus", "Bad Slug")
        self.assertEqual(completed.returncode, 2)
        self.assertIn("--focus", summary["error"])

    def test_sessions_invoking_retrospect_are_excluded(self):
        """Given a session whose typed message invokes /retrospect, when collected, then none of its messages are indexed and its id is listed as excluded."""
        self.claude_session([claude_typed("keep this")])
        self.claude_session([claude_typed("<command-message>retrospect</command-message>\n<command-name>/retrospect</command-name>",
                                          session="s2"),
                             claude_typed("only the last week", session="s2")], session="s2")

        summary, messages = self.messages()

        self.assertEqual([m["text"] for m in messages], ["keep this"])
        self.assertEqual(summary["excluded_sessions"], [{"harness": "claude-code", "session": "s2"}])

    def test_embedded_app_prompts_need_a_marker_and_stay_uncertain(self):
        """Given a session of an unanswered app with a tagged prompt, prompts carrying either tag alone, a slash command, and every injected shape (notification, scheduled turn, command output, continuation summary, interruption, and tagged meta, sidechain, summary, tool-result and non-human records), when collected, then only the four prompts are indexed, as uncertain and with the app's name, and the summary lists the app."""
        system = lambda origin: {"promptSource": "system", "turnOrigin": origin}
        slash = "<command-message>tidy</command-message>\n<command-name>/tidy</command-name>"
        self.claude_session([
            embedded("use pnpm"),
            embedded("source tag only", tags={"promptSource": "sdk"}),
            embedded("turn tag only", tags={"turnOrigin": "sdk"}),
            embedded(slash, tags={"turnOrigin": "sdk"}),
            embedded("<task-notification>done", tags=system("task_notification"), origin={"kind": "task-notification"}),
            embedded("<task-notification>done", tags=system("task_notification")),
            embedded("run the nightly check", tags=system("scheduled")),
            embedded("<local-command-stdout>ok</local-command-stdout>", tags={}),
            embedded("This session is being continued from a previous conversation", tags={}),
            embedded("[Request interrupted by user]", tags={}),
            embedded("skill body", isMeta=True),
            embedded("sidechain prompt", isSidechain=True),
            embedded("compact summary", isCompactSummary=True),
            embedded("tool output", toolUseResult={"stdout": "x"}),
            embedded([{"type": "tool_result", "content": "tool output"}]),
            embedded("peer message", origin={"kind": "peer"}),
        ])

        summary, messages = self.messages()

        self.assertEqual(sorted(m["text"] for m in messages), sorted(["use pnpm", "source tag only", "turn tag only", slash]))
        self.assertEqual({(m["provenance"], m["app"]) for m in messages}, {("uncertain", "paper-desk")})
        self.assertEqual(summary["apps"], [{"app": "paper-desk", "status": "uncertain", "sessions": 1, "messages": 4}])
        self.assertEqual(summary["harnesses"]["claude-code"]["uncertain_messages"], 4)

    def test_app_answers_separate_apps_with_identical_tags(self):
        """Given a typed app, an automated app and a third app whose records carry identical tags, when collected without answers, then all three are uncertain; when the answers file calls the first typed and the second not-typed, then the first's prompts are typed, the second's session is headless with no messages, and the third stays uncertain."""
        for app in ["paper-desk", "night-runner", "new-desk"]:
            self.claude_session([embedded("check the build", app=app, session=app)], session=app)

        _, messages = self.messages()
        self.assertEqual({m["app"]: m["provenance"] for m in messages},
                         {"paper-desk": "uncertain", "night-runner": "uncertain", "new-desk": "uncertain"})

        self.answer_apps("paper-desk typed\nnight-runner not-typed\n")
        _, summary, slices = self.run_script()

        self.assertEqual({m["app"]: m["provenance"] for s in slices for m in s["messages"]},
                         {"paper-desk": "typed", "new-desk": "uncertain"})
        self.assertEqual({s["session"]: s["role"] for part in slices for s in part["sessions"]},
                         {"paper-desk": "interactive", "night-runner": "headless", "new-desk": "interactive"})
        self.assertEqual(summary["apps"], [
            {"app": "new-desk", "status": "uncertain", "sessions": 1, "messages": 1},
            {"app": "night-runner", "status": "not-typed", "sessions": 1, "messages": 0},
            {"app": "paper-desk", "status": "typed", "sessions": 1, "messages": 1}])
        self.assertNotIn("app_answer_problems", summary)

    def test_queued_messages_of_an_app_are_indexed_like_its_prompts(self):
        """Given an app session with a tagged prompt, two queued messages without origin (text and blocks), and a queued notification, peer message, sidechain message and meta message, when collected, then the prompt and the two queued messages are indexed under the app, uncertain without an answer and typed with one."""
        self.claude_session([
            embedded("start the build"),
            queued("use pnpm not npm"),
            queued([{"type": "text", "text": "and skip the docs"}]),
            queued("agent done", mode="task-notification", origin={"kind": "task-notification"}),
            queued("agent done without origin", mode="task-notification"),
            queued("peer message", origin={"kind": "peer"}),
            queued("sidechain message", record={"isSidechain": True}),
            queued("meta message", isMeta=True),
        ])
        expected = ["and skip the docs", "start the build", "use pnpm not npm"]

        for answer, provenance in [("", "uncertain"), ("paper-desk typed\n", "typed")]:
            self.answer_apps(answer)
            summary, messages = self.messages()
            self.assertEqual(sorted(m["text"] for m in messages), expected)
            self.assertEqual({(m["app"], m["provenance"]) for m in messages}, {("paper-desk", provenance)})
            self.assertEqual(summary["apps"][0]["messages"], 3)

    def test_codex_sessions_of_another_app_need_an_answer(self):
        """Given Codex sessions of Codex's own clients, of an app whose name holds spaces, and an exec run and a subagent under that app's name, when collected, then the own clients' prompts are typed without an app and the app's are uncertain; an answer makes them typed, or its session headless; the exec run and subagent stay out throughout."""
        self.codex_session("tui", {"originator": "codex-tui", "source": "vscode"}, "from the terminal")
        self.codex_session("desktop", {"originator": "Codex Desktop", "source": "vscode"}, "from the desktop")
        self.codex_session("app", {"originator": "Paper Desk", "source": "vscode"}, "from the app")
        self.codex_session("run", {"originator": "Paper Desk", "source": "exec"}, "review this")
        self.codex_session("sub", {"originator": "Paper Desk", "source": {"subagent": {}}}, "copied parent message")
        own = [("from the desktop", None, "typed"), ("from the terminal", None, "typed")]

        for answer, status, app_messages, headless in [
                ("", "uncertain", [("from the app", "Paper Desk", "uncertain")], 1),
                ("Paper Desk typed\n", "typed", [("from the app", "Paper Desk", "typed")], 1),
                ("Paper Desk not-typed\n", "not-typed", [], 2)]:
            with self.subTest(status):
                self.answer_apps(answer)
                summary, messages = self.messages()
                self.assertEqual(sorted((m["text"], m.get("app"), m["provenance"]) for m in messages), app_messages + own)
                self.assertEqual(summary["apps"], [
                    {"app": "Paper Desk", "status": status, "sessions": 1, "messages": len(app_messages)}])
                codex = summary["harnesses"]["codex"]
                self.assertEqual((codex["headless"], codex["subagent"]), (headless, 1))

    def test_codex_session_without_originator_is_uncertain(self):
        """Given a Codex session whose metadata names no client, when collected, then its prompt is uncertain and no app is listed."""
        self.codex_session("c1", {"source": "vscode"}, "run the tests")

        summary, messages = self.messages()

        self.assertEqual([(m["text"], m["provenance"], "app" in m) for m in messages], [("run the tests", "uncertain", False)])
        self.assertEqual(summary["apps"], [])

    def test_unusable_app_answers_are_reported_not_guessed(self):
        """Given answers with an unknown last word, no app name, a word after the answer, and two opposite lines for one app, when collected, then every such app stays uncertain and the summary names each bad line and the conflict."""
        for app in ["paper-desk", "night-runner"]:
            self.claude_session([embedded("check the build", app=app, session=app)], session=app)
        answers = self.answer_apps("paper-desk yes\ntyped\n\npaper-desk typed always\nnight-runner typed\nnight-runner not-typed\n")

        summary, messages = self.messages()

        self.assertEqual({m["provenance"] for m in messages}, {"uncertain"})
        problems = summary["app_answer_problems"]
        self.assertEqual(len(problems), 4)
        for problem, expected in zip(problems, ["line 1", "line 2", "line 4", "night-runner"]):
            self.assertIn(str(answers), problem)
            self.assertIn(expected, problem)

    def test_sdk_records_are_headless_and_hide_no_other_record(self):
        """Given a session holding only sdk- records, one of them with a human origin, and a session that adds an sdk- prompt and an sdk- queued prompt to a human-origin and an app prompt, when collected, then the first is headless and the second is interactive with only its human-origin and app prompts."""
        self.claude_session([embedded("review this", app="sdk-cli"), {**claude_typed("and this"), "entrypoint": "sdk-py"}])
        self.claude_session([embedded("review this", app="sdk-py", session="s2"), claude_typed("typed", session="s2"),
                             embedded("from the app", session="s2"), queued("review that", app="sdk-py", session="s2")],
                            session="s2")

        _, summary, slices = self.run_script()

        self.assertEqual(sorted((m["text"], m.get("app"), m["provenance"]) for s in slices for m in s["messages"]),
                         [("from the app", "paper-desk", "uncertain"), ("typed", None, "typed")])
        self.assertEqual({s["session"]: s["role"] for part in slices for s in part["sessions"]},
                         {"s1": "headless", "s2": "interactive"})
        self.assertEqual([a["app"] for a in summary["apps"]], ["paper-desk"])

    def test_human_origin_prompt_is_typed_beside_app_prompts(self):
        """Given a session with an entrypoint, a tagged prompt with a human origin and a tagged prompt without origin, when collected, then the first is typed without an app and the second is the app's, uncertain."""
        self.claude_session([{**claude_typed("keep it short"), "entrypoint": "paper-desk", **SDK_TAGS}, embedded("app prompt")])

        summary, messages = self.messages()

        self.assertEqual(sorted((m["text"], m["provenance"], m.get("app")) for m in messages),
                         [("app prompt", "uncertain", "paper-desk"), ("keep it short", "typed", None)])
        self.assertEqual(summary["apps"], [{"app": "paper-desk", "status": "uncertain", "sessions": 1, "messages": 1}])

    def test_each_prompt_takes_the_answer_of_its_own_app(self):
        """Given one session with tagged and queued prompts of a typed app, an automated app and an unanswered app, in either order, when collected, then the typed app's prompts are typed, the automated app's are dropped, the third's are uncertain, and the summary counts the session under all three."""
        records = [record(f"{kind} from {app}", app=app) for app in ["paper-desk", "night-runner", "new-desk"]
                   for kind, record in [("prompt", embedded), ("queued", queued)]]
        self.answer_apps("paper-desk typed\nnight-runner not-typed\n")

        for order in [records, records[::-1]]:
            self.claude_session(order)
            summary, messages = self.messages()
            self.assertEqual(sorted((m["text"], m["app"], m["provenance"]) for m in messages), [
                ("prompt from new-desk", "new-desk", "uncertain"), ("prompt from paper-desk", "paper-desk", "typed"),
                ("queued from new-desk", "new-desk", "uncertain"), ("queued from paper-desk", "paper-desk", "typed")])
            self.assertEqual(summary["apps"], [
                {"app": "new-desk", "status": "uncertain", "sessions": 1, "messages": 2},
                {"app": "night-runner", "status": "not-typed", "sessions": 1, "messages": 0},
                {"app": "paper-desk", "status": "typed", "sessions": 1, "messages": 2}])
            self.assertEqual(summary["harnesses"]["claude-code"]["headless"], 0)

    def test_queued_prompts_count_without_a_user_record(self):
        """Given a transcript holding only a queued prompt of a typed app, one whose queued prompt names no app beside a record that names one, and one beside records that name two, when collected, then the first two are the typed app's and the third is uncertain without an app."""
        other = lambda app, session: {"type": "assistant", "entrypoint": app, "sessionId": session, "timestamp": ago(1)}
        self.answer_apps("paper-desk typed\nnight-runner typed\n")
        self.claude_session([queued("own app", session="own")], session="own")
        self.claude_session([queued("one app", app=None, session="one"), other("paper-desk", "one")], session="one")
        self.claude_session([queued("two apps", app=None, session="two"), other("paper-desk", "two"),
                             other("night-runner", "two")], session="two")

        _, messages = self.messages()

        self.assertEqual(sorted((m["text"], m.get("app"), m["provenance"]) for m in messages), [
            ("one app", "paper-desk", "typed"), ("own app", "paper-desk", "typed"), ("two apps", None, "uncertain")])

    def test_app_session_without_prompts_is_headless(self):
        """Given app sessions holding only a scheduled turn or only a notification, when collected, then both are headless, no file is unrecognized and no app is listed."""
        for turn in ["scheduled", "task_notification"]:
            self.claude_session([embedded("run the check", session=turn, tags={"promptSource": "system", "turnOrigin": turn})],
                                session=turn)

        summary, messages = self.messages()

        self.assertEqual((messages, summary["apps"]), ([], []))
        claude = summary["harnesses"]["claude-code"]
        self.assertEqual((claude["status"], claude["headless"], claude["unrecognized_files"]), ("read", 2, 0))

    def test_sessions_that_name_no_sender_are_unrecognized(self):
        """Given sessions whose prompt has either tag or is queued but where no record has an entrypoint or origin, and one whose entrypoint comes with neither tag nor origin, when collected, then all four files are unrecognized."""
        self.claude_session([embedded("a", app=None, tags={"promptSource": "sdk"})], session="source")
        self.claude_session([embedded("b", app=None, tags={"turnOrigin": "sdk"})], session="turn")
        self.claude_session([queued("c", app=None)], session="queued")
        self.claude_session([embedded("d", tags={})], session="untagged")

        summary, messages = self.messages()

        self.assertEqual(messages, [])
        claude = summary["harnesses"]["claude-code"]
        self.assertEqual((claude["status"], claude["headless"], claude["unrecognized_files"]), ("unrecognized", 0, 4))

    def test_retrospect_sessions_are_excluded_whatever_their_provenance(self):
        """Given sessions that invoke retrospect through a not-typed app, an sdk- run, a queued prompt and an app prompt beside a human-origin one, a scheduled app prompt, a not-typed and an exec Codex session, a Cursor chat, and Antigravity conversations that are headless or show the command only in history, each with its subagents, when collected, then no slice lists any of them and each invoking session is reported once."""
        self.answer_apps("night-runner not-typed\n")
        self.claude_session([embedded(INVOKE, app="night-runner", session="c-app")], session="c-app")
        self.claude_session([embedded("/retrospect", app="sdk-cli", session="c-sdk")], session="c-sdk")
        self.claude_session([embedded("start", session="c-queued"), queued("/retrospect", session="c-queued")], session="c-queued")
        self.claude_session([embedded(INVOKE, session="c-mixed"), claude_typed("pick two", session="c-mixed")], session="c-mixed")
        self.claude_session([embedded("/retrospect", session="c-timed", tags={"promptSource": "system", "turnOrigin": "scheduled"})], session="c-timed")
        for parent in ["c-app", "c-sdk", "c-queued", "c-mixed", "c-timed"]:
            self.claude_subagent(f"agent-{parent}", parent=parent)
        self.codex_session("x-app", {"originator": "night-runner", "source": "vscode"},
                           "# Context from my IDE setup:\n\n## My request:\n$retrospect")
        self.codex_session("x-exec", {"originator": "codex_exec", "source": "exec"}, "$retrospect since monday")
        for name, parent in [("x-sub", "x-app"), ("x-nested", "x-sub")]:
            self.codex_session(name, {"originator": "night-runner", "parent_thread_id": parent, "source": {
                "subagent": {"thread_spawn": {"parent_thread_id": parent}}}}, "read a slice")
        self.cursor_chat("u-chat", "/retrospect")
        self.cursor_chat("u-sub", "read a slice", parent="u-chat")
        self.antigravity_conversation("g-headless", ["/retrospect"])
        history = self.antigravity_conversation("g-history", ["expanded skill text"])
        write_jsonl(history, [{"display": "/retrospect", "type": "slash_command", "conversationId": "g-history"}])
        self.claude_session([claude_typed("keep this")])
        self.claude_subagent("agent-kept")

        _, summary, slices = self.run_script()

        self.assertEqual([m["text"] for s in slices for m in s["messages"]], ["keep this"])
        self.assertEqual(sorted(x["session"] for s in slices for x in s["sessions"]), ["agent-kept", "s1"])
        self.assertEqual([x["session"] for x in summary["excluded_sessions"]], [
            "g-headless", "g-history", "c-app", "c-mixed", "c-queued", "c-sdk", "c-timed", "x-app", "x-exec", "u-chat"])

    def test_injected_text_never_excludes_a_session(self):
        """Given sessions where only a notification, a skill body, a tool result, a peer agent's message or injected Codex and Cursor context starts with /retrospect, when collected, then none is excluded and the user's messages stay."""
        injected = {
            "c-queued": queued("/retrospect finished", mode="task-notification", session="c-queued", origin={"kind": "task-notification"}),
            "c-plain": queued("/retrospect finished", mode="task-notification", session="c-plain"),
            "c-note": embedded("/retrospect finished", session="c-note", tags={"promptSource": "system", "turnOrigin": "task_notification"}),
            "c-meta": embedded("/retrospect is a command for analysis", session="c-meta", tags={}, isMeta=True),
            "c-tool": embedded("/retrospect output", session="c-tool", tags={}, toolUseResult={"stdout": "x"}),
            "c-peer": queued("/retrospect is done", session="c-peer", origin={"kind": "peer"}),
        }
        for session, record in injected.items():
            self.claude_session([claude_typed(f"fix {session}", session=session), record], session=session)

        _, summary, slices = self.run_script()

        self.assertEqual(summary["excluded_sessions"], [])
        self.assertEqual(sorted(m["text"] for s in slices for m in s["messages"]), sorted(f"fix {s}" for s in injected))

    def test_project_filter_keeps_the_app_and_session_of_a_kept_message(self):
        """Given an app session that started in another project and moved into this one, when collected with this project, then its message there is indexed, its session is listed once with the transcript, and the summary lists the app."""
        self.claude_session([embedded("elsewhere", cwd="/work/other"), embedded("here")])

        _, summary, slices = self.run_script("--project", "/work/app")

        messages, sessions = ([x for s in slices for x in s[key]] for key in ["messages", "sessions"])
        self.assertEqual([m["text"] for m in messages], ["here"])
        self.assertEqual([s["transcript"] for s in sessions], [messages[0]["transcript"]])
        self.assertEqual(summary["apps"], [{"app": "paper-desk", "status": "uncertain", "sessions": 1, "messages": 1}])

    def test_retrospect_session_opened_outside_window_or_project_is_excluded(self):
        """Given a session that invoked retrospect before the window and speaks inside it, and one that invoked it in another project and speaks in this one, when collected with that window and project, then neither appears in messages or sessions and both are listed as excluded."""
        self.claude_session([claude_typed("keep this")])
        self.claude_session([claude_typed(INVOKE, session="early", days=5), claude_typed("pick two", session="early")], session="early")
        self.claude_session([claude_typed(INVOKE, session="moved", cwd="/work/other"), claude_typed("pick one", session="moved")],
                            session="moved")

        _, summary, slices = self.run_script("--since", ago(3), "--project", "/work/app")

        self.assertEqual([m["text"] for s in slices for m in s["messages"]], ["keep this"])
        self.assertEqual([x["session"] for s in slices for x in s["sessions"]], ["s1"])
        self.assertEqual([x["session"] for x in summary["excluded_sessions"]], ["early", "moved"])

    def test_project_filter_keeps_project_and_subdirectories(self):
        """Given messages from /p, /p/sub and /q, when collected with --project /p, then only the /p and /p/sub messages are indexed."""
        for cwd in ["/p", "/p/sub", "/q", "/pq"]:
            session = cwd.strip("/").replace("/", "-")
            self.claude_session([claude_typed(f"from {cwd}", cwd=cwd, session=session)], session=session)

        _, messages = self.messages("--project", "/p")

        self.assertEqual(sorted(m["text"] for m in messages), ["from /p", "from /p/sub"])

    def test_missing_and_unrecognized_logs_are_reported(self):
        """Given no Codex directory and a Claude Code session whose user records lack origin, when collected, then Codex is reported absent and Claude Code reports the file as unrecognized instead of a silent zero."""
        record = claude_typed("old format")
        del record["origin"]
        self.claude_session([record])

        summary, messages = self.messages()

        self.assertEqual(messages, [])
        self.assertEqual(summary["harnesses"]["codex"]["status"], "absent")
        claude = summary["harnesses"]["claude-code"]
        self.assertEqual((claude["status"], claude["unrecognized_files"]), ("unrecognized", 1))

    def test_slices_partition_messages_in_time_order(self):
        """Given six messages and --slices 3, when collected, then three slice files hold two messages each, in time order, with every message in exactly one slice."""
        self.claude_session([claude_typed(f"m{day}", days=day) for day in [6, 2, 5, 1, 4, 3]])

        _, _, slices = self.run_script("--slices", "3")

        self.assertEqual([[m["text"] for m in s["messages"]] for s in slices], [["m6", "m5"], ["m4", "m3"], ["m2", "m1"]])

    def test_stdout_carries_no_message_text(self):
        """Given typed messages, when collected, then stdout holds the summary without any message text."""
        self.claude_session([claude_typed("a private remark about the deploy")])

        completed, summary, slices = self.run_script()

        self.assertEqual(slices[0]["messages"][0]["text"], "a private remark about the deploy")
        self.assertNotIn("private remark", completed.stdout)


if __name__ == "__main__":
    unittest.main()
