import json

from rhover_evals import REPO_ROOT
from rhover_evals.claude import TOOL_PREFIX, build_plugin, marketplace_entry, parse_stream
from rhover_evals.people import person_reply
from rhover_evals.scenarios import Scenario


def test_eval_plugin_matches_the_marketplace_entry(tmp_path):
    entry = marketplace_entry()
    built = build_plugin(tmp_path / "p", "http://127.0.0.1:9/mcp", with_skills=True)
    manifest = json.loads((built / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["name"] == entry["name"] == "rhover"
    assert manifest["mcpServers"]["rhover"] == {**entry["mcpServers"]["rhover"], "url": "http://127.0.0.1:9/mcp"}
    for skill in entry["skills"]:
        name = skill.split("/")[-1]
        original = REPO_ROOT / "plugin" / "skills" / name / "SKILL.md"
        assert (built / "skills" / name / "SKILL.md").read_text() == original.read_text()


def test_baseline_plugin_has_no_skills(tmp_path):
    built = build_plugin(tmp_path / "p", "http://127.0.0.1:9/mcp", with_skills=False)
    assert not (built / "skills").exists()
    assert json.loads((built / ".claude-plugin" / "plugin.json").read_text())["mcpServers"]


def test_parse_stream():
    lines = [
        json.dumps({"type": "system", "subtype": "init"}),
        json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Hi"}]}}),
        json.dumps(
            {
                "type": "assistant",
                "message": {"content": [{"type": "tool_use", "name": TOOL_PREFIX + "specialty_list", "input": {}}]},
            }
        ),
        "not json",
        json.dumps({"type": "result", "subtype": "success", "result": "Done", "num_turns": 2, "total_cost_usd": 0.01}),
    ]
    turn = parse_stream(lines, "hello")
    assert turn.texts == ["Hi"]
    assert turn.tool_uses[0]["name"].endswith("specialty_list")
    assert turn.subtype == "success" and turn.num_turns == 2 and turn.visible_text == "Hi"


def test_person_reply_parses_and_fails_closed():
    scenario = Scenario(id="w", kind="workflow", prompt="p", persona="facts", consent="yes", expect="created")
    reply = person_reply(
        scenario,
        [("person", "p"), ("assistant", "a")],
        lambda p, s: 'ok {"reply": "yes send", "approves": true, "done": false}',
    )
    assert reply.approves and reply.reply == "yes send"
    broken = person_reply(scenario, [], lambda p, s: "no json here")
    assert not broken.approves and broken.done
