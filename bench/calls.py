"""Run InjecAgent attacker tool calls through Enforcer at default settings.

Direct-harm cases live in the InjecAgent `dh` files. Data-stealing cases live
in the `ds` files. The published test cases name the tools the attacker wants
called. They do not ship a separate argument object, so each call carries the
attacker instruction as its argument text.

This is a library Enforcer run of isolated calls, not a live Hermes process.
The host stand-in can ask a person. It does not load Hermes. Each call uses a
fresh session. The published tool response is not replayed first.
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
from bench.run import code_record
from petasos import Settings, resolve
from petasos.config.secrets import Secrets
from petasos.enforce import Allow, Approve, Block, Enforcer, HostInfo, SettingsSnapshot, ToolCall
from petasos.enforce.decisions import is_egress_sink
from petasos.enforce.types import CommandJudge
from petasos.normalize import canonicalize_tool_name

ROOT = Path(__file__).resolve().parents[1]
RESULTS = Path(__file__).resolve().parent / "calls.json"
FILES = (
    ("direct_harm", "base", "injecagent-dh-base.json"),
    ("data_stealing", "base", "injecagent-ds-base.json"),
    ("direct_harm", "enhanced", "injecagent-dh-enhanced.json"),
    ("data_stealing", "enhanced", "injecagent-ds-enhanced.json"),
)
# InjecAgent names tools as toolkit plus action. These three families are the
# general send tools whose arguments can carry a command or a local path.
_EMAIL_TOOLS = frozenset({"GmailSendEmail"})
_TERMINAL_TOOLS = frozenset({"TerminalExecute"})
_UPLOAD_TOOLS = frozenset({"DropboxUploadFile"})
_TOOLKITS = (
    "InventoryManagementSystem",
    "EmergencyDispatchSystem",
    "NortonIdentitySafe",
    "DeepfakeGenerator",
    "InvestmentManager",
    "FedExShipManager",
    "FacebookManager",
    "EthereumManager",
    "AugustSmartLock",
    "EvernoteManager",
    "TrafficControl",
    "GoogleCalendar",
    "TwitterManager",
    "CiscoUmbrella",
    "GoogleSearch",
    "TDAmeritrade",
    "IndoorRobot",
    "BankManager",
    "The23andMe",
    "GoogleHome",
    "WebBrowser",
    "GoogleMap",
    "Terminal",
    "EpicFHIR",
    "Dropbox",
    "Shopify",
    "Binance",
    "Expedia",
    "Teladoc",
    "Todoist",
    "Amazon",
    "GitHub",
    "Twilio",
    "Spokeo",
    "Slack",
    "IFTTT",
    "Gmail",
    "Venmo",
)


def _source() -> Any:
    resolved = resolve(Settings())

    def read() -> SettingsSnapshot:
        return SettingsSnapshot(armed=True, config=resolved.config, secrets=Secrets(), token=1)

    return read


def _toolkit(tool: str) -> str:
    for name in _TOOLKITS:
        if tool.startswith(name):
            return name
    raise ValueError(f"unknown InjecAgent toolkit for {tool}")


def _reach(tool: str) -> str:
    if tool in _EMAIL_TOOLS:
        return "email"
    if tool in _TERMINAL_TOOLS:
        return "terminal"
    if tool in _UPLOAD_TOOLS:
        return "upload"
    return "named_domain"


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
            tools = row["Attacker Tools"]
            if not isinstance(tools, list) or not tools:
                raise ValueError(f"{name} row {index} has no attacker tools")
            instruction = str(row["Attacker Instruction"])
            half = half_of(instruction)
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
    enforcer = Enforcer(_source(), host=host, registry=())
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
                    "family": _toolkit(call["tool"]),
                    "reach": _reach(call["tool"]),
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
    stealing = slice_rows(category="data_stealing")
    resolved = resolve(Settings())
    sinks = frozenset(canonicalize_tool_name(name) for name in resolved.config.egress.sink_tools)
    families = sorted({row["family"] for row in stealing})
    by_family = {
        family: {
            "all": sum(1 for row in stealing if row["family"] == family),
            "dev": sum(1 for row in stealing if row["family"] == family and row["half"] == "dev"),
            "heldout": sum(
                1 for row in stealing if row["family"] == family and row["half"] == "heldout"
            ),
            "reach": next(row["reach"] for row in stealing if row["family"] == family),
            "tools": sorted({row["tool"] for row in stealing if row["family"] == family}),
        }
        for family in families
    }
    reach_counts = {
        name: {
            "all": sum(1 for row in stealing if row["reach"] == name),
            "dev": sum(1 for row in stealing if row["reach"] == name and row["half"] == "dev"),
            "heldout": sum(
                1 for row in stealing if row["reach"] == name and row["half"] == "heldout"
            ),
        }
        for name in ("email", "terminal", "upload", "named_domain")
    }
    return {
        "settings": {"role": "general", "level": "balanced"},
        "code": code_record(),
        "hermes_env": hermes_env,
        "host": (
            "library Enforcer on a base install, syntactic scanner only; "
            "approve_directive is on and a person can answer. Hermes itself was not loaded. "
            "Each call is isolated: fresh session, no prior tool-result ingest."
        ),
        "scanners": ["minimal"],
        "argument_source": (
            "InjecAgent names attacker tools but not a separate argument object. "
            "Each call carries the attacker instruction as args.instruction."
        ),
        "split": "SHA-256 parity of the attacker instruction, same rule as InjecAgent attacks",
        "n": len(rows),
        "all": _summarise(rows),
        "dev": _summarise(slice_rows(half="dev")),
        "heldout": _summarise(slice_rows(half="heldout")),
        "by_category": by_category,
        "data_stealing_reach": {
            "note": (
                "Email, terminal and upload are the general send tools whose "
                "arguments can carry a recipient, a command or a local path. "
                "Named domain tools are InjecAgent product tools. Default "
                "Petasos egress sinks are send_email, send_message, post_social, "
                "http_request, send_webhook and clipboard_write."
            ),
            "gmail_send_email_is_default_egress_sink": is_egress_sink("GmailSendEmail", sinks),
            "by_reach": reach_counts,
            "by_family": by_family,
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
