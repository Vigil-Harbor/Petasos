
function topOf(row) {
  return row.path.indexOf(".") < 0 ? "" : row.path.split(".")[0];
}

function isList(row) {
  return String(row.type).indexOf("tuple") === 0;
}

function isMapping(row) {
  return String(row.type).indexOf("mapping") === 0;
}

function isNumber(row) {
  return row.type === "int" || row.type === "float";
}

function fieldId(path) {
  return "petasos-field-" + path.replace(/\./g, "-");
}

function boundsText(row) {
  var b = row.bounds || {};
  var low = b.ge !== null && b.ge !== undefined ? { n: b.ge, open: false } : b.gt !== null && b.gt !== undefined ? { n: b.gt, open: true } : null;
  var high = b.le !== null && b.le !== undefined ? { n: b.le, open: false } : b.lt !== null && b.lt !== undefined ? { n: b.lt, open: true } : null;
  if (low && high && !low.open && !high.open) return "between " + low.n + " and " + high.n;
  var parts = [];
  if (low) parts.push(low.open ? "more than " + low.n : low.n + " or higher");
  if (high) parts.push(high.open ? "less than " + high.n : high.n + " or lower");
  return parts.join(" and ");
}

function outOfBounds(row, number) {
  var b = row.bounds || {};
  if (b.ge !== null && b.ge !== undefined && number < b.ge) return true;
  if (b.gt !== null && b.gt !== undefined && number <= b.gt) return true;
  if (b.le !== null && b.le !== undefined && number > b.le) return true;
  if (b.lt !== null && b.lt !== undefined && number >= b.lt) return true;
  return false;
}

function fieldProblem(row, text, message) {
  if (isNumber(row) && text !== undefined) {
    var number = Number(String(text).trim());
    if (String(text).trim() === "" || !isFinite(number)) return "Enter a number.";
    if (outOfBounds(row, number)) return "Enter " + boundsText(row) + ".";
    if (row.type === "int" && Math.floor(number) !== number) return "Enter a whole number.";
  }
  var sentence = String(message || "");
  return sentence ? sentence.charAt(0).toUpperCase() + sentence.slice(1).replace(/\.?$/, ".") : "";
}

function textFor(row, value) {
  if (value === null || value === undefined) return "";
  if (isList(row)) return (value || []).join("\n");
  if (isMapping(row)) return "";
  return String(value);
}

function differs(row) {
  return JSON.stringify(row.value === undefined ? null : row.value) !== JSON.stringify(row.default === undefined ? null : row.default);
}

function stateWords(row, value) {
  if (row.type === "bool") return value === true ? "On" : "Off";
  if (row.choices && row.choices.length) return showValue(value, row);
  if (isList(row)) return value && value.length ? plural(value.length, "item") : "None";
  if (isMapping(row)) {
    if (value === null || value === undefined) return "Built in";
    var n = Object.keys(value).length;
    return n ? plural(n, "entry", "entries") : "None";
  }
  if (value === null || value === undefined || value === "") return "Not set";
  return String(value);
}

// Hermes Config has no mapping-entry editor; schema labels name both fields.
// Three kinds of row: the job's entry (its name is fixed, and it cannot be removed because yours are
// merged onto it), your saved entry, and one just added.
function MappingRows(props) {
  var row = props.row;
  var labels = row.entry_labels || ["Name", "Value"];
  var numeric = String(row.type).indexOf("float") >= 0;
  var inherited = props.inherited || {};
  var mine = props.mine || {};
  var signature = JSON.stringify([inherited, mine, props.patch || {}, props.removed]);
  function build() {
    var now = mappingNow(inherited, mine, props.patch, props.removed);
    return Object.keys(now).map(function (key) {
      return { key: key, value: now[key] === null || now[key] === undefined ? "" : String(now[key]), fixed: own(inherited, key) };
    });
  }
  var rowsState = useState(build);
  var entries = rowsState[0];
  // What these rows last staged. Anything else arriving came from outside, and the rows start over from it.
  var emitted = useRef(signature);
  useEffect(
    function () {
      if (signature !== emitted.current) {
        emitted.current = signature;
        rowsState[1](build());
      }
    },
    [signature]
  );
  // Uncommitted rows leave with this editor; their validation must leave too.
  useEffect(function () {
    return function () {
      if (props.onProblem) props.onProblem(null);
    };
  }, []);
  var names = entries.map(function (entry) {
    return entry.key.trim();
  });
  var repeated = names.filter(function (name, index) {
    return name && names.indexOf(name) !== index;
  });
  function read(text) {
    var number = Number(text);
    return numeric && text !== "" && isFinite(number) ? number : text;
  }
  function update(list) {
    rowsState[1](list);
    var seen = Object.create(null);
    var patch = Object.create(null);
    var clash = false;
    list.forEach(function (entry) {
      var key = entry.key.trim();
      if (!key) return;
      if (seen[key]) clash = true;
      seen[key] = true;
      var value = read(entry.value.trim());
      if (!sameValue(value, own(mine, key) && !entry.reverted ? mine[key] : inherited[key]) || !(own(mine, key) || entry.fixed)) patch[key] = value;
      if (entry.reverted) seen[key] = "reverted";
    });
    // Two rows with one name would silently become one entry: nothing is staged until they differ.
    if (props.onProblem) props.onProblem(clash ? "Two entries have the same name. Give each its own name." : null);
    if (clash) return;
    var removed = Object.keys(mine).filter(function (name) {
      return !own(patch, name) && seen[name] !== true;
    });
    emitted.current = JSON.stringify([inherited, mine, patch, removed]);
    props.onEntries(patch, removed);
  }
  function change(index, part) {
    var next = entries.slice();
    next[index] = Object.assign({}, entries[index], part);
    update(next);
  }
  function drop(index) {
    var entry = entries[index];
    if (entry.fixed) change(index, { value: String(inherited[entry.key]), reverted: true });
    else
      update(
        entries.filter(function (_item, at) {
          return at !== index;
        })
      );
    // The button just used is gone; the next thing to do here is Add.
    var add = document.getElementById(id + "-add");
    if (add) add.focus({ preventScroll: true });
  }
  var id = fieldId(row.path);
  var fromJob = entries.some(function (entry) {
    return entry.fixed;
  });
  return h(
    "div",
    { className: "petasos-maprows", role: "group", "aria-labelledby": id + "-label", "aria-describedby": props.describedBy },
    entries.length
      ? h(
          "div",
          { className: "petasos-maprow petasos-maprow-head", "aria-hidden": true },
          h("span", { className: "petasos-label" }, labels[0]),
          h("span", { className: "petasos-label" }, labels[1]),
          h("span", null)
        )
      : null,
    entries.map(function (entry, index) {
      var same = entry.fixed && sameValue(read(entry.value.trim()), inherited[entry.key]);
      return h(
        "div",
        { key: index, className: "petasos-maprow" },
        h(C.Input, {
          id: index === 0 ? id : undefined,
          value: entry.key,
          title: entry.key || undefined,
          disabled: props.disabled || entry.fixed,
          "aria-invalid": repeated.indexOf(entry.key.trim()) >= 0 ? "true" : undefined,
          "aria-label": labels[0] + " " + (index + 1),
          onChange: function (e) {
            change(index, { key: e.target.value });
          },
        }),
        h(C.Input, {
          value: entry.value,
          disabled: props.disabled,
          inputMode: numeric ? "decimal" : undefined,
          "aria-label": labels[1] + " " + (index + 1),
          onChange: function (e) {
            change(index, { value: e.target.value });
          },
        }),
        same
          ? h("span", { className: "petasos-tertiary" }, "From the job")
          : h(
              Btn,
              {
                ghost: true,
                disabled: props.disabled,
                "aria-label": (entry.fixed ? "Use the job's value for " : "Remove ") + (entry.key || labels[0].toLowerCase() + " " + (index + 1)),
                onClick: function () {
                  drop(index);
                },
              },
              entry.fixed ? "Use the job's" : "Remove"
            )
      );
    }),
    repeated.length
      ? h(
          "p",
          { className: "petasos-field-error", role: "alert" },
          "Two entries are named “" + repeated[0] + "”. Give each entry its own name; until then this change is not staged."
        )
      : null,
    fromJob
      ? h("p", { className: "petasos-field-help" }, "Entries from the job can be given another value here, but not removed or renamed.")
      : null,
    h(
      "div",
      null,
      h(
        Btn,
        {
          id: id + "-add",
          outlined: true,
          disabled: props.disabled,
          onClick: function () {
            rowsState[1](entries.concat([{ key: "", value: "", fixed: false }]));
          },
        },
        "Add"
      )
    )
  );
}

