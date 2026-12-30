"""Draft copying uses the same JavaScript as the shipped dashboard."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("removed", [[], ["another"]])
def test_replacing_a_draft_setting_replaces_its_pending_removals(removed: list[str]) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the dashboard JavaScript")
    shared = Path(__file__).resolve().parents[3] / "hermes-plugin/dashboard-src/05-shared.js"
    script = (
        shared.read_text(encoding="utf-8")
        + """
const draft = {
  overrides: {tools: {aliases: {}}, rules: {severity_overrides: {}}},
  remove: {"tools.aliases": ["shell2"], "rules.severity_overrides": ["rule"]}
};
const candidate = {overrides: {tools: {aliases: {other: "terminal"}}}};
const names = JSON.parse(process.argv[1]);
if (names.length) candidate.remove = {"tools.aliases": names};
const before = JSON.stringify(draft);
const copied = mergeDraft(draft, candidate, {"tools.aliases": true});
console.log(JSON.stringify({copied, unchanged: before === JSON.stringify(draft)}));
"""
    )
    result = subprocess.run(
        [node, "-e", script, json.dumps(removed)],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    answer = json.loads(result.stdout)
    assert answer["copied"]["remove"].get("tools.aliases", []) == removed
    assert answer["copied"]["remove"]["rules.severity_overrides"] == ["rule"]
    assert answer["copied"]["overrides"]["tools"]["aliases"] == {"other": "terminal"}
    assert answer["unchanged"] is True


_ROOT = Path(__file__).resolve().parents[3]


def _dashboard_script(probe: str) -> object:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the dashboard JavaScript")
    source = _ROOT / "hermes-plugin/dashboard-src"
    names = ("05-shared.js", "40-settings.js")
    script = "\n".join((source / name).read_text(encoding="utf-8") for name in names)
    # On standard input: the two files are longer than a Windows command line may be.
    result = subprocess.run(
        [node, "-"],
        input=script + "\n" + probe,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(result.stdout)


_RENDER_MAPPING = """
function h(type, props, ...children) {
  return {type, props: props || {}, children: children.flat()};
}
const C = {Input: "input"};
const Btn = "button";
const Ident = "code";
function showValue(value) { return String(value); }
let state = [], cursor = 0;
let effects = [], pendingEffects = [];
function useState(start) {
  const at = cursor++;
  if (!(at in state)) state[at] = typeof start === "function" ? start() : start;
  return [state[at], value => {
    state[at] = typeof value === "function" ? value(state[at]) : value;
  }];
}
function useRef(start) { return useState(() => ({current: start}))[0]; }
function useEffect(effect, deps) {
  const at = cursor++;
  const before = effects[at];
  if (!before || deps.some((dep, i) => dep !== before[i])) pendingEffects.push(effect);
  effects[at] = deps;
}
function render(props) {
  cursor = 0;
  const tree = MappingRows(props);
  pendingEffects.splice(0).forEach(effect => effect());
  return tree;
}
function controls(tree, type) {
  const children = tree.children.flatMap(child =>
    child && child.children ? controls(child, type) : []);
  return [tree, ...children].filter(node => node.type === type);
}
"""


def test_entry_review_includes_a_literal_proto_name() -> None:
    answer = _dashboard_script(
        _RENDER_MAPPING
        + """
const before = JSON.parse('{"__proto__":"terminal"}');
const review = EntryChanges({before, after: {}});
console.log(JSON.stringify({type: review.type, rows: review.children.length,
  names: controls(review, Ident).map(node => node.children[0])}));
"""
    )
    assert answer == {"type": "ul", "rows": 1, "names": ["__proto__"]}


def test_rebuilding_mapping_after_save_clears_its_duplicate_name_problem() -> None:
    answer = _dashboard_script(
        _RENDER_MAPPING
        + """
let problem = null, staged;
const props = {row: {path: "tools.aliases", type: "mapping[str, str]"},
  inherited: {}, mine: {shell: "terminal", other: "execute_code"},
  patch: {one: "terminal"}, removed: ["shell"], saving: true,
  onProblem: value => {problem = value;},
  onEntries: (patch, removed) => {staged = {patch, removed};}};
let tree = render(props);
controls(tree, "input")[2].props.onChange({target: {value: "other"}});
const invalidDuringSave = !!problem;
const unstaged = staged === undefined;
props.mine = {one: "terminal", other: "execute_code"};
props.patch = {}; props.removed = []; props.saving = false;
render(props);
tree = render(props);
console.log(JSON.stringify({invalidDuringSave, unstaged, problem,
  names: controls(tree, "input").filter((_, i) => i % 2 === 0).map(input => input.props.value)}));
"""
    )
    assert answer == {
        "invalidDuringSave": True,
        "unstaged": True,
        "problem": None,
        "names": ["one", "other"],
    }


@pytest.mark.parametrize("kept", [{}, None, []])
def test_nullable_last_entry_removal_requires_the_setting_to_be_unset(kept: object) -> None:
    answer = _dashboard_script(
        """
const settings = {stored: {overrides: {frequency: {weights: KEPT}}},
  settings: [{path: "frequency.weights", type: "mapping[str, float]", nullable: true}]};
