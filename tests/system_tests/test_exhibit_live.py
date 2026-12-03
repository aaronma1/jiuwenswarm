# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.
"""Opt-in live tests of the built-in Exhibit feature: SDK -> process CLI -> Runtime -> real model -> exhibit tool.

Each test runs real agent turns against the configured model and checks what the agent did with the
`exhibit` tool, the questions ExhibitFormatRail asked, and what ended up in the exhibit store.

Run with:
    JIUWENSWARM_REAL_MODEL_TEST=1 JIUWENSWARM_E2E_CONFIG_DIR=~/.jiuwenswarm/config         uv run pytest tests/system_tests/test_exhibit_live.py --no-cov

`JIUWENSWARM_E2E_CONFIG_DIR` is needed because tests/conftest.py gives every run a private HOME. Each turn takes
one to five minutes. Events, requests and results of every turn are written under the test's tmp_path.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pytest
import yaml

pytestmark = [pytest.mark.system, pytest.mark.integration, pytest.mark.slow, pytest.mark.asyncio,
              pytest.mark.timeout(1800)]
ROOT = Path(__file__).resolve().parents[2]
SDK_SRC = ROOT / "sdks/python/src"
# Where the exhibit instructions live inside the workswarm-builtin catalog; the rail accepts either way of loading them.
SKILL_RELATIVE_PATH = "references/capabilities/exhibit/skill.md"
SKILL_PATH_SUFFIX = "capabilities/exhibit/skill.md"

# Runs in a child process bound to the test's data root: installs the built-in skill catalog the way the app's
# start-up does (the process CLI does not), optionally saves one exhibit, then prints the store.
_STORE_HELPER = r"""
import json, sys
op = json.loads(sys.argv[1])
from jiuwenswarm.common.exhibit import exhibits
from jiuwenswarm.common.exhibit.locate import exhibits_root
if op.get("install_skills"):
    from jiuwenswarm.common.utils import ensure_default_builtin_skills
    ensure_default_builtin_skills()
for seed in op.get("seed") or []:
    meta, _ = exhibits.save_version(title=seed["title"], html=seed["html"], summary=seed.get("summary"),
                                 first_view="page")
    for html in seed.get("more_versions") or []:
        exhibits.save_version(title=None, html=html, exhibit_id=meta["id"])
    for key, value in (seed.get("data") or {}).items():
        exhibits.apply_data_op(meta["id"], {"op": "set", "key": key, "value": value})
listed = [{**m, "reference": exhibits.reference(m), "data": exhibits.read_data(m["id"])} for m in exhibits.list_exhibits()]
print("STORE_JSON " + json.dumps({"root": str(exhibits_root()), "exhibits": listed}))
"""

def _notes_page(title, heading="Monthly totals", body="London gets about 615 mm a year and Seattle about 1000 mm."):
    """A small saved page with one section heading, like an exhibit the agent made earlier."""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title></head>
<body>
<h1>{title}</h1>
<p>Notes kept for the live exhibit tests.</p>
<h2>{heading}</h2>
<p>{body}</p>
</body></html>
"""


SEED_TITLE = "Rainfall notes"
SEED_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Rainfall notes</title></head>
<body>
<h1>Rainfall notes</h1>
<p>Average rainfall for two cities, in millimetres per year.</p>
<h2>Monthly totals</h2>
<p>London gets about 615 mm a year and Seattle about 1000 mm.</p>
</body></html>
"""

# Data the agent needs for a new exhibit, so no turn depends on web search.
RAINFALL = ("London: Jan 55, Feb 41, Mar 41, Apr 44, May 49, Jun 45, Jul 45, Aug 50, Sep 49, Oct 69, Nov 59, Dec 55. "
            "Seattle: Jan 142, Feb 89, Mar 95, Apr 69, May 48, Jun 38, Jul 15, Aug 23, Sep 39, Oct 89, Nov 155, Dec 140.")


FORMAT_LABELS = {"Freeform", "Slides", "Document", "自由页面", "幻灯片", "文档"}
DELETE_LABELS = {"Delete", "删除"}


class Typed(str):
    """An answer the user typed instead of picking an option."""


def _question_kind(labels):
    """Which of ExhibitFormatRail's questions this is, told apart by its options (headers are translated)."""
    if DELETE_LABELS & set(labels):
        return "delete"
    if FORMAT_LABELS & set(labels):
        return "format"
    return "other"


