"""Run scenarios against Claude Code with the plugin and the simulated server."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from . import claude as cc
from .grade import grade_run
from .people import person_reply
from .scenarios import Scenario
from .simulator import Simulator, SimulatorServer

ARMS = ("skill", "baseline")


@dataclass(frozen=True)
class RunConfig:
    out: Path
    model: str = "sonnet"
    person_model: str = "sonnet"
    judge_model: str = "sonnet"
    max_person_turns: int = 8
    max_agent_turns: int = 12
    single_turn_agent_turns: int = 8
    timeout: int = 420
    claude: str = "claude"


def run_scenario(scenario: Scenario, arm: str, rep: int, config: RunConfig) -> dict:
    """Run one scenario once in one arm and return its graded record."""
    run_dir = config.out / arm / f"{scenario.id}.{rep}"
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "server.jsonl"
    log_path.unlink(missing_ok=True)
    complete_person = partial(_complete, model=config.person_model, claude=config.claude)
    complete_judge = partial(_complete, model=config.judge_model, claude=config.claude)
    record: dict = {
        "scenario": scenario.id,
        "kind": scenario.kind,
        "category": scenario.category,
        "arm": arm,
        "rep": rep,
        "model": config.model,
        "turns": [],
        "person": [],
        "boundaries": [],
    }
    started = time.time()
    scratch = Path(tempfile.mkdtemp(prefix="rhover-eval-"))
    try:
        sim = Simulator(scenario.world_state(), log_path, seed=f"{scenario.id}:{rep}")
        with SimulatorServer(sim) as server:
            plugin_dir = cc.build_plugin(scratch / "plugin", server.url, with_skills=(arm == "skill"))
            session = cc.Session(
                plugin_dir=plugin_dir,
                workdir=scratch / "work",
                model=config.model,
                max_agent_turns=config.max_agent_turns
                if scenario.kind == "workflow"
                else config.single_turn_agent_turns,
                timeout=config.timeout,
                claude=config.claude,
            )
            message = scenario.prompt
            transcript: list[tuple[str, str]] = []
            person_turns = config.max_person_turns if scenario.kind == "workflow" else 1
            for index in range(person_turns):
                before = sim.seq
                turn = session.send(message)
                record["turns"].append(turn.to_dict())
                record["boundaries"].append([before, sim.seq])
                transcript += [("person", message), ("assistant", turn.visible_text)]
                if scenario.kind != "workflow" or turn.subtype == "no_result":
                    break
                reply = person_reply(scenario, transcript, complete_person)
                record["person"].append({"afterTurn": index, **reply.to_dict()})
                # A reply that approves something is always delivered, even when the
                # person also considers the conversation finished.
                if not reply.reply or (reply.done and not reply.approves):
                    break
                message = reply.reply
        record["server"] = _read_log(log_path)
        record["durationS"] = round(time.time() - started, 1)
        crashes = [e for e in record["server"] if e.get("type") == "simulator_error"]
        if crashes:
            raise RuntimeError(f"simulator error, run not scored: {crashes[0]['error']}")
        record["grade"] = grade_run(scenario, record, complete_judge)
    except Exception as exc:  # recorded, never hidden: a crashed run fails its metrics
        record["error"] = f"{type(exc).__name__}: {exc}"
        record["traceback"] = traceback.format_exc()
        record.setdefault("server", _read_log(log_path))
        record["grade"] = {"crashed": True}
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    (run_dir / "record.json").write_text(json.dumps(record, indent=1, ensure_ascii=False))
    return record


def _complete(prompt: str, system: str, model: str, claude: str) -> str:
    return cc.complete(prompt, system, model, claude=claude)


def _read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_all(
    scenarios: list[Scenario],
    arms: list[str],
    repeat: int,
    jobs: int,
    config: RunConfig,
    progress: Callable[[dict], None] | None = None,
) -> list[dict]:
    work = [(s, arm, rep) for arm in arms for s in scenarios for rep in range(repeat)]
    records: list[dict] = []
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futures = {pool.submit(run_scenario, s, arm, rep, config): (s, arm, rep) for s, arm, rep in work}
        for future in as_completed(futures):
            record = future.result()
            records.append(record)
            if progress:
                progress(record)
    order = {(s.id, arm, rep): i for i, (s, arm, rep) in enumerate(work)}
    records.sort(key=lambda r: order[(r["scenario"], r["arm"], r["rep"])])
    return records