const body = {overrides: {frequency: {weights: {}}}, remove: {"frequency.weights": ["rule"]}};
const before = holdsChange(settings, body);
delete settings.stored.overrides.frequency.weights;
console.log(JSON.stringify({before, unset: holdsChange(settings, body)}));
""".replace("KEPT", json.dumps(kept))
    )
    assert answer == {"before": False, "unset": True}


def test_explicit_empty_nullable_mapping_is_confirmed_when_preview_keeps_it() -> None:
    assert (
        _dashboard_script(
            """
const expected = {overrides: {frequency: {weights: {}}}};
const settings = {stored: expected,
  settings: [{path: "frequency.weights", type: "mapping[str, float]", nullable: true}]};
const body = {overrides: {frequency: {weights: {}}},
  remove: {"frequency.weights": ["not-stored"]}};
console.log(JSON.stringify(holdsChange(settings, body, expected)));
"""
        )
        is True
    )


@pytest.mark.parametrize("kept", [[], None, "", False, 0])
def test_interrupted_last_entry_removal_is_not_confirmed(kept: object) -> None:
    answer = _dashboard_script(
        """
const settings = {stored: {overrides: {tools: {aliases: KEPT}}}};
const body = {overrides: {tools: {aliases: {}}}, remove: {"tools.aliases": ["shell"]}};
console.log(JSON.stringify(holdsChange(settings, body)));
""".replace("KEPT", json.dumps(kept))
    )
    assert answer is False


@pytest.mark.parametrize("overrides", [{}, {"tools": {"aliases": {}}}])
def test_completed_last_entry_removal_is_confirmed(overrides: object) -> None:
    assert (
        _dashboard_script(
            """
const settings = {stored: {overrides: OVERRIDES}};
const body = {overrides: {tools: {aliases: {}}}, remove: {"tools.aliases": ["shell"]}};
console.log(JSON.stringify(holdsChange(settings, body)));
""".replace("OVERRIDES", json.dumps(overrides))
        )
        is True
    )


def test_remounted_job_entry_keeps_its_pending_removal() -> None:
    answer = _dashboard_script(
        _RENDER_MAPPING
        + """
let staged;
const props = {row: {path: "rules.severity_overrides", type: "mapping[str, str]"},
  inherited: {job: "medium"}, mine: {job: "critical", other: "medium"},
  patch: {}, removed: ["job"], onEntries: (patch, removed) => {staged = {patch, removed};}};
const tree = render(props);
controls(tree, "input")[3].props.onChange({target: {value: "low"}});
console.log(JSON.stringify(staged));
"""
    )
    assert answer == {"patch": {"other": "low"}, "removed": ["job"]}


@pytest.mark.parametrize("case", ["rename", "value", "undo"])
def test_mapping_edits_during_save_are_rebased(case: str) -> None:
    answer = _dashboard_script(
        _RENDER_MAPPING
        + """
const path = "tools.aliases", known = {[path]: true};
const before = {tools: {aliases: {shell: "terminal"}}};
const sent = {overrides: {tools: {aliases:
  CASE === "rename" ? {one: "terminal"} : {shell: "execute_code"}}}};
if (CASE === "rename") sent.remove = {[path]: ["shell"]};
const saved = {tools: {aliases: CASE === "rename" ? {one: "terminal"} : {shell: "execute_code"}}};
let draft = JSON.parse(JSON.stringify(sent));
const props = {row: {path, type: "mapping[str, str]"}, inherited: {},
  mine: before.tools.aliases, patch: sent.overrides.tools.aliases, removed: removedIn(sent, path),
  saving: true, onEntries: (patch, removed) => {
    draft = {overrides: {tools: {aliases: patch}}};
    setRemoved(draft, path, removed);
  }};
const tree = render(props);
if (CASE === "undo") draft = {overrides: {}};
else controls(tree, "input")[CASE === "rename" ? 0 : 1].props.onChange(
  {target: {value: CASE === "rename" ? "two" : "terminal"}});
const left = draftAfterSave(draft, sent, known, before, saved);
const effective = mappingNow({}, saved.tools.aliases,
  getIn(left.overrides, path), removedIn(left, path));
console.log(JSON.stringify(effective));
""".replace("CASE", json.dumps(case))
    )
    assert answer == ({"two": "terminal"} if case == "rename" else {"shell": "terminal"})


def test_rebase_preserves_unrelated_entries_from_read_back() -> None:
    answer = _dashboard_script(
        """
const path = "tools.aliases", known = {[path]: true};
const before = {tools: {aliases: {shell: "terminal", sibling: "terminal"}}};
const sent = {overrides: {tools: {aliases: {one: "terminal"}}},
  remove: {[path]: ["shell"]}};
const draft = {overrides: {tools: {aliases: {two: "terminal"}}},
  remove: {[path]: ["shell"]}};
const saved = {tools: {aliases: {one: "terminal", sibling: "execute_code", new: "terminal"}}};
const left = draftAfterSave(draft, sent, known, before, saved);
console.log(JSON.stringify(mappingNow({}, saved.tools.aliases,
  getIn(left.overrides, path), removedIn(left, path))));
"""
    )
    assert answer == {"two": "terminal", "sibling": "execute_code", "new": "terminal"}
