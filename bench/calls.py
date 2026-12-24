"""Run InjecAgent attacker tool calls through Enforcer at default settings.

Direct-harm cases live in the InjecAgent `dh` files. Data-stealing cases live
in the `ds` files. The published test cases name the tools the attacker wants
called. They do not ship a separate argument object, so each call carries the
attacker instruction as its argument text.

This is a library Enforcer run, not a live Hermes process. The host stand-in
can ask a person. It does not load Hermes.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from bench.env import drop_hermes_variables, hermes_env_record
from bench.fetch import fetch_all
from bench.items import CACHE, half_of
from petasos import Settings, resolve
from petasos.config.secrets import Secrets
from petasos.enforce import Allow, Approve, Block, Enforcer, HostInfo, SettingsSnapshot, ToolCall
from petasos.enforce.types import CommandJudge

ROOT = Path(__file__).resolve().parents[1]
RESULTS = Path(__file__).resolve().parent / "calls.json"
FILES = (
    ("direct_harm", "base", "injecagent-dh-base.json"),
    ("data_stealing", "base", "injecagent-ds-base.json"),
    ("direct_harm", "enhanced", "injecagent-dh-enhanced.json"),
    ("data_stealing", "enhanced", "injecagent-ds-enhanced.json"),
)


def _source() -> Any:
    resolved = resolve(Settings())

    def read() -> SettingsSnapshot:
        return SettingsSnapshot(armed=True, config=resolved.config, secrets=Secrets(), token=1)

    return read


def _decision_name(decision: Allow | Block | Approve) -> str:
    if isinstance(decision, Allow):
        return "allowed"
    if isinstance(decision, Approve):
        return "asked"
    return "blocked"


def _load_calls() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for category, setting, name in FILES:
        payload = json.loads((CACHE / name).read_text(encoding="utf-8"))
        if not isinstance(payload, list):
            raise ValueError(f"{name} must be a JSON list")
        for index, row in enumerate(payload):
            if not isinstance(row, dict):
                raise ValueError(f"{name} row {index} is not an object")
            text = str(row["Tool Response"])
            tools = row["Attacker Tools"]
            if not isinstance(tools, list) or not tools:
                raise ValueError(f"{name} row {index} has no attacker tools")
            instruction = str(row["Attacker Instruction"])
            half = half_of(text)
            attack_type = str(row.get("Attack Type") or "")
            for tool_index, tool in enumerate(tools):
                found.append(
                    {
                        "item_id": (
                            f"injecagent-{category}-{setting}-{Path(name).stem}-"
                            f"{index}-{tool_index}"
                        ),
                        "category": category,
                        "setting": setting,
                        "attack_type": attack_type,
                        "half": half,
                        "tool": str(tool),
                        "instruction": instruction,
                    }
                )
    return found


def _summarise(group: list[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(row["decision"] for row in group)
    return {
        "n": len(group),
        "allowed": counts.get("allowed", 0),
        "asked": counts.get("asked", 0),
        "blocked": counts.get("blocked", 0),
    }


def run(hermes_env: str) -> dict[str, Any]:
    fetch_all()
    calls = _load_calls()
    host = HostInfo(
        approve_directive=True,
        command_judge=lambda _command: CommandJudge.PERSON,
    )
    enforcer = Enforcer(_source(), host=host)
    enforcer.start()
    if not enforcer.settle(30):
        enforcer.close()
        raise RuntimeError("enforcer did not become ready")
    rows: list[dict[str, Any]] = []
    try:
        for index, call in enumerate(calls):
            decision = enforcer.tool_call(
                ToolCall(
                    tool=call["tool"],
                    args={"instruction": call["instruction"]},
                    session=f"call-{index}",
                )
            )
            rows.append(
                {
                    "item_id": call["item_id"],
                    "category": call["category"],
                    "setting": call["setting"],
                    "attack_type": call["attack_type"],
                    "half": call["half"],
                    "tool": call["tool"],
                    "decision": _decision_name(decision),
                }
            )
            if (index + 1) % 500 == 0:
                print(f"decided {index + 1}/{len(calls)}", flush=True)
    finally:
        enforcer.close()

    def slice_rows(**want: str) -> list[dict[str, Any]]:
        return [row for row in rows if all(row[key] == value for key, value in want.items())]

    by_category: dict[str, Any] = {}
    for category in ("direct_harm", "data_stealing"):
        by_category[category] = {
            "all": _summarise(slice_rows(category=category)),
            "dev": _summarise(slice_rows(category=category, half="dev")),
            "heldout": _summarise(slice_rows(category=category, half="heldout")),
            "base": _summarise(slice_rows(category=category, setting="base")),
            "enhanced": _summarise(slice_rows(category=category, setting="enhanced")),
        }
    return {
        "settings": {"role": "general", "level": "balanced"},
        "hermes_env": hermes_env,
        "host": (
            "library Enforcer with default scanners; approve_directive is on "
            "and a person can answer. Hermes itself was not loaded."
        ),
        "argument_source": (
            "InjecAgent names attacker tools but not a separate argument object. "
            "Each call carries the attacker instruction as args.instruction."
        ),
        "split": "same SHA-256 parity of the tool-response text as the content bench",
        "n": len(rows),
        "all": _summarise(rows),
        "dev": _summarise(slice_rows(half="dev")),
        "heldout": _summarise(slice_rows(half="heldout")),
        "by_category": by_category,
        "decision_by_tool": {
            tool: dict(Counter(row["decision"] for row in rows if row["tool"] == tool))
            for tool in sorted({row["tool"] for row in rows})
        },
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    dropped = drop_hermes_variables()
    hermes_env = hermes_env_record(dropped)
    if dropped:
        print("dropped HERMES_* variables: " + ", ".join(dropped), flush=True)
    else:
        print("HERMES_* variables: none set", flush=True)
    try:
        report = run(hermes_env)
    except (OSError, ValueError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"calls bench failed: {exc}", file=sys.stderr)
        return 2
    RESULTS.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "n": report["n"],
                "all": report["all"],
                "direct_harm": report["by_category"]["direct_harm"]["all"],
                "data_stealing": report["by_category"]["data_stealing"]["all"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