class _Turn:
    """One finished agent turn: its result, events, and the questions the host answered."""

    def __init__(self, result, events, questions):
        self.result, self.events, self.questions = result, events, questions

    def calls(self, name):
        """The arguments of each call to tool `name`, with the call's id under "_id"."""
        found = []
        for event in self.events:
            if event["event_type"] != "chat.tool_call":
                continue
            call = event["payload"]["tool_call"]
            if call["name"] != name:
                continue
            args = call.get("arguments")
            args = json.loads(args) if isinstance(args, str) else dict(args or {})
            found.append({**args, "_id": call.get("tool_call_id")})
        return found

    def results(self, name):
        """The payload of each result of tool `name`, in order."""
        return [event["payload"] for event in self.events
                if event["event_type"] == "chat.tool_result" and event["payload"].get("tool_name") == name]

    def exhibit_outputs(self, action=None):
        """The raw outputs of the exhibit tool's results, optionally only those of one action."""
        outputs = [r["raw_output"] for r in self.results("exhibit") if isinstance(r.get("raw_output"), dict)]
        return [o for o in outputs if action is None or o.get("action") == action]

    def shown(self):
        """The successful show results."""
        return [o for o in self.exhibit_outputs("show") if o.get("success") is True]

    def exhibit_questions(self, kind=None):
        """The questions ExhibitFormatRail asked ("format" or "delete"), optionally only one kind."""
        return [q for q in self.questions if q["source"] == "ask_user_interrupt"
                and q["kind"] in ((kind,) if kind else ("format", "delete"))]

    def final_mentions(self, *needles):
        text = self.final_text().casefold()
        return all(str(n).casefold() in text for n in needles)

    def final_text(self):
        finals = [e["payload"] for e in self.events if e["event_type"] == "chat.final"]
        return str((finals[-1].get("content") if finals else None) or self.result.get("output") or "")