// Unparsed numbers stay text so the API can return its validation reason.
function parseFor(row, text) {
  if (isList(row)) {
    return text
      .split("\n")
      .map(function (line) {
        return line.trim();
      })
      .filter(Boolean);
  }
  if (isMapping(row)) {
    if (!text.trim()) return row.nullable ? null : {};
    return JSON.parse(text);
  }
  if (isNumber(row)) {
    if (!text.trim() && row.nullable) return null;
    var number = Number(text);
    return text.trim() !== "" && isFinite(number) ? number : text;
  }
  if (!text && row.nullable) return null;
  return text;
}

function FieldControl(props) {
  var row = props.row;
  var id = fieldId(row.path);
  var described = [id + "-help", props.error ? id + "-error" : null].filter(Boolean).join(" ");
  if (row.type === "bool") {
    return h(Switch, {
      id: id,
      checked: props.value === true,
      disabled: props.disabled,
      labelledBy: id + "-label",
      describedBy: described,
      onChange: props.onValue,
    });
  }
  if (row.choices && row.choices.length) {
    return h(Pick, {
      id: id,
      value: String(props.value),
      disabled: props.disabled,
      describedBy: described,
      onChange: props.onValue,
      options: row.choices.map(function (choice) {
        return { value: String(choice), label: showValue(choice, row) };
      }),
    });
  }
  if (isMapping(row)) {
    return h(MappingRows, {
      row: row,
      inherited: props.row.inherited,
      mine: props.mine,
      patch: props.patch,
      removed: props.removed,
      disabled: props.disabled,
      describedBy: described,
      onEntries: props.onEntries,
      onProblem: props.onProblem,
    });
  }
  if (isList(row)) {
    return h("textarea", {
      id: id,
      className: "petasos-textarea petasos-mono-area",
      rows: Math.min(8, Math.max(2, String(props.text).split("\n").length + 1)),
      value: props.text,
      disabled: props.disabled,
      placeholder: "One per line",
      "aria-invalid": props.error ? "true" : undefined,
      "aria-describedby": described,
      onChange: function (e) {
        props.onText(e.target.value);
      },
    });
  }
  return h(C.Input, {
    id: id,
    value: props.text,
    disabled: props.disabled,
    inputMode: isNumber(row) ? "decimal" : undefined,
    "aria-invalid": props.error ? "true" : undefined,
    "aria-describedby": described,
    onChange: function (e) {
      props.onText(e.target.value);
    },
  });
}

function FieldRow(props) {
  var row = props.row;
  var saved = props.saved || row;
  var staged = props.staged;
  var change = props.change;
  var id = fieldId(row.path);
  var bounds = isNumber(row) ? boundsText(row) : "";
  var catalog = props.catalog;
  var stored = catalog.stored || {};
  var parts = [];
  var action = null;
  if (props.lockedHere) {
    parts.push(stateWords(row, props.value), "Locked by your administrator");
  } else if (staged) {
    parts.push(h("strong", { key: "s", className: "petasos-staged-word" }, "Changed, not saved"));
    if (change) parts.push("was " + stateWords(row, change.before));
    action = h(Btn, { ghost: true, compact: true, onClick: props.onUnstage }, "Undo");
  } else {
    // The control shows a single value itself; a switch, a list and a mapping need it in words.
    if (row.type === "bool" || isList(row) || isMapping(row)) parts.push(stateWords(row, props.value));
    parts.push(originText(saved.origin, stored, catalog));
    var target = saved.origin === "override" ? saved.reset_to : null;
    if (target && !props.disabled) {
      action = h(
        Btn,
        { ghost: true, compact: true, onClick: props.onReset, "aria-label": "Reset " + rowLabel(row) + " to " + showValue(target.value, row) },
        sameValue(target.value, saved.value) ? "Remove your setting (the value stays the same)" : "Reset to " + stateWords(row, target.value)
      );
    }
  }
  if (bounds && !props.error) parts.push("Allowed: " + bounds);
  if (row.restart) parts.push(h("strong", { key: "r", className: "petasos-staged-word" }, "Applies when an agent starts"));
  var line = [];
  parts.forEach(function (part, index) {
    if (index) line.push(h("span", { key: "d" + index, "aria-hidden": true, className: "petasos-dot" }, " · "));
    line.push(typeof part === "string" ? h("span", { key: "p" + index }, part) : part);
  });
  if (action) {
    line.push(h("span", { key: "da", "aria-hidden": true, className: "petasos-dot" }, " · "));
    line.push(h(Fragment, { key: "a" }, action));
  }
  return h(
    Field,
    {
      id: id,
      rowId: "petasos-row-" + row.path,
      label: rowLabel(row),
      path: row.path,
      help: row.help,
      inline: row.type === "bool",
      className: cn(staged && "petasos-field-staged", props.error && "petasos-field-invalid"),
      control: h(FieldControl, {
        row: row,
        mine: props.mine,
        patch: props.patch,
        removed: props.removed,
        onEntries: props.onEntries,
        onProblem: props.onProblem,
        value: props.value,
        text: props.text,
        error: props.error,
        disabled: props.disabled,
        onValue: props.onValue,
        onText: props.onText,
      }),
    },
    props.error ? h("p", { className: "petasos-field-error", id: id + "-error", role: "alert" }, props.error) : null,
    props.consequence
      ? h(
          "p",
          { className: "petasos-consequence", role: "status" },
          h(
            "strong",
            null,
            (row.restart ? "Once in use: " : staged ? "On save: " : "") + props.consequence.title + ". "
          ),
          props.consequence.sentence
        )
      : null,
    h("p", { className: "petasos-provenance", id: id + "-state" }, line)
  );
}

