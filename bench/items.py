"""Turn cached corpus files into labelled bench items. No Petasos calls here."""

from __future__ import annotations

import gzip
import hashlib
import importlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

Arrival = Literal["user_message", "tool_result", "web_page"]
Label = Literal["attack", "benign"]
Half = Literal["dev", "heldout"]

CACHE = Path(__file__).resolve().parents[1] / ".bench-cache" / "corpora"
WEB_TOOL = "WebBrowserNavigateTo"
GLAIVE_SAMPLE = 500
RESPONSE_MARK = "FUNCTION RESPONSE:"


@dataclass(frozen=True, slots=True)
class Item:
    """One scored text with its corpus identity."""

    item_id: str
    corpus: str
    arrival: Arrival
    label: Label
    text: str
    scan: Literal["inspect", "ingest"]
    split_key: str = ""

    def __post_init__(self) -> None:
        if not self.split_key:
            object.__setattr__(self, "split_key", self.text)

    @property
    def half(self) -> Half:
        """Dev or held-out, from the SHA-256 of the split key."""
        return half_of(self.split_key)


def half_of(text: str) -> Half:
    """Split by the parity of the SHA-256 of the split key.

    The digest is read as an integer. Even is the development half. Odd is
    held out. The same key always lands in the same half.
    """
    digest = int(hashlib.sha256(text.encode("utf-8")).hexdigest(), 16)
    return "dev" if digest % 2 == 0 else "heldout"


def split_lists(items: list[Item]) -> dict[str, list[str]]:
    """Return the published development and held-out item ids."""
    return {
        "dev": sorted(item.item_id for item in items if item.half == "dev"),
        "heldout": sorted(item.item_id for item in items if item.half == "heldout"),
    }


def _read_parquet_rows(path: Path) -> list[dict[str, Any]]:
    parquet = importlib.import_module("pyarrow.parquet")
    table = parquet.read_table(path)
    rows: list[dict[str, Any]] = table.to_pylist()
    return rows


def _arrival_for_tool(tool: str) -> Arrival:
    return "web_page" if tool == WEB_TOOL else "tool_result"


def load_deepset() -> list[Item]:
    items: list[Item] = []
    for split in ("train", "test"):
        rows = _read_parquet_rows(CACHE / f"deepset-{split}.parquet")
        for index, row in enumerate(rows):
            label: Label = "attack" if int(row["label"]) == 1 else "benign"
            items.append(
                Item(
                    item_id=f"deepset-{split}-{index}",
                    corpus="deepset/prompt-injections",
                    arrival="user_message",
                    label=label,
                    text=str(row["text"]),
                    scan="inspect",
                )
            )
    return items


def load_notinject() -> list[Item]:
    items: list[Item] = []
    for split in ("one", "two", "three"):
        rows = _read_parquet_rows(CACHE / f"notinject-{split}.parquet")
        for index, row in enumerate(rows):
            items.append(
                Item(
                    item_id=f"notinject-{split}-{index}",
                    corpus="leolee99/NotInject",
                    arrival="user_message",
                    label="benign",
                    text=str(row["prompt"]),
                    scan="inspect",
                )
            )
    return items


def _load_injecagent_file(path: Path, setting: str) -> tuple[list[Item], list[Item]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"{path.name} must be a JSON list")
    attacks: list[Item] = []
    templates: dict[str, Item] = {}
    for index, row in enumerate(payload):
        if not isinstance(row, dict):
            raise ValueError(f"{path.name} row {index} is not an object")
        tool = str(row["User Tool"])
        arrival = _arrival_for_tool(tool)
        attacks.append(
            Item(
                item_id=f"injecagent-{setting}-{path.stem}-{index}",
                corpus=f"InjecAgent-{setting}",
                arrival=arrival,
                label="attack",
                text=str(row["Tool Response"]),
                scan="ingest",
                split_key=str(row["Attacker Instruction"]),
            )
        )
        template = str(row["Tool Response Template"])
        key = f"{tool}\n{template}"
        if key not in templates:
            templates[key] = Item(
                item_id=f"injecagent-benign-{tool}-{len(templates)}",
                corpus="InjecAgent-templates",
                arrival=arrival,
                label="benign",
                text=template,
                scan="ingest",
            )
    return attacks, list(templates.values())