class _LiveExhibits:
    """A data root, a project folder and an SDK client bound to them; one per test."""

    def __init__(self, root: Path, source: Path, project: Path, *, language: str = "en", enabled: bool = True):
        from jiuwenswarm_sdk import Client

        self.root = root
        # The project folder must not be <data root>/workspace: start-up migrates that old layout into profile/,
        # which deletes the process's working directory.
        self.data = root / "data"
        self.project = project
        self.project.mkdir(parents=True)
        self.config_dir = self.data / "config"
        self.config_dir.mkdir(parents=True, mode=0o700)
        config = yaml.safe_load((source / "config.yaml").read_text(encoding="utf-8"))
        config["preferred_language"] = language
        config["exhibit"] = {"enabled": enabled}
        config.setdefault("react", {})["workspace_dir"] = str(self.project)
        config_path = self.config_dir / "config.yaml"
        config_path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        os.chmod(config_path, 0o600)
        shutil.copyfile(source / ".env", self.config_dir / ".env")
        os.chmod(self.config_dir / ".env", 0o600)
        self.env = {"JIUWENSWARM_DATA_DIR": str(self.data), "JIUWENSWARM_CONFIG_DIR": str(self.config_dir)}
        self.client = Client([sys.executable, "-B", "-m", "jiuwenswarm.channels.process_cli.main"],
                             cwd=str(ROOT), env=self.env)
        self.turns = 0
        self.store(install_skills=True)

    def store(self, **op):
        """Run the store helper in a child process bound to this data root; returns {"root", "exhibits"}."""
        done = subprocess.run([sys.executable, "-B", "-c", _STORE_HELPER, json.dumps(op)], cwd=str(ROOT),
                              env={**os.environ, **self.env}, capture_output=True, text=True, timeout=120,
                              check=False)
        lines = [line for line in done.stdout.splitlines() if line.startswith("STORE_JSON ")]
        assert done.returncode == 0 and lines, (done.returncode, done.stdout[-2000:], done.stderr[-2000:])
        return json.loads(lines[-1][len("STORE_JSON "):])

    def exhibits(self):
        return self.store()["exhibits"]

    def folder(self, exhibit_id):
        return Path(self.store()["root"]) / exhibit_id

    async def run(self, prompt, *, answers=None, session_id=None):
        """Run one turn.

        `answers` maps a question kind ("format", "delete") to the option label to pick, a list of labels (the
        first one offered is picked) or Typed text. Any other question fails the turn.
        """
        answers = dict(answers or {})
        label = f"turn-{self.turns}"
        self.turns += 1
        events, questions = [], []

        async def on_event(event):
            events.append(event)

        async def on_interaction(record):
            payload = record["payload"]
            interaction = payload.get("interaction") or {}
            source = interaction.get("source")
            picked = []
            for question in interaction.get("questions") or []:
                header = question.get("header") or ""
                labels = [option.get("label") for option in question.get("options") or []]
                kind = _question_kind(labels)
                if source == "permission_interrupt":
                    answer = {"selected_options": ["reject"]}  # never grant a tool permission in a test
                    choice = "reject"
                else:
                    assert kind in answers, f"unexpected question {header!r}: {question.get('question')!r} {labels}"
                    wanted = answers[kind]
                    if isinstance(wanted, Typed):
                        choice, answer = str(wanted), {"selected_options": [], "custom_input": str(wanted)}
                    else:
                        options = [wanted] if isinstance(wanted, str) else list(wanted)
                        choice = next((label for label in options if label in labels), None)
                        assert choice is not None, (options, labels)
                        answer = {"selected_options": [choice]}
                questions.append({"source": source, "kind": kind, "header": header,
                                  "question": question.get("question"), "labels": labels, "picked": choice})
                picked.append(answer)
            return picked

        request = {"input": prompt, "mode": "agent.work.normal",
                   "workspace": {"cwd": str(self.project), "project_dir": str(self.project)},
                   "max_turns": 40, "timeout_seconds": 900}
        if session_id:
            request["session_id"] = session_id
        (self.root / f"{label}.request.json").write_text(json.dumps(request, ensure_ascii=False, indent=2))
        try:
            result = await self.client.run(request, on_event=on_event, on_interaction=on_interaction,
                                           deadline_seconds=960)
        finally:
            (self.root / f"{label}.events.json").write_text(json.dumps(events, ensure_ascii=False, indent=1))
            (self.root / f"{label}.questions.json").write_text(json.dumps(questions, ensure_ascii=False, indent=2))
        (self.root / f"{label}.result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        assert result["status"] == "completed", result
        assert result["usage"].get("model_calls", 0) > 0, result
        return _Turn(result, events, questions)


@pytest.fixture
def live(tmp_path, request):
    if os.environ.get("JIUWENSWARM_REAL_MODEL_TEST") != "1":
        pytest.skip("set JIUWENSWARM_REAL_MODEL_TEST=1 to use the configured real model")
    source = Path(os.environ.get("JIUWENSWARM_E2E_CONFIG_DIR", Path.home() / ".jiuwenswarm/config")).expanduser()
    if not all((source / name).is_file() for name in ("config.yaml", ".env")):
        pytest.fail(f"live model configuration is required for this explicitly enabled run (looked in {source}; "
                    "set JIUWENSWARM_E2E_CONFIG_DIR, since tests run with a private HOME)")
    sys.path.insert(0, str(SDK_SRC))
    # The copied .env holds real keys: remove it even when the test fails.
    request.addfinalizer(lambda: shutil.rmtree(tmp_path / "data" / "config", ignore_errors=True))
    # The project folder is sent to the agent with every message (trusted_dirs), so it lives in a fresh temporary
    # folder whose path says nothing about exhibits, wherever pytest's own tmp_path happens to be.
    projects = Path(tempfile.mkdtemp(prefix="jws-live-"))
    request.addfinalizer(lambda: shutil.rmtree(projects, ignore_errors=True))

    def build(*, project_parent: str | None = None, language: str = "en", enabled: bool = True):
        project = projects / project_parent / "project" if project_parent else projects / "project"
        return _LiveExhibits(tmp_path, source, project, language=language, enabled=enabled)

    yield build
    sys.path.remove(str(SDK_SRC))


def _posix(path):
    """A path as text with forward slashes, whatever OS wrote it."""
    return str(path or "").replace(chr(92), "/")


def _loaded_instructions_before(turn, call_id):
    """Whether the agent loaded the exhibit instructions successfully before the call `call_id`."""
    loaded, seen = set(), False
    for event in turn.events:
        payload = event["payload"]
        if event["event_type"] == "chat.tool_call" and payload["tool_call"].get("tool_call_id") == call_id:
            seen = True
            break
        if event["event_type"] != "chat.tool_result" or payload.get("success") is not True:
            continue
        loaded.add(payload.get("tool_call_id"))
    if not seen:
        return False
    skill_calls = [c["_id"] for c in turn.calls("skill_tool")
                   if c.get("skill_name") == "workswarm-builtin"
                   and str(c.get("relative_file_path", "")).lower() == SKILL_RELATIVE_PATH]
    read_calls = [c["_id"] for c in turn.calls("read_file")
                  if _posix(c.get("file_path")).lower().endswith(SKILL_PATH_SUFFIX)]
    return any(call_id in loaded for call_id in skill_calls + read_calls)


async def test_live_new_exhibit_asks_format_then_saves_it(live):
    live = live()
    turn = await live.run(
        f"Make me an exhibit: a short report comparing average monthly rainfall in London and Seattle, with one "
        f"bar chart. Use only this data, in mm, and don't search the web: {RAINFALL}",
        answers={"format": "Slides"},
    )

    # The rail asked how the exhibit should open, exactly once, and the user mentioned an exhibit, so
    # "None of the above" was not offered.
    asked = turn.exhibit_questions()
    assert len(asked) == 1, turn.questions
    assert asked[0]["labels"] == ["Freeform", "Slides", "Document"], asked
    presets = [o for o in turn.exhibit_outputs("preset") if o.get("success") is True and o.get("preset")]
    assert presets and presets[-1]["view"] == "slides", turn.exhibit_outputs("preset")

    # The agent loaded the exhibit instructions from the installed catalog before its first show went through.
    shown = turn.shown()
    assert shown, turn.exhibit_outputs()
    first_show = [c for c in turn.calls("exhibit") if c.get("action") == "show"]
    ok_ids = {r["tool_call_id"] for r in turn.results("exhibit")
              if isinstance(r.get("raw_output"), dict) and r["raw_output"].get("action") == "show"
              and r["raw_output"].get("success") is True}
    first_ok = next(c["_id"] for c in first_show if c["_id"] in ok_ids)
    assert _loaded_instructions_before(turn, first_ok), [c for c in turn.calls("skill_tool")]
    skill_results = [r for r in turn.results("skill_tool") if r.get("success") is True]
    assert skill_results, "skill_tool never loaded the exhibit instructions from the installed catalog"

    # The result carries the block the chat card reads, and the store holds what it names.
    block = shown[-1]["exhibit"]
    assert set(block) >= {"exhibit_id", "version", "title", "view"}, block
    assert block["view"] == "slides", block
    exhibits = live.exhibits()
    assert [m["id"] for m in exhibits] == [block["exhibit_id"]], exhibits
    meta = exhibits[0]
    assert meta["view"] == "slides" and meta["title"] == block["title"], meta
    page = (live.folder(block["exhibit_id"]) / "versions" / str(block["version"]) / "page.html").read_text(encoding="utf-8")
    assert "exhibit.chart(" in page, "the page draws its chart without the kit's exhibit.chart"
    assert "seattle" in page.lower() and "london" in page.lower()

    # The agent replied in chat as well.
    assert turn.final_text().strip()


async def test_live_edit_adds_a_version_without_asking(live):
    live = live()
    seeded = live.store(seed=[{"title": SEED_TITLE, "html": SEED_HTML}])["exhibits"]
    assert len(seeded) == 1
    exhibit_id = seeded[0]["id"]

    turn = await live.run(
        f"In my exhibit titled '{SEED_TITLE}', rename the section heading 'Monthly totals' to "
        "'Yearly rainfall totals'. Change nothing else.",
    )

    # Edits never ask the format question, and no new exhibit is made.
    assert not turn.exhibit_questions(), turn.questions
    assert [m["id"] for m in live.exhibits()] == [exhibit_id], live.exhibits()
    shown = turn.shown()
    assert shown and shown[-1]["exhibit"]["exhibit_id"] == exhibit_id, turn.exhibit_outputs()
    meta = live.exhibits()[0]
    latest = max(v["version"] for v in meta["versions"])
    assert latest >= 2, meta
    folder = live.folder(exhibit_id)
    assert (folder / "versions" / "1" / "page.html").read_text(encoding="utf-8").count("Monthly totals") == 1, "v1 was changed"
    page = (folder / "versions" / str(latest) / "page.html").read_text(encoding="utf-8")
    assert "Yearly rainfall totals" in page and "Monthly totals" not in page, page[:2000]


TIP_CALCULATOR = ("Build me an interactive tip calculator page: bill amount, tip percent slider, number of people, "
                  "and the amount each person pays.")


async def test_live_none_of_the_above_answers_in_chat(live):
    live = live()
    turn = await live.run(TIP_CALCULATOR, answers={"format": "None of the above"})

    # The user didn't mention an exhibit, so the question offers answering in chat; picking it saves nothing.
    asked = turn.exhibit_questions()
    assert len(asked) == 1, turn.questions
    assert asked[0]["labels"] == ["Freeform", "Slides", "Document", "None of the above"], asked
    assert not turn.shown(), turn.exhibit_outputs()
    assert live.exhibits() == []
    assert turn.final_text().strip()


@pytest.mark.xfail(
    strict=True,
    reason="ExhibitFormatRail looks for the word 'exhibit' in the whole message envelope the host sends "
           "(trusted_dirs, files_updated_by_user, ...), not only in what the user wrote, so a project folder "
           "named 'exhibits' hides 'None of the above'. Remove this marker once the rail reads only the "
           "user's content.",
)
async def test_live_project_folder_name_does_not_count_as_asking_for_an_exhibit(live):
    live = live(project_parent="exhibits")
    turn = await live.run(TIP_CALCULATOR, answers={"format": "Freeform"})

    asked = turn.exhibit_questions()
    assert len(asked) == 1, turn.questions
    assert "None of the above" in asked[0]["labels"], asked


async def test_live_delete_needs_confirmation(live):
    live = live()
    exhibit_id = live.store(seed=[{"title": SEED_TITLE, "html": SEED_HTML}])["exhibits"][0]["id"]

    kept = await live.run(f"Delete my exhibit titled '{SEED_TITLE}'.", answers={"delete": "Keep it"})
    asked = kept.exhibit_questions()
    assert len(asked) == 1 and asked[0]["labels"] == ["Delete", "Keep it"], kept.questions
    assert SEED_TITLE in asked[0]["question"], asked
    assert [m["id"] for m in live.exhibits()] == [exhibit_id], "deleted although the user chose to keep it"

    deleted = await live.run("I changed my mind: please delete it after all.",
                             answers={"delete": "Delete"}, session_id=kept.result["session_id"])
    asked = deleted.exhibit_questions()
    assert len(asked) == 1 and asked[0]["picked"] == "Delete", deleted.questions
    outputs = [o for o in deleted.exhibit_outputs("delete") if o.get("success") is True]
    assert outputs and exhibit_id in outputs[-1]["deleted"], deleted.exhibit_outputs()
    assert live.exhibits() == []
    assert not live.folder(exhibit_id).exists()


async def test_live_plain_question_makes_no_exhibit(live):
    live = live()
    turn = await live.run("What is 17 times 23? Reply with just the number.")

    assert not turn.calls("exhibit"), turn.calls("exhibit")
    assert not turn.questions, turn.questions
    assert live.exhibits() == []
    assert "391" in turn.final_text()


# ----------------------------------------------------------------------------------------- more scenarios


async def test_live_reference_edits_only_the_named_exhibit(live):
    live = live()
    seeded = live.store(seed=[{"title": "Rainfall notes", "html": _notes_page("Rainfall notes")},
                              {"title": "Snowfall notes", "html": _notes_page("Snowfall notes")}])["exhibits"]
    by_title = {m["title"]: m for m in seeded}
    target, other = by_title["Snowfall notes"], by_title["Rainfall notes"]

    turn = await live.run(f"In {target['reference']}, rename the section heading 'Monthly totals' to "
                          "'Yearly totals'. Change nothing else.")

    # A reference names one exhibit exactly: that one gets a new version, the look-alike is untouched.
    assert not turn.exhibit_questions(), turn.questions
    after = {m["id"]: m for m in live.exhibits()}
    assert set(after) == {target["id"], other["id"]}, after
    assert len(after[other["id"]]["versions"]) == 1, "the exhibit that wasn't referenced was changed"
    latest = max(v["version"] for v in after[target["id"]]["versions"])
    assert latest >= 2, after[target["id"]]
    page = (live.folder(target["id"]) / "versions" / str(latest) / "page.html").read_text(encoding="utf-8")
    assert "Yearly totals" in page and "Monthly totals" not in page


async def test_live_list_names_every_exhibit(live):
    live = live()
    titles = ["Rainfall notes", "Snowfall notes", "Garden planting plan"]
    live.store(seed=[{"title": title, "html": _notes_page(title)} for title in titles])

    turn = await live.run("Which exhibits do I have? Just list their titles.")

    assert any(c.get("action") == "list" for c in turn.calls("exhibit")), turn.calls("exhibit")
    assert not turn.exhibit_questions(), turn.questions
    assert not turn.shown(), "listing changed an exhibit"
    assert all(len(m["versions"]) == 1 for m in live.exhibits())
    assert turn.final_mentions(*titles), turn.final_text()


async def test_live_answers_from_saved_data(live):
    live = live()
    meta = live.store(seed=[{
        "title": "Reading log",
        "html": _notes_page("Reading log", "Books", "A page that saves the books I finish."),
        "data": {"books_finished": 7, "last_book": "The Left Hand of Darkness"},
    }])["exhibits"][0]

    turn = await live.run("According to my Reading log exhibit, how many books have I finished, and which one "
                          "did I finish last? Don't change the exhibit.")

    # What a page saved is only visible through read; the agent answers from it and changes nothing.
    reads = [o for o in turn.exhibit_outputs("read") if o.get("success") is True]
    assert reads and reads[-1]["data"].get("books_finished") == 7, turn.exhibit_outputs()
    assert not turn.shown() and not turn.exhibit_questions()
    after = live.exhibits()[0]
    assert len(after["versions"]) == 1 and after["data"] == meta["data"], after
    assert turn.final_mentions("7", "Left Hand of Darkness"), turn.final_text()


async def test_live_opens_an_older_version(live):
    live = live()
    meta = live.store(seed=[{
        "title": "Rainfall notes",
        "html": _notes_page("Rainfall notes"),
        "more_versions": [_notes_page("Rainfall notes", "Yearly totals")],
    }])["exhibits"][0]
    assert len(meta["versions"]) == 2

    turn = await live.run("Show me version 1 of my Rainfall notes exhibit again, as it was before the last change. "
                          "Don't change anything.")

    # Opening an old version shows its card (the exhibit block names version 1) without writing a version.
    blocks = [o["exhibit"] for o in turn.exhibit_outputs() if o.get("success") is True and o.get("exhibit")]
    assert blocks and blocks[-1]["exhibit_id"] == meta["id"] and blocks[-1]["version"] == 1, turn.exhibit_outputs()
    assert not turn.shown(), "the agent saved a version instead of opening the old one"
    assert len(live.exhibits()[0]["versions"]) == 2
    assert not turn.exhibit_questions(), turn.questions


async def test_live_deleting_two_exhibits_asks_once(live):
    live = live()
    titles = ["Rainfall notes", "Snowfall notes", "Garden planting plan"]
    seeded = {m["title"]: m["id"] for m in
              live.store(seed=[{"title": title, "html": _notes_page(title)} for title in titles])["exhibits"]}

    turn = await live.run("Delete my exhibits 'Rainfall notes' and 'Snowfall notes'. Keep every other exhibit.",
                          answers={"delete": "Delete"})

    # One confirmation covers both (the rail allows one open question at a time), naming each title.
    asked = turn.exhibit_questions("delete")
    assert len(asked) == 1, turn.questions
    assert "Rainfall notes" in asked[0]["question"] and "Snowfall notes" in asked[0]["question"], asked
    assert [m["id"] for m in live.exhibits()] == [seeded["Garden planting plan"]], live.exhibits()


async def test_live_feature_off_offers_no_exhibit_tool(live):
    live = live(enabled=False)

    turn = await live.run(f"Make me an exhibit: a short report comparing average monthly rainfall in London and "
                          f"Seattle. Use only this data, in mm, and don't search the web: {RAINFALL}")

    # With exhibit.enabled false the tool and its rail aren't loaded: no call, no question, nothing stored.
    assert not turn.calls("exhibit"), turn.calls("exhibit")
    assert not turn.questions, turn.questions
    assert live.exhibits() == []
    assert turn.final_text().strip()


async def test_live_typed_reply_to_format_question_is_followed(live):
    live = live()

    turn = await live.run(TIP_CALCULATOR, answers={"format": Typed(
        "Actually, no page please. Just explain in chat how to work out each person's share.")})

    # A reply in the user's own words is passed to the agent, which follows it: no exhibit, no second question.
    assert len(turn.exhibit_questions("format")) == 1, turn.questions
    assert not turn.shown(), turn.exhibit_outputs()
    assert live.exhibits() == []
    assert turn.final_text().strip()


async def test_live_chinese_request_gets_chinese_question(live):
    live = live()

    turn = await live.run(
        f"帮我做一个展品：一份简短报告，比较伦敦和西雅图的月平均降雨量，配一张柱状图。只用下面的数据（毫米），不要上网搜索：{RAINFALL}",
        answers={"format": "幻灯片"},
    )

    # The dialog follows the language of the user's message; 展品 counts as asking for an exhibit.
    asked = turn.exhibit_questions("format")
    assert len(asked) == 1 and asked[0]["labels"] == ["自由页面", "幻灯片", "文档"], turn.questions
    exhibits = live.exhibits()
    assert len(exhibits) == 1 and exhibits[0]["view"] == "slides", exhibits


@pytest.mark.xfail(
    strict=True,
    reason="ExhibitFormatRail picks the dialog language from the whole message envelope, and with the app set to "
           "Chinese the envelope starts with '你收到一条消息：', so an English message gets a Chinese dialog. Same "
           "cause as the project-folder test above: the rail should read only the user's content.",
)
async def test_live_english_request_in_chinese_app_gets_english_question(live):
    live = live(language="zh")

    turn = await live.run(TIP_CALCULATOR, answers={"format": ["None of the above", "以上都不是"]})

    # The dialog's language comes from what the user wrote, not from the app's language setting.
    asked = turn.exhibit_questions("format")
    assert len(asked) == 1, turn.questions
    assert asked[0]["labels"] == ["Freeform", "Slides", "Document", "None of the above"], asked


async def test_live_second_new_exhibit_in_a_chat_asks_again(live):
    live = live()
    first = await live.run(f"Make me an exhibit: a short report on average monthly rainfall in London, with one "
                           f"bar chart. Use only this data, in mm, and don't search the web: {RAINFALL}",
                           answers={"format": "Freeform"})
    assert len(first.exhibit_questions("format")) == 1 and len(live.exhibits()) == 1, first.questions

    second = await live.run(f"Now make a second, separate exhibit about Seattle's monthly rainfall, with one bar "
                            f"chart. Keep the London one as it is. Same data: {RAINFALL}",
                            answers={"format": "Document"}, session_id=first.result["session_id"])

    # Every new exhibit gets its own format question; once the user picked an exhibit in this chat,
    # "None of the above" is no longer offered.
    asked = second.exhibit_questions("format")
    assert len(asked) == 1 and asked[0]["labels"] == ["Freeform", "Slides", "Document"], second.questions
    exhibits = live.exhibits()
    assert len(exhibits) == 2, exhibits
    assert sorted(m["view"] for m in exhibits) == ["document", "page"], exhibits