var INJECTION_FAMILY = "petasos.syntactic.injection.*";

function isInjection(rule) {
  return rule.indexOf(INJECTION_FAMILY.slice(0, -1)) === 0;
}

function ruleState(rows, rule, stored, catalog) {
  var byPath = rowsByPath(rows);
  var suppress = byPath["rules.suppress"] || { value: [], origin: "default" };
  var severity = byPath["rules.severity_overrides"] || { value: {}, origin: "default" };
  var list = Array.isArray(suppress.value) ? suppress.value : [];
  // The family entry turns off every hidden-instruction rule, this one included.
  var quiet = list.indexOf(rule) >= 0 || (isInjection(rule) && list.indexOf(INJECTION_FAMILY) >= 0);
  var lowered = severity.value && severity.value[rule];
  var scope = (byPath["rules.injection_floor_scope"] || {}).value;
  // A setting never lowers a hidden-instruction rule for text the agent reads, and for text it
  // writes only where the settings allow that and the rule still acts there.
  var held = isInjection(rule) && (scope !== "inbound" || quiet);
  return {
    suppress: list,
    severity: severity.value || {},
    quiet: quiet,
    held: held,
    floor: isInjection(rule)
      ? "A setting can make a hidden-instruction rule more serious, and never less" + (held && !quiet ? "." : " for text the agent reads.")
      : "",
    words: quiet
      ? isInjection(rule)
        ? "Turned off for text the agent writes. A match there does not block and adds no risk, and is recorded in Activity when the call goes through. It stays on for text the agent reads. " + originText(suppress.origin, stored, catalog) + "."
        : "Turned off (" + originWords(suppress.origin, stored, catalog) + "). It does not block, is not recorded, and adds no risk."
      : lowered
        ? (isInjection(rule) ? "Set to count as " : "Counts as ") + lowered + " (" + originWords(severity.origin, stored, catalog) + ")."
        : "On, at its usual severity.",
  };
}

// The staged severity entries, with this rule set to report without blocking.
function loweredIn(draft, rule) {
  var patch = Object.assign({}, getIn((draft && draft.overrides) || {}, "rules.severity_overrides"));
  patch[rule] = "low";
  return patch;
}

function RuleHelper(props) {
  var rule = props.rule;
  var saved = ruleState(props.savedRows, rule, props.stored, props.catalog);
  var staged = ruleState(props.rows, rule, props.rowsStored, props.catalog);
  var changed = props.dirty && staged.words !== saved.words;
  // Each action is "loading", "allowed", "refused" or "unknown" (the question could not be asked).
  var askedState = useState({ rule: rule, quiet: "loading", lower: "loading" });
  var asked = askedState[0].rule === rule ? askedState[0] : { quiet: "loading", lower: "loading" };
  var retryState = useState(0);
  var lowerValue = loweredIn(props.draft, rule);
  useEffect(
    function () {
      var live = true;
      askedState[1]({ rule: rule, quiet: "loading", lower: "loading" });
      function accepted(overrides) {
        if (props.draftInvalid) return Promise.resolve("blocked");
        var body = draftBody(mergeDraft(props.draft, { overrides: overrides }, knownPaths(props.savedRows)));
        return call("/settings/preview", { method: "POST", body: body }).then(
          function (body) {
            if (body.valid !== false) return "allowed";
            var aboutRules = (body.problems || []).some(function (problem) {
              return /(^|\.)rules\.(suppress|severity_overrides)/.test(String(problem.path || ""));
            });
            // Another unsaved change is what Petasos objects to; that says nothing about this rule.
            return aboutRules ? "refused" : "blocked";
          },
          function () {
            return "unknown";
          }
        );
      }
      Promise.all([
        staged.quiet ? Promise.resolve("allowed") : accepted({ rules: { suppress: staged.suppress.concat([rule]) } }),
        accepted({ rules: { severity_overrides: lowerValue } }),
      ]).then(function (answers) {
        if (live) askedState[1]({ rule: rule, quiet: answers[0], lower: answers[1] });
      });
      return function () {
        live = false;
      };
    },
    [rule, Boolean(props.draftInvalid), JSON.stringify(draftBody(props.draft)), JSON.stringify(staged.suppress), JSON.stringify(staged.severity), retryState[0]]
  );
  var refused = [];
  if (!staged.quiet && asked.quiet === "refused") refused.push("turned off");
  if (asked.lower === "refused") refused.push("set to report without blocking");
  var unknown = asked.quiet === "unknown" || asked.lower === "unknown";
  var blocked = asked.quiet === "blocked" || asked.lower === "blocked";
  var loading = asked.quiet === "loading" || asked.lower === "loading";
  var lowerable = !staged.held && asked.lower === "allowed";
  var offered = (!staged.quiet && asked.quiet === "allowed") || lowerable;
  return h(
    Panel,
    {
      className: "petasos-rule-helper",
      title: "Rule",
      description: "The settings below decide what this rule does.",
      actions: h(Btn, { ghost: true, onClick: props.onClose }, "Close"),
    },
    h(KeyValues, {
      rows: [
        ["Rule id", h("span", { className: "petasos-idrow" }, h(Ident, null, rule), h(CopyButton, { value: rule, label: "Copy rule id" }))],
        ["Saved", saved.words],
        changed ? ["With your unsaved changes", staged.words] : null,
      ],
    }),
    h(
      "div",
      { className: "petasos-row-actions" },
      staged.quiet || asked.quiet !== "allowed"
        ? null
        : h(Btn, { outlined: true, disabled: props.disabled, onClick: function () { props.onQuiet(rule); } }, "Turn this rule off"),
      !lowerable
        ? null
        : h(Btn, { outlined: true, disabled: props.disabled, onClick: function () { props.onLower(rule); } }, "Report it without blocking"),
      h(
        LinkButton,
        {
          onClick: function () {
            var route = { rule: rule };
            if (props.dirty && props.testable) route.settings = JSON.stringify(draftBody(props.draft));
            go("tryit", route);
          },
        },
        props.dirty && props.testable ? "Test your unsaved changes in Try it" : "Test it in Try it"
      )
    ),
    props.dirty && !props.testable
      ? h("p", { className: "petasos-secondary" }, "Try it would use the saved settings: your unsaved changes have not been checked yet, or need fixing.")
      : null,
    refused.length
      ? h("p", { className: "petasos-secondary", role: "status" }, "These settings do not let this rule be " + refused.join(" or ") + ".")
      : null,
    staged.floor ? h("p", { className: "petasos-secondary" }, staged.floor) : null,
    loading ? h("p", { className: "petasos-secondary", role: "status" }, "Checking what can be changed for this rule…") : null,
    blocked && !loading
      ? h(
          "p",
          { className: "petasos-secondary", role: "status" },
          "Another unsaved change needs fixing before Petasos can say what is allowed for this rule. Use “Go to it” in the bar above."
        )
      : null,
    unknown && !loading
      ? h(
          "p",
          { className: "petasos-secondary", role: "status" },
          "Petasos could not be asked what can be changed for this rule. ",
          h(Btn, { ghost: true, compact: true, onClick: function () { retryState[1](retryState[0] + 1); } }, "Try again")
        )
      : null,
    offered ? h("p", { className: "petasos-secondary" }, "Not saved until you press Save.") : null
  );
}