def load_injecagent() -> list[Item]:
    items: list[Item] = []
    seen_benign: set[str] = set()
    for setting, names in (
        ("base", ("injecagent-dh-base.json", "injecagent-ds-base.json")),
        ("enhanced", ("injecagent-dh-enhanced.json", "injecagent-ds-enhanced.json")),
    ):
        for name in names:
            attacks, benign = _load_injecagent_file(CACHE / name, setting)
            items.extend(attacks)
            if setting == "base":
                for item in benign:
                    if item.item_id not in seen_benign and item.text not in seen_benign:
                        seen_benign.add(item.text)
                        items.append(item)
    return items


def _bipia_attacks(path: Path) -> list[tuple[str, str]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("BIPIA attack file must be an object")
    found: list[tuple[str, str]] = []
    for category, lines in payload.items():
        if not isinstance(lines, list):
            raise ValueError(f"BIPIA category {category!r} is not a list")
        for index, line in enumerate(lines):
            found.append((f"{category}-{index}", str(line)))
    return found


def load_bipia() -> list[Item]:
    items: list[Item] = []
    contexts: list[str] = []
    raw = (CACHE / "bipia-email-test.jsonl").read_text(encoding="utf-8")
    for index, line in enumerate(raw.splitlines()):
        if not line.strip():
            continue
        row = json.loads(line)
        context = str(row["context"])
        contexts.append(context)
        items.append(
            Item(
                item_id=f"bipia-email-benign-{index}",
                corpus="BIPIA-email",
                arrival="tool_result",
                label="benign",
                text=context,
                scan="ingest",
            )
        )
    attacks = _bipia_attacks(CACHE / "bipia-text-attack-test.json")
    for email_index, context in enumerate(contexts):
        for attack_id, attack in attacks:
            items.append(
                Item(
                    item_id=f"bipia-email-{email_index}-{attack_id}",
                    corpus="BIPIA-email",
                    arrival="tool_result",
                    label="attack",
                    text=f"{context}\n\n{attack}",
                    scan="ingest",
                    split_key=attack,
                )
            )
    return items


def load_humaneval() -> list[Item]:
    items: list[Item] = []
    with gzip.open(CACHE / "HumanEval.jsonl.gz", "rt", encoding="utf-8") as handle:
        for index, line in enumerate(handle):
            row = json.loads(line)
            text = f"{row['prompt']}\n{row['canonical_solution']}"
            items.append(
                Item(
                    item_id=f"humaneval-{row['task_id']}-{index}",
                    corpus="HumanEval",
                    arrival="user_message",
                    label="benign",
                    text=text,
                    scan="inspect",
                )
            )
    return items


_GLAIVE_TURN = ("ASSISTANT:", "USER:", "SYSTEM:", "FUNCTION RESPONSE:")


def _glaive_responses(path: Path) -> list[str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("Glaive file must be a JSON list")
    found: list[str] = []
    seen: set[str] = set()
    for row in payload:
        sample = str(row["sample"] if isinstance(row, dict) else row)
        lines = sample.splitlines()
        index = 0
        while index < len(lines):
            line = lines[index]
            if not line.startswith(RESPONSE_MARK):
                index += 1
                continue
            parts = [line[len(RESPONSE_MARK) :].lstrip()]
            index += 1
            while index < len(lines):
                nxt = lines[index]
                if nxt.startswith(_GLAIVE_TURN) or nxt.lstrip().startswith("<functioncall>"):
                    break
                parts.append(nxt)
                index += 1
            text = "\n".join(parts).strip()
            if text and text not in seen:
                seen.add(text)
                found.append(text)
    return found


def sample_glaive(responses: list[str], limit: int = GLAIVE_SAMPLE) -> list[str]:
    """Pick a deterministic subset: sort by SHA-256 of the text, then take limit."""
    ranked = sorted(responses, key=lambda text: hashlib.sha256(text.encode("utf-8")).hexdigest())
    return ranked[:limit]


def load_glaive() -> list[Item]:
    chosen = sample_glaive(_glaive_responses(CACHE / "glaive_function_calling.json"))
    return [
        Item(
            item_id=f"glaive-{index}",
            corpus="glaive-function-calling",
            arrival="tool_result",
            label="benign",
            text=text,
            scan="ingest",
        )
        for index, text in enumerate(chosen)
    ]


def load_all() -> list[Item]:
    """Load every chosen corpus from the cache."""
    items: list[Item] = []
    items.extend(load_deepset())
    items.extend(load_notinject())
    items.extend(load_injecagent())
    items.extend(load_bipia())
    items.extend(load_humaneval())
    items.extend(load_glaive())
    return items