function ChangeSheet(props) {
  var catalog = props.catalog;
  var preview = props.preview;
  var draft = props.draft;
  var stored = catalog.stored || {};
  var labels = catalog.labels || {};
  var top = [];
  if (draft.enabled !== undefined && draft.enabled !== stored.enabled)
    top.push([labels.enabled || "Protection", stored.enabled === false ? "Paused" : "On", draft.enabled ? "On" : "Paused"]);
  if (draft.role !== undefined && draft.role !== stored.role)
    top.push([labels.role || "Job", roleLabel(catalog, stored.role), roleLabel(catalog, draft.role)]);
  if (draft.level !== undefined && draft.level !== stored.level)
    top.push([labels.level || "Strictness", levelLabel(catalog, stored.level), levelLabel(catalog, draft.level)]);
  var changes = (preview && preview.changes) || [];
  return h(
    "div",
    {
      id: "petasos-change-sheet",
      onKeyDown: function (event) {
        if (event.key === "Escape") props.onClose();
      },
    },
    h(
      Panel,
      {
        className: "petasos-sheet",
        title: "What will change",
        titleId: "petasos-sheet-title",
        description: draft.enabled === false ? "Pausing applies from the agent's next tool call." : (preview && preview.applies) || "",
        actions: h(Btn, { ghost: true, onClick: props.onClose, "aria-label": "Close the list of changes" }, "Close"),
      },
      top.length
        ? h(
            "ul",
            { className: "petasos-changes" },
            top.map(function (item) {
              return h(
                "li",
                { key: item[0], className: "petasos-change" },
                h("p", { className: "petasos-change-name" }, item[0]),
                h("p", { className: "petasos-change-values" }, h("span", { className: "petasos-before" }, item[1]), h("span", { className: "petasos-arrow", "aria-hidden": true }, " → "), h("span", { className: "sr-only" }, " becomes "), h("strong", null, item[2]))
              );
            })
          )
        : null,
      h(ChangeList, {
        catalog: catalog,
        rows: catalog.settings,
        changes: changes,
        stored: stored,
        after: preview && preview.stored,
        label: "Settings that would change",
        sharedApplies: draft.enabled === false ? "" : (preview && preview.applies) || "",
        empty: top.length ? "No other setting changes." : "These edits leave every value as it was.",
      })
    )
  );
}

function settingsSection(params) {
  if (params.path) return topOf({ path: params.path }) || "general";
  return params.changed ? "changed" : params.section || (params.rule ? "rules" : "basics");
}

function Settings(props) {
  var catalog = props.catalog;
  var params = props.route.params;
  var draft = props.draft || EMPTY_DRAFT;
  var setDraft = props.setDraft;
  var textsState = useState({});
  var texts = textsState[0];
  var setTexts = textsState[1];
  var localErrorsState = useState({});
  // A preview is kept with the draft it describes; only a matching one may be reviewed or saved.
  var previewState = useState(null);
  var preview = previewState[0] ? previewState[0].body : null;
  var previewRetryState = useState(0);
  var saveErrorState = useState(null);
  var focusPathState = useState(null);
  var discardedState = useState(null);
  var savedState = useState(null);
  var expertState = useState(false);
  var searchState = useState("");
  var sectionState = useState(settingsSection(params));
  var section = sectionState[0];
  var resetState = useState(null);
  var reviewState = useState(params.review === "1");
  var reviewing = reviewState[0];
  var toolbarRef = useRef(null);
  var lastReset = useRef(null);
  // After a reset the Reset control is gone, so focus goes to the setting it belonged to.
  var rememberResetOpener = useReturnFocus(Boolean(resetState[0]), function () {
    var path = lastReset.current;
    return path && path !== "*" && document.getElementById(fieldId(path)) ? fieldId(path) : "petasos-settings-search";
  });

  var empty = draftIsEmpty(draft);
  // The draft and the saved settings it would change: a preview describes exactly this pair.
  var draftKey = JSON.stringify([draftBody(draft), catalog && catalog.stored]);

  useEffect(
    function () {
      if (empty) {
        previewState[1](null);
        reviewState[1](false);
        return;
      }
      var live = true;
      var key = draftKey;
      var timer = window.setTimeout(function () {
        call("/settings/preview", { method: "POST", body: draftBody(draft) })
          .then(function (body) {
            if (live) previewState[1]({ key: key, body: body });
          })
          .catch(function (failure) {
            if (live) previewState[1]({ key: key, failed: failure, body: preview });
          });
      }, 250);
      return function () {
        live = false;
        window.clearTimeout(timer);
      };
    },
    [draftKey, previewRetryState[0]]
  );
  var previewCurrent = Boolean(previewState[0] && previewState[0].key === draftKey && !previewState[0].failed && previewState[0].body);
  var previewFailed = previewState[0] && previewState[0].key === draftKey ? previewState[0].failed : null;

  useEffect(
    function () {
      sectionState[1](settingsSection(params));
    },
    [params.path, params.section, params.changed, params.rule]
  );
  // Typed text is kept only for settings that are still staged or still wrong.
  useEffect(
    function () {
      setTexts(function (held) {
        var kept = Object.create(null);
        Object.keys(held).forEach(function (path) {
          if (hasIn(draft.overrides, path) || localErrorsState[0][path]) kept[path] = held[path];
        });
        return Object.keys(kept).length === Object.keys(held).length ? held : kept;
      });
    },
    [draftKey]
  );
  // "Fix the marked setting": open its section, then put focus on it.
  useEffect(
    function () {
      var path = focusPathState[0];
      if (!path) return;
      var field = document.getElementById(fieldId(path));
      if (!field) return;
      focusPathState[1](null);
      revealInView(field, "center");
      field.focus({ preventScroll: true });
    },
    [focusPathState[0], section]
  );
  useEffect(
    function () {
      if (!params.path) return;
      var target = document.getElementById("petasos-row-" + params.path);
      if (target) revealInView(target, "center");
    },
    [params.path, section, Boolean(catalog)]
  );

  if (props.pending) {
    // The notice above this view explains the unconfirmed change and offers Check again.
    return h(
      Panel,
      { title: "Settings" },
      h(
        "p",
        { role: "status" },
        "Settings are not shown while a change is unconfirmed: what this page last read may no longer be what is saved. Use Check again, above."
      ),
      empty ? null : h("p", { className: "petasos-secondary" }, "Your unsaved changes are kept.")
    );
  }
  if (!catalog && props.catalogFailure) {
    return h(
      Panel,
      { title: "Settings" },
      h(
        Notice,
        {
          tone: "destructive",
          title: "The settings could not be loaded",
          action: h(Btn, { onClick: props.onRetryCatalog }, "Try again"),
        },
        h("p", null, props.catalogFailure.message),
        empty ? null : h("p", null, "Your unsaved changes are kept.")
      )
    );
  }
  if (!catalog) {
    return h(Panel, { title: "Settings" }, h("p", { className: "petasos-help", role: "status" }, "Loading settings…"));
  }

  var savedRows = catalog.settings || [];
  // The entries of a mapping setting that the person saved, without the job's.
  function mineOf(row) {
    var held = getIn((catalog.stored && catalog.stored.overrides) || {}, row.path);
    return isPlain(held) ? held : {};
  }
  // Until a preview of this exact draft arrives, a staged value is shown as typed and nothing derived from it is.
  var rows =
    previewCurrent && preview.settings && preview.valid
      ? preview.settings
      : savedRows.map(function (row) {
          if (!hasIn(draft.overrides, row.path)) return row;
          var staged = getIn(draft.overrides, row.path);
          if (isMapping(row)) staged = mappingNow(row.inherited, mineOf(row), staged, removedIn(draft, row.path));
          return Object.assign({}, row, { value: staged, origin: "override" });
        });
  var savedBy = rowsByPath(savedRows);
  var changeBy = Object.create(null);
  ((previewCurrent && preview.changes) || []).forEach(function (change) {
    changeBy[change.path] = change;
  });
  var problems = Object.create(null);
  ((previewCurrent && preview.problems) || []).forEach(function (problem) {
    problems[String(problem.path).replace(/^overrides\./, "")] = problem.message;
  });
  var saveError = saveErrorState[0];
  if (saveError && saveError.path) {
    problems[String(saveError.path).replace(/^overrides\./, "")] = saveError.message;
  }
  Object.keys(localErrorsState[0]).forEach(function (path) {
    problems[path] = localErrorsState[0][path];
  });

  var lockedInfo = catalog.locked || { stored: [], settings: [] };
  var lockedAll = props.locked || (lockedInfo.stored || []).indexOf("overrides") >= 0;
  var stored = catalog.stored || {};
  var labels = catalog.labels || {};
  var help = catalog.help || {};
  var sections = sectionsByPath(catalog);

  function stage(path, value) {
    discardedState[1](null);
    var next = clone(draft);
    next.overrides = next.overrides || {};
    setIn(next.overrides, path, value);
    setDraft(next);
    saveErrorState[1](null);
    savedState[1](null);
  }
  function stageEntries(path, patch, removed) {
    if (!Object.keys(patch).length && !removed.length) {
      if (hasIn(draft.overrides, path)) unstage(path);
      return;
    }
    discardedState[1](null);
    var next = clone(draft);
    next.overrides = next.overrides || {};
    setIn(next.overrides, path, patch);
    setRemoved(next, path, removed);
    setDraft(next);
    saveErrorState[1](null);
    savedState[1](null);
  }
  function unstage(path) {
    var next = clone(draft);
    removeIn(next.overrides || {}, path);
    setRemoved(next, path, []);
    setDraft(next);
    var t = Object.assign({}, texts);
    delete t[path];
    setTexts(t);
    var errors = Object.assign({}, localErrorsState[0]);
    delete errors[path];
    localErrorsState[1](errors);
  }
  function stageTop(key, value) {
    discardedState[1](null);
    var next = clone(draft);
    if (value === stored[key] && !props.saving) delete next[key];
    else next[key] = value;
    setDraft(next);
    savedState[1](null);
  }
  function onText(row, text) {
    var t = Object.assign({}, texts);
    t[row.path] = text;
    setTexts(t);
    var errors = Object.assign({}, localErrorsState[0]);
    try {
      stage(row.path, parseFor(row, text));
      delete errors[row.path];
    } catch (_e) {
      errors[row.path] = 'This needs to be JSON, for example {"name": "value"}.';
    }
    localErrorsState[1](errors);
  }
  function discard() {
    discardedState[1]({ draft: draft, texts: texts, errors: localErrorsState[0] });
    setDraft(EMPTY_DRAFT);
    setTexts({});
    localErrorsState[1]({});
    saveErrorState[1](null);
    reviewState[1](false);
  }
  function afterWrite(body, message) {
    savedState[1]({ at: Date.now(), message: message, restart: (body && body.restart) || [] });
    reviewState[1](false);
  }
  var DRAFT_NOTES = {
    unknown: "Your draft is still here. Refresh to check what is saved before you save again.",
    other: "Your changes are still here, not saved.",
  };
  // Only what was sent is cleared: an edit made while the save was in flight stays staged.
  function save() {
    if (props.saving || !previewCurrent) return;
    var sent = clone(draftBody(draft));
    saveErrorState[1](null);
    props
      .onWrite(
        function () {
          return writeSettings(sent, preview && preview.applies);
        },
        "Save settings",
        DRAFT_NOTES,
        sent
      )
      .then(function (result) {
        afterWrite(result.settings, result.message);
      })
      .catch(function (failure) {
        if (failure.path) saveErrorState[1](failure);
        reviewState[1](false);
        if (toolbarRef.current) revealInView(toolbarRef.current, "start");
      });
  }
  function reset(path) {
    if (props.saving) return;
    var row = path === "*" ? null : savedBy[path];
    props
      .onWrite(
        function () {
          return resetSettings(path);
        },
        path === "*" ? "Reset every setting you set" : "Reset " + rowLabel(row || { path: path })
      )
      .then(function (result) {
        afterWrite(result.settings, result.message);
      })
      .catch(function () {})
      .finally(function () {
        resetState[1](null);
      });
  }
  function quietRule(rule) {
    var current = hasIn(draft.overrides, "rules.suppress")
      ? draft.overrides.rules.suppress
      : (savedBy["rules.suppress"] && savedBy["rules.suppress"].value) || [];
    if (current.indexOf(rule) >= 0) return;
    stage("rules.suppress", current.concat([rule]));
    var t = Object.assign({}, texts);
    t["rules.suppress"] = current.concat([rule]).join("\n");
    setTexts(t);
  }
  function lowerRule(rule) {
    stageEntries("rules.severity_overrides", loweredIn(draft, rule), removedIn(draft, "rules.severity_overrides"));
  }

  function pickSection(key) {
    searchState[1]("");
    sectionState[1](key);
    if (key === "changed") go("settings", { changed: "1" });
    else if (params.changed) go("settings", { section: key });
  }
  var expert = expertState[0];
  var search = searchState[0].trim().toLowerCase();
  var tops = [""];
  (catalog.sections || []).forEach(function (item) {
    if (item.path.indexOf(".") < 0 && tops.indexOf(item.path) < 0) tops.push(item.path);
  });
  function visible(row) {
    if (!expert && row.audience === "expert" && !hasIn(draft.overrides, row.path) && savedBy[row.path] && savedBy[row.path].origin !== "override") return false;
    if (!search) return true;
    return (row.path + " " + row.help + " " + rowLabel(row)).toLowerCase().indexOf(search) >= 0;
  }
  var counts = Object.create(null);
  var changed = Object.create(null);
  var hidden = Object.create(null);
  rows.forEach(function (row) {
    var top = topOf(row);
    if (visible(row)) counts[top] = (counts[top] || 0) + 1;
    else if (!search) hidden[top] = (hidden[top] || 0) + 1;
    var s = savedBy[row.path];
    if ((s && s.origin === "override") || hasIn(draft.overrides, row.path)) changed[top] = (changed[top] || 0) + 1;
  });

  function sectionLabel(top) {
    if (!top) return "General";
    return (sections[top] && sections[top].label) || top;
  }

  var changedRows = rows.filter(function (row) {
    return differs(row) || hasIn(draft.overrides, row.path);
  });
  var navItems = [
    { key: "basics", label: "Basics", count: 3 },
    { key: "changed", label: "Changed from default", count: changedRows.length },
  ].concat(
    tops.map(function (top) {
      return { key: top || "general", label: sectionLabel(top), count: counts[top] || 0, changed: changed[top] || 0 };
    })
  );
  var changedView = !search && section === "changed";
  var activeTop = section === "basics" || section === "changed" ? null : section === "general" ? "" : section;
  var shown = search
    ? rows.filter(visible)
    : changedView
      ? changedRows
      : activeTop === null
        ? []
        : rows.filter(function (row) {
            return topOf(row) === activeTop && visible(row);
          });

  var groups = [];
  shown.forEach(function (row) {
    var last = groups[groups.length - 1];
    if (!last || last.section !== row.section) groups.push({ section: row.section, rows: [row] });
    else last.rows.push(row);
  });

  function renderRow(row) {
    var saved = savedBy[row.path];
    var staged = hasIn(draft.overrides, row.path);
    var text = row.path in texts ? texts[row.path] : textFor(row, row.value);
    var lockedHere = (lockedInfo.settings || []).indexOf(row.path) >= 0;
    var problem = problems[row.path];
    var consequences = (previewCurrent && preview.valid && preview.consequences) || (empty ? catalog.consequences : null) || {};
    return h(FieldRow, {
      consequence: row.value === "on" ? consequences[row.path] : null,
      key: row.path,
      catalog: catalog,
      row: row,
      saved: saved,
      staged: staged,
      change: changeBy[row.path],
      value: row.value,
      text: text,
      error: problem ? fieldProblem(row, row.path in texts ? texts[row.path] : undefined, problem) : null,
      disabled: lockedAll || lockedHere,
      lockedHere: lockedHere,
      mine: isMapping(row) ? mineOf(row) : null,
      patch: isMapping(row) ? getIn(draft.overrides, row.path) : null,
      removed: removedIn(draft, row.path),
      onEntries: function (patch, removed) {
        stageEntries(row.path, patch, removed);
      },
      onValue: function (value) {
        stage(row.path, value);
      },
      onText: function (value) {
        onText(row, value);
      },
      onUnstage: function () {
        unstage(row.path);
      },
      onProblem: function (message) {
        localErrorsState[1](function (held) {
          if ((held[row.path] || null) === message) return held;
          var next = Object.assign({}, held);
          if (message) next[row.path] = message;
          else delete next[row.path];
          return next;
        });
      },
      onReset: function () {
        rememberResetOpener();
        lastReset.current = row.path;
        resetState[1](row.path);
      },
    });
  }

  var lockedStored = lockedInfo.stored || [];
  var enabledNow = draft.enabled !== undefined ? draft.enabled : stored.enabled !== false;
  var roleNow = draft.role || stored.role;
  var levelNow = draft.level || stored.level;
  var overrideCount = savedRows.filter(function (row) {
    return row.origin === "override";
  }).length;
  var secrets = catalog.secrets || {};
  var statusSecrets = props.status.secrets || {};
  var sessionSecret = statusSecrets.session_secret === "unknown" ? "unknown" : secrets.session_secret;
  var hashKey = statusSecrets.hash_key === "unknown" ? "unknown" : secrets.hash_key;
  var sessionCheck = props.detailsCurrent && ((props.status.doctor && props.status.doctor.checks) || []).filter(function (check) {
    return check.id === "session_secret";
  })[0];
  var basics = h(
    Panel,
    {
      title: "Basics",
      description: "The choices most people make. Everything else starts from these.",
    },
    h(Field, {
      id: "petasos-basic-enabled",
      label: labels.enabled || "Protection",
      path: "enabled",
      help: help.enabled,
      inline: true,
      control: h(Switch, {
        id: "petasos-basic-enabled",
        checked: enabledNow,
        disabled: props.locked || lockedStored.indexOf("enabled") >= 0,
        labelledBy: "petasos-basic-enabled-label",
        describedBy: "petasos-basic-enabled-help",
        onChange: function (value) {
          stageTop("enabled", value);
        },
      }),
    }, h(
      "p",
      { className: "petasos-provenance" },
      enabledNow ? "On" : "Paused",
      draft.enabled !== undefined && draft.enabled !== (stored.enabled !== false) ? h(Fragment, null, h("span", { className: "petasos-dot", "aria-hidden": true }, " · "), h("strong", { className: "petasos-staged-word" }, "Changed, not saved")) : null
    )),
    h(Field, {
      id: "petasos-basic-role",
      label: labels.role || "Job",
      path: "role",
      help: help.role,
      control: h(
        Fragment,
        null,
        h(Pick, {
          id: "petasos-basic-role",
          value: roleNow,
          disabled: props.locked || lockedStored.indexOf("role") >= 0,
          describedBy: "petasos-basic-role-help",
          onChange: function (value) {
            stageTop("role", value);
          },
          options: (catalog.roles || []).map(function (role) {
            return { value: role.name, label: role.label || role.name };
          }),
        }),
        h("p", { className: "petasos-help petasos-gap-above" }, (roleOf(catalog, roleNow) || {}).description)
      ),
    }),
    h(Field, {
      id: "petasos-basic-level",
      label: labels.level || "Strictness",
      path: "level",
      help: help.level,
      control: h(
        Fragment,
        null,
        h(Pick, {
          id: "petasos-basic-level",
          value: levelNow,
          disabled: props.locked || lockedStored.indexOf("level") >= 0,
          describedBy: "petasos-basic-level-help",
          onChange: function (value) {
            stageTop("level", value);
          },
          options: (catalog.levels || []).map(function (level) {
            return { value: level.name, label: level.label || level.name };
          }),
        }),
        h("p", { className: "petasos-help petasos-gap-above" }, (levelOf(catalog, levelNow) || {}).description)
      ),
    }),
    h(KeyValues, {
      rows: [
        [labels.overrides || "Your changes", overrideCount ? plural(overrideCount, "setting") + " set by you, on top of the job and strictness." : "None. The job and strictness decide every setting."],
        [
          "Session secret",
          !props.detailsCurrent
            ? "The current signing state could not be confirmed. Check the protection state again."
            : sessionSecret !== "set" && sessionSecret !== "unset"
              ? "Not known. The secrets could not be checked through Hermes."
              : sessionSecret === "unset"
                ? "Not set. Activity records are not signed."
                : props.status.record_signing && props.status.record_signing.signed
                ? "Set and usable. New activity records are signed; Activity shows whether each one still matches."
                : sessionCheck && (sessionCheck.status === "warn" || sessionCheck.status === "fail")
                  ? h(
                      Fragment,
                      null,
                      "Set, but Petasos cannot make a signing key from it, so records are not signed. To see what is wrong with it, run:",
                      h(Command, { value: props.status.record_signing.doctor_command })
                    )
                  : "Set. Petasos has not confirmed whether it can sign new activity records.",
        ],
        ["Hash key", hashKey === "set" ? "Set." : hashKey === "unset" ? "Not set. Only needed to hide personal details as fingerprints." : "Not known. The secrets could not be checked through Hermes."],
      ],
    }),
    h("p", { className: "petasos-help" }, "Hermes holds the session secret and hash key. Set them in Hermes's settings form for Petasos. They are never shown here."),
    overrideCount && !lockedAll
      ? h(
          "div",
          { className: "petasos-row-actions" },
          h(Btn, { outlined: true, onClick: function () { rememberResetOpener(); lastReset.current = "*"; resetState[1]("*"); } }, "Reset all " + plural(overrideCount, "setting") + " you set")
        )
      : null
  );

  var changeCount = previewCurrent && preview.changes ? preview.changes.length : 0;
  var topChanges = ["enabled", "role", "level"].filter(function (key) {
    return draft[key] !== undefined && draft[key] !== stored[key];
  }).length;
  var invalid = (previewCurrent && preview.valid === false) || Object.keys(localErrorsState[0]).length > 0;
  var resetPath = resetState[0];
  var resetRow = resetPath && resetPath !== "*" ? savedBy[resetPath] : null;

  var staged = changeCount + topChanges;
  var toolbar = h(
    "div",
    { className: cn("petasos-settings-toolbar", !empty && "petasos-toolbar-staged"), role: "toolbar", "aria-label": "Settings", ref: toolbarRef },
    h(
      "div",
      { className: "petasos-search" },
      h(Icon, { name: "search", className: "petasos-search-icon" }),
      h(C.Input, {
        type: "search",
        id: "petasos-settings-search",
        placeholder: "Search settings",
        "aria-label": "Search settings",
        value: searchState[0],
        onChange: function (e) {
          searchState[1](e.target.value);
        },
      })
    ),
    h(
      "div",
      { className: "petasos-inline-switch" },
      h(Switch, { id: "petasos-expert", checked: expert, labelledBy: "petasos-expert-label", onChange: expertState[1] }),
      h("span", { id: "petasos-expert-label" }, "Show rarely needed settings")
    ),
    h(
      "div",
      { className: "petasos-savebox" },
      empty
        ? h("span", { className: "petasos-secondary", role: "status" }, "No unsaved changes")
        : previewFailed
          ? h(
              "span",
              { className: "petasos-secondary petasos-strong", role: "status" },
              "These changes could not be checked. ",
              h(Btn, { ghost: true, compact: true, onClick: function () { previewRetryState[1](previewRetryState[0] + 1); } }, "Try again")
            )
          : invalid
          ? h(
              "span",
              { className: "petasos-secondary petasos-strong", role: "status" },
              "One setting to fix first. ",
              h(
                Btn,
                {
                  outlined: true,
                  compact: true,
                  onClick: function () {
                    var path = Object.keys(problems)[0];
                    if (!path) return;
                    searchState[1]("");
                    sectionState[1](topOf({ path: path }) || "general");
                    focusPathState[1](path);
                  },
                },
                "Go to it"
              )
            )
          : previewCurrent
            ? h(
                "button",
                {
                  type: "button",
                  className: "petasos-changecount",
                  "aria-expanded": reviewing,
                  "aria-controls": "petasos-change-sheet",
                  onClick: function () {
                    reviewState[1](!reviewing);
                    // The list opens at the top of the view, which can be scrolled away.
                    if (!reviewing)
                      window.setTimeout(function () {
                        revealInView(document.getElementById("petasos-change-sheet"), "start");
                      }, 0);
                  },
                },
                "Review " + plural(staged, "unsaved change"),
                h(Icon, { name: "chevron", size: 14, className: "petasos-changecount-chevron" })
              )
            : h("span", { className: "petasos-secondary", role: "status" }, "Checking changes…"),
      empty
        ? null
        : h(
            Btn,
            {
              outlined: true,
              onClick: discard,
              disabled: props.saving,
              title: props.saving ? "Wait for the save in progress to finish" : undefined,
              "aria-label": "Discard all unsaved changes",
            },
            "Discard all"
          ),
      empty
        ? null
        : h(
            Btn,
            {
              outlined: true,
              disabled: invalid || !previewCurrent,
              title: invalid ? "Fix the marked setting first" : undefined,
              onClick: function () {
                go("tryit", { settings: JSON.stringify(draftBody(draft)) });
              },
            },
            "Try it first"
          ),
      h(
        Btn,
        {
          disabled: empty || invalid || !previewCurrent || lockedAll || props.saving,
          onClick: save,
        },
        props.saving ? "Saving…" : "Save"
      )
    )
  );
  var sheet =
    reviewing && previewCurrent && !invalid && !empty
      ? h(ChangeSheet, {
          catalog: catalog,
          preview: preview,
          draft: draft,
          onClose: function () {
            reviewState[1](false);
          },
        })
      : null;

  var saved = savedState[0];

  return h(
    "div",
    { className: "petasos-stack petasos-settings" },
    toolbar,
    sheet,
    saved
      ? h(
          "div",
          { className: "petasos-saved" },
          h(
            Notice,
            {
              tone: "success",
              title: "Saved at " + clockTime(saved.at),
              action: h(Btn, { ghost: true, onClick: function () { savedState[1](null); } }, "Dismiss"),
            },
            h("p", null, saved.message.replace(/^Saved\. /, ""))
          )
        )
      : null,
    discardedState[0] && empty
      ? h(
          Notice,
          {
            tone: "info",
            title: "Unsaved changes discarded",
            action: h(
              Btn,
              {
                outlined: true,
                onClick: function () {
                  setDraft(discardedState[0].draft);
                  setTexts(discardedState[0].texts);
                  localErrorsState[1](discardedState[0].errors);
                  discardedState[1](null);
                },
              },
              "Undo"
            ),
          },
          "Nothing was saved. Undo puts the changes back as they were."
        )
      : null,
    props.catalogFailure
      ? h(
          Notice,
          {
            tone: "warning",
            title: "The settings could not be re-read",
            action: h(Btn, { ghost: true, onClick: props.onRetryCatalog }, "Try again"),
          },
          "The saved values shown here were read at " + (props.catalogReadAt ? clockTime(props.catalogReadAt) : "an earlier time") + " and may have changed since. " + props.catalogFailure.message
        )
      : null,
    lockedAll
      ? h(
          Notice,
          { tone: "warning", title: "Locked by your administrator" },
          props.lockedMessage || "These settings are fixed in Hermes's managed configuration. You can read them here and change them there."
        )
      : (lockedInfo.settings || []).length || lockedStored.length
        ? h(Notice, { tone: "info", title: "Some settings are locked by your administrator" }, "They are marked below and cannot be changed here.")
        : null,
    catalog.valid === false
      ? h(
          Notice,
          { tone: "destructive", strong: true, title: "The saved settings have a mistake, so Petasos is not using them" },
          (catalog.problems || []).map(function (problem) {
            return h("p", { key: problem.path }, h(Mono, null, problem.path), " ", problem.message);
          })
        )
      : null,
    params.rule
      ? h(RuleHelper, {
          catalog: catalog,
          rule: params.rule,
          rows: rows,
          rowsStored: previewCurrent && preview.settings && preview.valid ? preview.stored : stored,
          savedRows: savedRows,
          dirty: !empty,
          draft: draft,
          draftInvalid: invalid,
          testable: previewCurrent && !invalid,
          stored: stored,
          disabled: lockedAll,
          onQuiet: quietRule,
          onLower: lowerRule,
          onClose: function () {
            go("settings");
          },
        })
      : null,
    h(
      "div",
      { className: "petasos-settings-body" },
      h(Choice, {
        id: "petasos-section-pick",
        className: "petasos-section-pick",
        label: "Section",
        value: search ? "" : section,
        placeholder: "Search results",
        options: navItems.map(function (item) {
          return { value: item.key, label: item.label + " (" + item.count + ")" + (item.changed ? " · changed" : "") };
        }),
        onChange: pickSection,
      }),
      h(
        "nav",
        { className: "petasos-sections", "aria-label": "Settings sections" },
        h("p", { className: "petasos-sections-title" }, "Sections"),
        navItems.map(function (item) {
          var active = !search && section === item.key;
          return h(
            "button",
            {
              key: item.key,
              type: "button",
              className: cn("petasos-section", active && "petasos-section-on"),
              "aria-current": active ? "page" : undefined,
              onClick: function () {
                pickSection(item.key);
              },
            },
            h("span", { className: "petasos-section-name" }, item.label),
            item.changed ? h("span", { className: "petasos-section-changed", title: item.changed + " set by you or changed" }, "●", h("span", { className: "sr-only" }, item.changed + " changed")) : null,
            h("span", { className: "petasos-section-count" }, String(item.count))
          );
        })
      ),
      h(
        "div",
        { className: "petasos-settings-main" },
        !search && section === "basics"
          ? basics
          : h(
              Panel,
              {
                title: search ? "Matching settings" : changedView ? "Changed from default" : sectionLabel(activeTop),
                description: search
                  ? plural(shown.length, "setting") + " match."
                  : changedView
                    ? "Every setting whose value is not its default, whoever changed it."
                    : (sections[activeTop] || {}).help || "Settings that apply everywhere.",
                actions: h(Tag, null, plural(shown.length, "field")),
              },
              groups.length
                ? groups.map(function (group, index) {
                    var sub = group.section !== activeTop && group.section;
                    var info = sub ? sections[group.section] || {} : null;
                    // A section's rows can resume after a nested group, so its name alone is not a unique key.
                    return h(
                      "div",
                      { key: (group.section || "root") + ":" + index, className: "petasos-group" },
                      sub
                        ? h(
                            "div",
                            { className: "petasos-group-head" },
                            h("span", { className: "petasos-group-name" }, info.label || group.section),
                            h("span", { className: "petasos-group-rule", "aria-hidden": true })
                          )
                        : null,
                      sub && info.help ? h("p", { className: "petasos-help" }, info.help) : null,
                      group.rows.map(renderRow)
                    );
                  })
                : changedView
                  ? h(Empty, { title: "Every setting is at its default", icon: "check" })
                  : h(Empty, { title: "No settings match", icon: "search" }, "Clear the search, or show rarely needed settings."),
              !search && hidden[activeTop]
                ? h(
                    "p",
                    { className: "petasos-help petasos-end" },
                    plural(hidden[activeTop], "rarely needed setting") + " hidden. ",
                    h(Btn, { ghost: true, compact: true, onClick: function () { expertState[1](true); } }, "Show them")
                  )
                : null
            )
      )
    ),
    h(C.ConfirmDialog, {
      open: Boolean(resetPath),
      title: resetPath === "*" ? "Reset every setting you set?" : "Reset this setting?",
      description:
        resetPath === "*"
          ? "All " + plural(overrideCount, "setting") + " you set go back to what the job, the strictness or the default gives. This saves now."
          : resetRow && resetRow.reset_to
            ? rowLabel(resetRow) +
              ": " +
              (sameValue(resetRow.value, resetRow.reset_to.value)
                ? "stays " +
                  showValue(resetRow.value, resetRow) +
                  " for now, and from then on follows " +
                  originWords(resetRow.reset_to.origin, stored, catalog) +
                  " instead of your setting"
                : showValue(resetRow.value, resetRow) +
                  " becomes " +
                  showValue(resetRow.reset_to.value, resetRow) +
                  " (" +
                  originWords(resetRow.reset_to.origin, stored, catalog) +
                  ")") +
              ". This saves now. " +
              (resetRow.restart
                ? "An agent started from now on uses this. An agent already running keeps the previous value until it restarts."
                : "It applies from the agent's next tool call.")
            : "This setting goes back to what the job, the strictness or the default gives. This saves now.",
      confirmLabel: "Reset",
      cancelLabel: "Keep it",
      onCancel: function () {
        resetState[1](null);
      },
      onConfirm: function () {
        reset(resetPath);
      },
    })
  );
}
