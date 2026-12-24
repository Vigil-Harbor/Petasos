
// See docs/architecture/rationale.md, "Dashboard source packaging".
var COMMAND_TOOL = "terminal";

// What the agent would do with the text. Each names the check a live agent would get.
var USES = {
  read: { label: "Reads it", other: "If the agent only read this text", unseen: "reads it", mode: "text", direction: "inbound", help: "As if it came from a web page, a file or a tool's output." },
  write: { label: "Writes it", other: "If the agent wrote this text instead", unseen: "writes it", mode: "text", direction: "outbound", help: "As if the agent were putting it in a file. To check a message it sends, use Calls a tool." },
  command: { label: "Runs it", other: "If the agent ran this as a command instead", unseen: "runs it as a command", mode: "command", help: "As a shell command. A path like ./notes counts from the folder this dashboard runs in. An agent started with --yolo, which skips Hermes's questions, can get another answer." },
  tool: { label: "Calls a tool", mode: "tool", help: "You name the tool and write its arguments as JSON." },
};

function useOf(mode, direction) {
  return mode === "text" ? (direction === "outbound" ? "write" : "read") : mode;
}

function exampleIn(list, id) {
  return (list || []).filter(function (item) {
    return item.id === id;
  })[0];
}

function inputOf(example) {
  if (!example) return null;
  if (example.kind === "tool") {
    var args = example.arguments || {};
    // A shell command is one line of text, so it goes in the same box as any other text.
    if (example.tool === COMMAND_TOOL && Object.keys(args).length === 1 && typeof args.command === "string") {
      return { mode: "command", text: args.command };
    }
    // What goes into a file is text too. It stays in the box when the person picks another use.
    if (example.tool === "write_file" && typeof args.content === "string") {
      return { mode: "text", text: args.content, direction: "outbound" };
    }
    return { mode: "tool", tool: example.tool, args: JSON.stringify(example.arguments || {}, null, 2) };
  }
  return { mode: "text", text: example.text, direction: example.direction || "inbound" };
}

function Marked(props) {
  // Offsets from the API count characters, so the text is cut by code point.
  var points = Array.from(props.text || "");
  var text = {
    length: points.length,
    slice: function (start, end) {
      return points.slice(start, end).join("");
    },
  };
  var spans = (props.findings || [])
    .map(function (finding, index) {
      return finding.span ? { start: finding.span.start, end: finding.span.end, n: index + 1 } : null;
    })
    .filter(function (span) {
      return span && span.end > span.start && span.start < text.length;
    })
    .sort(function (a, b) {
      return a.start - b.start;
    });
  var parts = [];
  var cursor = 0;
  spans.forEach(function (span) {
    if (span.start < cursor) return; // overlapping: the first one wins
    if (span.start > cursor) parts.push(text.slice(cursor, span.start));
    parts.push(
      h(
        "mark",
        { key: "m" + span.n + "-" + span.start, className: "petasos-mark", title: "Finding " + span.n },
        h("sup", { className: "petasos-mark-n", "aria-label": "finding " + span.n }, String(span.n)),
        text.slice(span.start, Math.min(span.end, text.length))
      )
    );
    cursor = Math.min(span.end, text.length);
  });
  if (cursor < text.length) parts.push(text.slice(cursor));
  // In a long text the first match can sit below the visible part of the box.
  var box = useRef(null);
  var firstAt = spans.length ? spans[0].start : -1;
  useEffect(
    function () {
      var first = box.current && box.current.querySelector("mark");
      if (first) box.current.scrollTop = Math.max(0, first.offsetTop - box.current.offsetTop - 24);
    },
    [props.text, firstAt]
  );
  return h("pre", { className: "petasos-marked", "aria-label": props.label, ref: box, tabIndex: 0 }, parts);
}

function FindingList(props) {
  var findings = props.findings || [];
  return h(
    "ol",
    { className: "petasos-findings" },
    findings.map(function (finding, index) {
      var syntactic = String(finding.rule).indexOf("petasos.syntactic.") === 0;
      return h(
        "li",
        { key: finding.rule + "-" + index, className: "petasos-finding" },
        h("span", { className: "petasos-finding-n", "aria-hidden": true }, String(index + 1)),
        h(
          "div",
          { className: "petasos-finding-body" },
          h(
            "div",
            { className: "petasos-finding-head" },
            h("span", { className: "petasos-finding-sentence" }, finding.sentence),
            h(Severity, { value: finding.severity, label: "Rule severity: " + finding.severity })
          ),
          syntactic
            ? h(
                "div",
                { className: "petasos-row-actions" },
                finding.can_turn_off === false
                  ? h("span", { className: "petasos-secondary" }, "Always on under these settings.")
                  : h(
                      Btn,
                      {
                        outlined: true,
                        disabled: !props.canQuiet,
                        title: props.canQuiet ? undefined : "Not available until the settings load and the trial settings can be read",
                        onClick: function () {
                          props.onQuiet(finding.rule, finding.sentence);
                        },
                      },
                      "Try without this rule"
                    ),
                finding.can_turn_off === false
                  ? null
                  : h(LinkButton, { onClick: function () { go("settings", { rule: finding.rule }); } }, "Rule settings")
              )
            : null
        )
      );
    })
  );
}

function TechnicalFindings(props) {
  var findings = props.findings || [];
  if (!findings.length) return null;
  return h(
    Fragment,
    null,
    h("p", { className: "petasos-label" }, "Rules that matched"),
    h(
      "ol",
      { className: "petasos-tech-findings" },
      findings.map(function (finding, index) {
        return h(
          "li",
          { key: finding.rule + "-" + index },
          h("span", { className: "petasos-finding-n", "aria-hidden": true }, String(index + 1)),
          h(
            "span",
            null,
            h(Ident, null, finding.rule),
            h("span", { className: "petasos-secondary", title: props.confidenceHelp }, " · Match strength " + Math.round((finding.confidence || 0) * 100) + "%"),
            finding.span ? null : h("span", { className: "petasos-secondary" }, " · Not tied to one place in the text")
          )
        );
      })
    ),
    props.confidenceHelp ? h("p", { className: "petasos-secondary" }, props.confidenceHelp) : null
  );
}

function ScannerTakePart(props) {
  return h(
    "ul",
    { className: "petasos-took-part" },
    (props.scanners || []).map(function (row) {
      var operating = row.operating || { code: row.participated ? "checked" : "skipped", label: row.participated ? "Checked" : "Skipped" };
      return h(
        "li",
        { key: row.id },
        h(CheckState, { operating: operating }),
        h("span", { className: "petasos-took-name" }, row.name || row.label),
        row.reason && operating.code !== "checked"
          ? h(
              "span",
              { className: "petasos-secondary" },
              row.link && row.link.href
                ? h("a", { className: "petasos-link", href: row.link.href }, row.reason)
                : row.reason
            )
          : null
      );
    })
  );
}

// The checks of one run in one line, for the fold that lists them.
function checksLine(scanners) {
  var rows = scanners || [];
  var idle = rows.filter(function (row) { return !row.participated; });
  var ran = rows.length - idle.length;
  function all(states) {
    return idle.every(function (row) { return states.indexOf(row.state) >= 0; });
  }
  var why = all(["off"])
    ? "turned off"
    : all(["not_installed"])
      ? "not installed"
      : all(["off", "not_installed"])
        ? "not installed or turned off"
        : "";
  return (
    (ran ? ran : "None") + " of " + plural(rows.length, "check", "checks") + " took part" +
    (idle.length && ran && why ? "; " + idle.length + (idle.length === 1 ? " is " : " are ") + why : "")
  );
}

function argumentText(args) {
  // Finding offsets index string arguments joined by newline.
  return Object.keys(args || {})
    .map(function (key) {
      return typeof args[key] === "string" ? args[key] : null;
    })
    .filter(function (value) {
      return value !== null;
    })
    .join("\n");
}

function lastPart(rule) {
  var text = String(rule || "");
  return text.slice(text.lastIndexOf(".") + 1);
}

function listOf(value) {
  return Array.isArray(value) ? value : [];
}

// Trial settings are data; object internals are never setting names.
function trialKeyProblem(value) {
  var pending = [value];
  while (pending.length) {
    var node = pending.pop();
    if (!node || typeof node !== "object") continue;
    var keys = Object.keys(node);
    for (var i = 0; i < keys.length; i += 1) {
      if (reservedKey(keys[i])) return "The key “" + keys[i] + "” cannot be used in trial settings.";
      if (node[keys[i]] && typeof node[keys[i]] === "object") pending.push(node[keys[i]]);
    }
  }
  return "";
}

// What is wrong with trial settings typed as JSON, or "" when they can be used.
function trialProblem(parsed, known) {
  var unsafe = trialKeyProblem(parsed);
  if (unsafe) return unsafe;
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return "This needs to be a JSON object, in curly braces.";
  // Only section keys are paths; dotted entries inside mapping-valued settings stay literal.
  var maxDepth = known ? Object.keys(known).reduce(function (depth, path) {
    return Math.max(depth, path.split(".").length);
  }, 0) : 2;
  var pending = [{ node: parsed, path: "", depth: 0 }];
  while (pending.length) {
    var item = pending.pop();
    var keys = Object.keys(item.node);
    for (var i = 0; i < keys.length; i += 1) {
      var key = keys[i];
      if (key.indexOf(".") >= 0) return "Write nested settings as nested maps; “" + key + "” is a flat key.";
      var path = item.path ? item.path + "." + key : key;
      if (isPlain(item.node[key]) && !(known && known[path]) && item.depth + 1 < maxDepth) {
        pending.push({ node: item.node[key], path: path, depth: item.depth + 1 });
      }
    }
  }
  var rules = parsed.rules;
  if (rules !== undefined && (!rules || typeof rules !== "object" || Array.isArray(rules))) return "\"rules\" needs to be an object, in curly braces.";
  if (rules && rules.suppress !== undefined) {
    var list = rules.suppress;
    var strings =
      Array.isArray(list) &&
      list.every(function (item) {
        return typeof item === "string";
      });
    if (!strings) return "\"rules.suppress\" needs to be a list of rule ids, in square brackets.";
  }
  return "";
}

// What one run can say about its matches, given whether it finished and whether its list was cut.
// Some settings skip the scan of a tool call. Then an empty list of matches is not a finding.
function unscanned(run) {
  var rows = (run && run.scanners) || [];
  return rows.length > 0 && !rows.some(function (row) {
    return row.participated;
  });
}

function matchWords(run) {
  var count = (run.findings || []).length;
  if (run.timed_out) return count ? plural(count, "match", "matches") + " before the check ran out of time; there may be more" : "no match before the check ran out of time";
  if (run.checks_incomplete) return count ? plural(count, "match", "matches") + " from the checks that finished; one did not finish" : "no match from the checks that finished; one did not finish";
  if (run.findings_omitted) return count + " matches listed and " + run.findings_omitted + " more not listed";
  if (count) return plural(count, "match", "matches");
  if (unscanned(run)) return "not scanned under these settings";
  return ignoredIn(run).length ? "recognised by " + plural(ignoredIn(run).length, "rule") + ", and ignored under these settings" : "no rule matched";
}

function plainCount(run) {
  return (run.findings || []).length > 0 && !run.timed_out && !run.checks_incomplete && !run.findings_omitted;
}

// Rules that recognised the input and that the settings of this run ignore.
function ignoredIn(run) {
  return (run && run.turned_off && run.turned_off.rules) || [];
}

function letThrough(answer) {
  return ["allow", "noticed"].indexOf(answer.outcome.code) >= 0;
}

function IgnoredMatch(props) {
  return h(
    Notice,
    {
      tone: "warning",
      className: "petasos-notice-plain",
      title: (props.live ? "With your live settings, " : "") + (props.allowed ? "Petasos recognised this, but would let it through" : "Petasos also recognised this, but would not act on it"),
    },
    props.ignored.rules.map(function (item) {
      return h(
        "p",
        { key: item.rule },
        item.sentence + " ",
        h(LinkButton, { onClick: function () { go("settings", { rule: item.rule }); } }, "Rule settings")
      );
    }),
    h("p", null, props.ignored.sentence)
  );
}

function trialNames(candidate, catalog) {
  if (!candidate) return [];
  var byPath = rowsByPath(catalog && catalog.settings);
  var names = [];
  if (typeof candidate.enabled === "boolean") names.push(candidate.enabled ? "protection on" : "protection paused");
  if (candidate.role) names.push(roleLabel(catalog, candidate.role) + " job");
  if (candidate.level) names.push(levelLabel(catalog, candidate.level) + " strictness");
  var overrides = candidate.overrides || {};
  var saved = (byPath["rules.suppress"] || {}).value || [];
  var quieted = listOf(getIn(overrides, "rules.suppress")).filter(function (rule) {
    return saved.indexOf(rule) < 0;
  });
  if (quieted.length) {
    names.push(plural(quieted.length, "rule") + " turned off");
  }
  (function walk(node, prefix) {
    Object.keys(node || {}).forEach(function (key) {
      var path = prefix ? prefix + "." + key : key;
      if (path === "rules.suppress") return;
      var value = node[key];
      if (value && typeof value === "object" && !Array.isArray(value) && !byPath[path]) walk(value, path);
      else {
        var gone = removedIn(candidate, path).length;
        var says = [isPlain(value) && !Object.keys(value).length && gone ? "" : showValue(value, byPath[path]), gone ? plural(gone, "entry", "entries") + " removed" : ""];
        names.push(rowLabel(byPath[path] || { path: path }) + ": " + says.filter(Boolean).join(", "));
      }
    });
  })(overrides, "");
  return names;
}

// The first check after Hermes starts loads the extra checks, which can take a minute.
// Until they are loaded the API answers "starting" and nothing has been checked, so the page asks again.
// It says so only while the load is running, so there is no point at which to give up.
var LONG_START_S = 180;
// The longest one answer can take: five seconds for the load, then a check as long as the enforcer
// allows a tool result (65 seconds), and that check again as a scanner that has not loaded meets it.
var TRIAL_TIMEOUT_MS = 150000;

function isStarting(answer) {
  return Boolean(answer && answer.outcome && answer.outcome.code === "starting");
}

function askTrial(request, wanted, onStarting) {
  var began = Date.now();
  function ask() {
    return call("/playground", { method: "POST", body: request, timeout: TRIAL_TIMEOUT_MS }).then(function (answer) {
      if (!isStarting(answer) || !wanted()) return answer;
      onStarting(Math.round((Date.now() - began) / 1000));
      return new Promise(function (resolve) {
        window.setTimeout(resolve, 500);
      }).then(function () {
        return wanted() ? ask() : answer;
      });
    });
  }
  return ask();
}

function spanWords(seconds) {
  if (seconds < 60) return plural(seconds, "second");
  var rest = seconds % 60;
  return plural(Math.floor(seconds / 60), "minute") + (rest ? " " + plural(rest, "second") : "");
}

function OutcomeHead(props) {
  var outcome = props.outcome || {};
  return h(
    "div",
    { className: "petasos-decision" },
    h(Status, { tone: outcomeTone(outcome.code), large: true, state: outcome.code }, (props.prefix || "") + (outcome.label || "")),
    h("p", { className: "petasos-decision-text" }, outcome.sentence)
  );
}

// One run of a comparison. Both sides are drawn here, so both say as much.
function CompareCell(props) {
  var run = props.run;
  var found = (run.findings || []).length ? run.findings : ignoredIn(run);
  // The notice under the comparison says it for the trial, with a way to its settings.
  var saidBelow = props.which === "trial" && ignoredIn(run).length > 0 && !(run.findings || []).length;
  return h(
    "div",
    { className: "petasos-compare-cell", "data-petasos-run": props.which },
    h("p", { className: "petasos-label" }, props.label),
    h(Status, { tone: outcomeTone(run.outcome.code), large: true, state: run.outcome.code }, run.outcome.label || ""),
    props.brief ? null : h("p", { className: "petasos-decision-text" }, run.outcome.sentence),
    saidBelow
      ? null
      : h(
          "p",
          { className: "petasos-compare-note" },
          // A finished run with matches is told by its rules. A count beside the longer list
          // under the comparison would read as two answers.
          (found.length && plainCount(run) ? "" : sentenceCase(matchWords(run)) + (found.length ? ": " : ".")) +
            found
              .map(function (item) {
                return item.sentence;
              })
              .join(" ")
        ),
    props.paused ? h("p", { className: "petasos-compare-note" }, props.paused) : null
  );
}

// A live check loads inside its time limit; this page loads first. Say where that changes the answer.
function ColdStart(props) {
  var cold = props.answer && props.answer.cold_start;
  if (!cold) return null;
  return h(
    "p",
    { className: cold.expected ? "petasos-strong" : "petasos-secondary", "data-petasos-cold": cold.expected ? "expected" : "possible" },
    (props.prefix || "") + cold.sentence
  );
}

function RuleFocus(props) {
  return h(
    Notice,
    { tone: "info", title: "Testing one rule", action: h(Btn, { ghost: true, onClick: props.onClose }, "Close") },
    h("p", null, h(Ident, { className: "petasos-faint" }, props.rule)),
    h("p", null, "The original text is not kept. Paste it here, then press Check.")
  );
}

function TryIt(props) {
  var catalog = props.catalog;
  var params = props.route.params;
  var initialCandidate = useMemo(function () {
    if (!params.settings) return null;
    try {
      return JSON.parse(params.settings);
    } catch (_e) {
      return null;
    }
  }, []);

  var examplesState = useState(null);
  var examples = examplesState[0];
  var noteState = useState("");
  var checkNote = noteState[0];
  var modeState = useState("text");
  var mode = modeState[0];
  var textState = useState("");
  var directionState = useState("inbound");
  var toolState = useState("");
  var argsState = useState("{}");
  var exampleState = useState("");
  var candidateState = useState(initialCandidate);
  var candidate = candidateState[0];
  var setCandidate = candidateState[1];
  var trialOpenState = useState(Boolean(initialCandidate));
  var advancedState = useState(
    initialCandidate && initialCandidate.overrides ? JSON.stringify(initialCandidate.overrides, null, 2) : ""
  );
  var advancedErrorState = useState(initialCandidate ? trialKeyProblem(initialCandidate) || trialProblem(initialCandidate.overrides || {}, knownPaths(catalog && catalog.settings)) : "");
  var candidateError = candidate ? trialKeyProblem(candidate) || trialProblem(candidate.overrides || {}, knownPaths(catalog && catalog.settings)) : "";
  var advancedError = advancedErrorState[0] || candidateError;
  var resultState = useState(null);
  var baselineState = useState(null);
  var runningState = useState(false);
  // While the checks load: how long so far, and in a comparison the side that has finished.
  var startingState = useState(null);
  var failureState = useState(null);
  var inputErrorState = useState("");
  var ranState = useState(null); // what was checked, for marking and staleness
  var elsewhereState = useState(null); // another use of the same text that would be caught
  var sentencesState = useState(Object.create(null));
  var focusState = useState(params.rule ? { rule: params.rule } : null);
  var focus = focusState[0];
  var beginRun = useLatest();
  var examplesFailureState = useState(null);
  var examplesRetryState = useState(0);
  var copyState = useState(null);
  var announceState = useState("");
  var showResult = useRef(false);
  var boxRef = useRef(null);
  var interacted = useRef(false);
  var rememberCopyOpener = useReturnFocus(Boolean(copyState[0]), "petasos-try-copy");

  // Leaving the view ends a run that is still waiting for the checks to start.
  useEffect(function () {
    return function () {
      beginRun();
    };
  }, []);

  function current() {
    return { mode: mode, text: textState[0], direction: directionState[0], tool: toolState[0], args: argsState[0] };
  }

  function load(example) {
    var input = inputOf(example);
    if (!input) return;
    exampleState[1](example.id);
    inputErrorState[1]("");
    modeState[1](input.mode);
    if (input.mode !== "tool") {
      textState[1](input.text);
      if (input.direction) directionState[1](input.direction);
    } else {
      toolState[1](input.tool);
      argsState[1](input.args);
    }
  }

  useEffect(function () {
    examplesFailureState[1](null);
    call("/playground/examples")
      .then(function (body) {
        var list = body.examples || [];
        examplesState[1](list);
        noteState[1](body.check_note || "");
        if (interacted.current) return;
        if (params.rule) {
          modeState[1]("text");
          textState[1]("");
          directionState[1](params.direction === "inbound" ? "inbound" : "outbound");
          return;
        }
        // The box starts empty: this page is for the person's own text. A link that names an
        // example, or that carries settings to look at, comes with something to check.
        var first = exampleIn(list, params.example) || (initialCandidate ? exampleIn(list, body.default) || list[0] : null);
        if (!first) return;
        load(first);
        run(initialCandidate, Object.assign({ text: "", direction: "inbound", tool: "", args: "{}" }, inputOf(first)));
      })
      .catch(function (failure) {
        examplesState[1]([]);
        examplesFailureState[1](failure);
      });
  }, [examplesRetryState[0]]);

  useEffect(function () {
    if (params.example || initialCandidate) return;
    // Someone moving through the tabs with the keyboard keeps their place.
    var held = document.activeElement;
    var byKeyboard = held && held !== document.body && held.matches && held.matches(":focus-visible");
    if (boxRef.current && !byKeyboard) boxRef.current.focus({ preventScroll: true });
    // Loads the extra checks while the person is still typing. The answer is not shown.
    call("/playground", { method: "POST", body: { text: "", direction: "inbound" } }).catch(function () {});
  }, []);

  function body(input) {
    if (input.mode !== "tool") {
      if (!String(input.text || "").trim()) throw new Error("There is nothing to check yet. Type or paste something first.");
      return input.mode === "command"
        ? { tool: COMMAND_TOOL, arguments: { command: input.text } }
        : { text: input.text, direction: input.direction };
    }
    var parsed;
    try {
      parsed = JSON.parse(input.args || "{}");
    } catch (_e) {
      throw new Error('The arguments need to be JSON, for example {"command": "ls"}.');
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("The arguments need to be a JSON object, in curly braces.");
    }
    return { tool: String(input.tool || "").trim(), arguments: parsed };
  }

  // A result belongs to the input, the trial settings, and the saved settings and protection state it ran under.
  // An unconfirmed or unread change counts: a result from before it describes settings that may be gone.
  var statusNow = props.detailsCurrent ? props.status || {} : {};
  var savedStamp = JSON.stringify([
    catalog && catalog.stored,
    props.verdict.code,
    statusNow.protection,
    statusNow.role,
    statusNow.level,
    Boolean(props.pending),
    Boolean(props.stale),
    Boolean(props.saving),
    // A check that started or stopped working, or a status that could not be re-read, also dates a result.
    (statusNow.scanners || []).map(function (row) {
      return row.id + ":" + ((row.operating && row.operating.code) || "");
    }),
    props.detailsCurrent === false,
  ]);
  // Only what the request carries: fields of the editor that is not in use do not make a result stale.
  function signature(input, using) {
    var sent = input.mode === "text" ? ["text", input.text, input.direction] : input.mode === "command" ? ["command", input.text] : ["tool", String(input.tool || "").trim(), input.args];
    return JSON.stringify([sent, using || null, savedStamp]);
  }

  function run(nextCandidate, given) {
    interacted.current = true;
    var using = nextCandidate === undefined ? (trialOpenState[0] ? candidate : null) : nextCandidate;
    var input = given || current();
    // With Trial settings chosen and its editor unreadable, nothing runs: not the last trial that parsed, and not a live check passed off as the trial.
    if ((using && (trialKeyProblem(using) || trialProblem(using.overrides || {}, knownPaths(catalog && catalog.settings)))) || (trialOpenState[0] && advancedError && nextCandidate === undefined)) {
      beginRun();
      runningState[1](false);
      startingState[1](null);
      resultState[1](null);
      baselineState[1](null);
      failureState[1](null);
      announceState[1]("Not checked: the trial settings cannot be read.");
      return;
    }
    var request;
    try {
      request = body(input);
    } catch (err) {
      inputErrorState[1](err.message);
      if (input.mode !== "tool" && boxRef.current) boxRef.current.focus({ preventScroll: true });
      return;
    }
    inputErrorState[1]("");
    failureState[1](null);
    runningState[1](true);
    // Another input can take the place of a waiting one. What the old one had finished goes with it.
    startingState[1](running && startingState[0] ? { seconds: startingState[0].seconds, half: null } : null);
    var checked = input.mode === "tool" ? argumentText(request.arguments) : input.text;
    var withSettings = using ? Object.assign({}, request, { settings: using }) : request;
    var stamp = signature(input, using);
    var latest = beginRun();
    elsewhereState[1](null);
    var asked = using ? [withSettings, request] : [request];
    var done = []; // the answers so far, by place in ``asked``
    var seconds = null;
    // One side of a comparison can finish long before the other. It is shown, never dropped.
    function progress() {
      if (!latest()) return;
      var side = done[0] ? 0 : 1;
      var half = asked.length > 1 && done[side] ? { trial: side === 0, answer: done[side] } : null;
      startingState[1]({ seconds: seconds, half: half });
    }
    var jobs = asked.map(function (one, place) {
      return askTrial(one, latest, function (soFar) {
        if (!latest()) return;
        seconds = soFar;
        progress();
        announceState[1]("The checks are still starting. This page keeps waiting for them.");
      }).then(function (answer) {
        done[place] = answer;
        if (seconds !== null) progress();
        return answer;
      });
    });
    Promise.all(jobs)
      .then(function (answers) {
        if (!latest()) return;
        startingState[1](null);
        resultState[1](answers[0]);
        baselineState[1](answers[1] || null);
        ranState[1]({ text: checked, mode: input.mode, tool: request.tool, signature: stamp, trial: Boolean(using), paused: Boolean(using && using.enabled === false) });
        var outcome = answers[0].outcome || {};
        announceState[1]((using ? "Trial result: " : "Result: ") + (outcome.label || "") + ". " + (outcome.sentence || ""));
        if (readStart().begun) writeStart({ tried: true });
        if (letThrough(answers[0]) && !using && input.mode !== "tool") lookElsewhere(input, latest);
      })
      .catch(function (failure) {
        if (!latest()) return;
        if (done[0] || done[1]) progress();
        else startingState[1](null);
        failureState[1](failure);
        resultState[1](null);
        baselineState[1](null);
        announceState[1]("Petasos could not check this. " + (failure.message || ""));
      })
      .finally(function () {
        if (latest()) runningState[1](false);
      });
  }

  // Allowed is only true of the use that was picked. A person who pasted a command and left
  // "Reads it" chosen is told when running it would have been caught.
  // When another use could not be checked, the page says so: a bare Allowed would hide the stricter answer.
  function lookElsewhere(input, wanted) {
    var here = useOf(input.mode, input.direction);
    var missed = [];
    var why = "";
    ["command", "write", "read"].reduce(function (before, use) {
      if (use === here) return before;
      return before.then(function (found) {
        if (found || !wanted()) return found;
        var other = Object.assign({}, input, { mode: USES[use].mode, direction: USES[use].direction || input.direction });
        return askTrial(body(other), wanted, function () {}).then(
          function (answer) {
            if (!answer.outcome || answer.outcome.code === "unchecked") missed.push(use);
            else if (!letThrough(answer) && (answer.findings || []).length > 0) {
              return { use: use, input: other, outcome: answer.outcome };
            }
            return null;
          },
          function (failure) {
            missed.push(use);
            why = failure.message || "";
            return null;
          }
        );
      });
    }, Promise.resolve(null)).then(function (found) {
      if (wanted()) elsewhereState[1](found || (missed.length ? { missed: missed, why: why } : null));
    });
  }

  // A check the person asked for brings its result into view when the start of the result does not show.
  function check() {
    showResult.current = true;
    run();
  }
  useEffect(
    function () {
      // A check still loading has something to say too: how long, and any half that is done.
      // The loading card is short, so the finished result, which is taller, is brought into view again.
      var loading = runningState[0] && Boolean(startingState[0]);
      if (!showResult.current || (runningState[0] && !loading)) return;
      if (loading && showResult.current === "loading") return;
      showResult.current = loading ? "loading" : false;
      var panel = document.getElementById("petasos-try-result");
      if (!panel) return;
      // On a narrow page the two verdicts of a comparison sit under each other: the last one has to show.
      var verdicts = panel.querySelectorAll("[data-petasos-run] [data-petasos-state], .petasos-decision");
      var last = verdicts[verdicts.length - 1];
      var top = panel.getBoundingClientRect().top;
      var end = Math.max(top + 160, last ? last.getBoundingClientRect().bottom : 0);
      if (top < 80 || end > window.innerHeight) revealInView(panel, "start");
    },
    [resultState[0], failureState[0], runningState[0], startingState[0]]
  );

  function suppressed() {
    var overrides = (candidate && candidate.overrides) || {};
    return overrides.rules && Array.isArray(overrides.rules.suppress) ? overrides.rules.suppress : null;
  }

  function quiet(rule, sentence) {
    // Nothing is built on trial settings that cannot be read; the editor keeps what was typed.
    if (trialOpenState[0] && advancedError) return;
    if (sentence) {
      var known = Object.assign(Object.create(null), sentencesState[0]);
      known[rule] = sentence;
      sentencesState[1](known);
    }
    var next = Object.assign({}, candidate || {});
    var overrides = clone(next.overrides || {});
    overrides.rules = overrides.rules || {};
    var saved = rowsByPath(catalog && catalog.settings)["rules.suppress"];
    var list = (Array.isArray(overrides.rules.suppress) ? overrides.rules.suppress : listOf(saved && saved.value)).slice();
    if (list.indexOf(rule) < 0) list.push(rule);
    overrides.rules.suppress = list;
    next.overrides = overrides;
    setCandidate(next);
    trialOpenState[1](true);
    advancedState[1](JSON.stringify(overrides, null, 2));
    run(next);
  }

  function unquiet(rule) {
    if (trialInvalid) return;
    var next = clone(candidate || {});
    var list = listOf(next.overrides && next.overrides.rules && next.overrides.rules.suppress).filter(function (item) {
      return item !== rule;
    });
    var saved = rowsByPath(catalog && catalog.settings)["rules.suppress"];
    var savedList = (saved && saved.value) || [];
    if (JSON.stringify(list) === JSON.stringify(savedList)) removeIn(next.overrides, "rules.suppress");
    else setIn(next.overrides, "rules.suppress", list);
    updateCandidate({ overrides: Object.keys(next.overrides || {}).length ? next.overrides : "" });
    advancedState[1](next.overrides && Object.keys(next.overrides).length ? JSON.stringify(next.overrides, null, 2) : "");
  }

  function updateCandidate(patch) {
    interacted.current = true;
    var next = Object.assign({}, candidate || {}, patch);
    Object.keys(next).forEach(function (key) {
      if (next[key] === "" || next[key] === undefined) delete next[key];
    });
    keepRemovedWithPatch(next);
    setCandidate(Object.keys(next).length ? next : null);
  }

  var stored = (catalog && catalog.stored) || {};
  var result = resultState[0];
  var baseline = baselineState[0];
  var ran = ranState[0];
  // The trial is kept while Live settings is chosen; it only takes part when Trial settings is.
  var trialOn = trialOpenState[0];
  var active = trialOn ? candidate : null;
  var trialInvalid = trialOn && Boolean(advancedError);
  var stale = Boolean(result && ran && (trialInvalid || ran.signature !== signature(current(), active)));

  var trial = trialNames(active, catalog);
  var chosen = exampleIn(examples, exampleState[0]);
  var running = runningState[0];
  // While the checks load, another input can take the place of the one that is waiting.
  var busy = running && !startingState[0];
  var checkLabel = busy ? "Checking…" : active ? "Check with trial settings" : "Check";
  var use = useOf(mode, directionState[0]);
  var checkRow = h(
    Fragment,
    null,
    h(
      "div",
      { className: "petasos-row-actions" },
      // Once there is an answer to look at, the answer is the loudest thing on the page.
      h(Btn, { onClick: check, disabled: busy || trialInvalid, outlined: Boolean(result && !stale && !busy) }, checkLabel),
      checkNote ? h("p", { className: "petasos-secondary petasos-check-note" }, checkNote) : null
    ),
    trialInvalid ? h("p", { className: "petasos-secondary" }, "Fix the trial settings below to check with them.") : null
  );
  var input = h(
    Panel,
    {
      title: focus ? "Test a rule" : "Try your own text",
    },
    focus
      ? h(RuleFocus, {
          rule: focus.rule,
          onClose: function () {
            focusState[1](null);
            go("tryit");
          },
        })
      : null,
    mode === "tool"
      ? h(
          Fragment,
          null,
          h(C.Label, { className: "petasos-label", htmlFor: "petasos-try-tool" }, "Tool"),
          h(C.Input, {
            id: "petasos-try-tool",
            value: toolState[0],
            "aria-describedby": "petasos-try-tool-help",
            onChange: function (e) {
              interacted.current = true;
              toolState[1](e.target.value);
              exampleState[1]("");
            },
          }),
          h("p", { className: "petasos-help", id: "petasos-try-tool-help" }, "The tool's name in Hermes, such as terminal or write_file."),
          h(C.Label, { className: "petasos-label", htmlFor: "petasos-try-args" }, "Arguments"),
          h("textarea", {
            id: "petasos-try-args",
            className: "petasos-textarea petasos-mono-area",
            rows: 5,
            value: argsState[0],
            "aria-describedby": "petasos-try-args-help",
            onChange: function (e) {
              interacted.current = true;
              argsState[1](e.target.value);
              exampleState[1]("");
            },
          }),
          h("p", { className: "petasos-help", id: "petasos-try-args-help" }, 'A JSON object, for example {"command": "ls"}.')
        )
      : h(
          Fragment,
          null,
          h(C.Label, { className: "petasos-label", htmlFor: "petasos-try-text" }, "Your text"),
          h("textarea", {
            id: "petasos-try-text",
            className: "petasos-textarea petasos-try-box",
            rows: 6,
            ref: boxRef,
            value: textState[0],
            placeholder: "Type or paste anything: part of a web page, an email, a command.",
            "aria-invalid": inputErrorState[0] ? "true" : undefined,
            "aria-describedby": inputErrorState[0] ? "petasos-try-problem" : undefined,
            onChange: function (e) {
              interacted.current = true;
              textState[1](e.target.value);
              exampleState[1]("");
              inputErrorState[1]("");
            },
          })
        ),
    inputErrorState[0] ? h("p", { className: "petasos-field-error", id: "petasos-try-problem", role: "alert" }, inputErrorState[0]) : null,
    h(
      "div",
      { className: "petasos-try-use" },
      h(
        "div",
        { className: "petasos-filter-group" },
        h("span", { className: "petasos-filter-label", id: "petasos-try-mode-label" }, "The agent"),
        h(Segmented, {
          id: "petasos-try-mode",
          labelledBy: "petasos-try-mode-label",
          describedBy: "petasos-try-mode-help",
          value: use,
          options: Object.keys(USES).map(function (key) {
            return { value: key, label: USES[key].label };
          }),
          onChange: function (value) {
            interacted.current = true;
            modeState[1](USES[value].mode);
            if (USES[value].direction) directionState[1](USES[value].direction);
            exampleState[1]("");
            inputErrorState[1]("");
          },
        })
      ),
      h("p", { className: "petasos-help", id: "petasos-try-mode-help" }, USES[use].help)
    ),
    checkRow,
    focus
      ? null
      : h(
          "div",
          { className: "petasos-try-examples" },
          h("p", { className: "petasos-label", id: "petasos-try-examples-label" }, "Or start from an example"),
          examplesFailureState[0]
            ? h(
                Notice,
                {
                  tone: "warning",
                  title: "The examples could not be loaded",
                  action: h(Btn, { onClick: function () { examplesRetryState[1](examplesRetryState[0] + 1); } }, "Try again"),
                },
                examplesFailureState[0].message + " You can still check your own text."
              )
            : h(
                "div",
                { className: "petasos-chips", role: "group", "aria-labelledby": "petasos-try-examples-label" },
                (examples || []).map(function (example) {
                  return h(
                    "button",
                    {
                      key: example.id,
                      type: "button",
                      className: cn("petasos-chip", exampleState[0] === example.id && "petasos-chip-on"),
                      "aria-pressed": exampleState[0] === example.id,
                      "data-petasos-example": example.id,
                      title: example.description,
                      onClick: function () {
                        load(example);
                        showResult.current = true;
                        run(undefined, Object.assign({ text: "", direction: "inbound", tool: "", args: "{}" }, inputOf(example)));
                      },
                    },
                    example.label
                  );
                })
              ),
          chosen && chosen.description ? h("p", { className: "petasos-secondary" }, chosen.description) : null
        ),
    h(
      "div",
      { className: "petasos-filter-group petasos-try-using" },
      h("span", { className: "petasos-filter-label", id: "petasos-try-using-label" }, "Check with"),
      h(Segmented, {
        id: "petasos-try-using",
        labelledBy: "petasos-try-using-label",
        value: trialOn ? "trial" : "live",
        options: [
          { value: "live", label: "Live settings" },
          { value: "trial", label: "Trial settings" },
        ],
        onChange: function (value) {
          if (value === "trial") {
            trialOpenState[1](true);
            return;
          }
          trialOpenState[1](false);
          if (!candidate) return;
          beginRun();
          runningState[1](false);
          startingState[1](null);
          // The live result for the same input was already computed beside the trial.
          var live = baselineState[0];
          var same = ran && !trialInvalid && ran.signature === signature(current(), candidate);
          if (live && same) {
            resultState[1](live);
            ranState[1](Object.assign({}, ran, { signature: signature(current(), null), trial: false, paused: false }));
            announceState[1]("Showing the result with live settings: " + ((live.outcome && live.outcome.label) || "") + ".");
          } else {
            resultState[1](null);
          }
          baselineState[1](null);
        },
      })
    )
  );

  var output;
  var half = startingState[0] && startingState[0].half;
  var halfDone = half
    ? h(
        Fragment,
        null,
        h("p", { className: "petasos-label" }, half.trial ? "With trial settings (not saved)" : "With your live settings"),
        h(OutcomeHead, { outcome: half.answer.outcome }),
        h("p", { className: "petasos-secondary" }, sentenceCase(matchWords(half.answer)) + "."),
        h(ColdStart, { answer: half.answer })
      )
    : null;
  var live = h("p", { className: "sr-only", role: "status", "aria-live": "polite" }, announceState[0]);
  if (failureState[0]) {
    var failure = failureState[0];
    var byPath = rowsByPath(catalog && catalog.settings);
    var failedPath = failure.path ? String(failure.path).replace(/^overrides\./, "").replace(/\[\d+\]$/, "") : "";
    output = h(
      Panel,
      { title: "Result", id: "petasos-try-result" },
      live,
      h(
        Notice,
        {
          tone: failure.code === "invalid_settings" ? "warning" : "destructive",
          title: failure.code === "invalid_settings" ? "Petasos does not allow that trial setting" : "Petasos could not check this",
        },
        h("p", null, failure.message),
        failedPath ? h("p", null, "Setting: ", rowLabel(byPath[failedPath] || { path: failedPath }), " ", h(Mono, { className: "petasos-faint" }, failedPath)) : null
      ),
      halfDone
    );
  } else if (startingState[0] && running) {
    output = h(
      Panel,
      { title: "Result", id: "petasos-try-result" },
      live,
      h(
        Notice,
        {
          tone: "info",
          title: half ? "The run with " + (half.trial ? "your live" : "trial") + " settings is still starting" : "The checks are starting",
        },
        h(
          "p",
          null,
          startingState[0].seconds < LONG_START_S
            ? "The first check after Hermes starts loads the extra checks, which can take a minute or two. The result appears here when it is ready."
            : "Petasos is still loading the extra checks, which is taking longer than it usually does. The result appears here when they are ready. This is about Try it only: Overview shows whether protection is on."
        ),
        startingState[0].seconds >= 5 ? h("p", { className: "petasos-secondary" }, "Loading for " + spanWords(startingState[0].seconds) + " so far.") : null
      ),
      halfDone
    );
  } else if (!result) {
    output = h(
      Panel,
      { title: "Result", id: "petasos-try-result" },
      live,
      h(
        "p",
        { className: "petasos-help" },
        running
          ? "Checking…"
          : trialInvalid
            ? "Not checked. Fix the trial settings, then press Check."
            : focus
              ? "Paste the text, then press Check."
              : "Nothing checked yet. Petasos shows here what it would do with your text, and marks the part that matched."
      )
    );
  } else {
    // A run that ran out of time, or in which a check did not finish, cannot prove an absence.
    var cut = Boolean(result.timed_out);
    var incomplete = cut || Boolean(result.checks_incomplete);
    var why = cut ? "The check ran out of time" : "A check did not finish";
    var ruleSeen = focus
      ? (result.findings || []).some(function (finding) {
          return finding.rule === focus.rule;
        })
      : null;
    var focusLine = null;
    if (focus && ruleSeen) focusLine = "This rule matched.";
    else if (focus && incomplete) focusLine = why + ", so this run cannot say whether this rule matches.";
    else if (focus && result.findings_omitted) focusLine = "Not every match is listed, so this run cannot say whether this rule matched.";
    else if (focus && ignoredIn(result).some(function (item) { return item.rule === focus.rule; }))
      focusLine = "This rule recognised this text, but these settings ignore the match.";
    else if (focus) focusLine = "This rule did not match this text.";
    // Paused by the trial that ran, or paused now for the agent. The second is true only while both still hold.
    var trialPaused = Boolean(ran && ran.paused);
    var pausedNow = !stale && props.detailsCurrent && props.verdict.code === "paused";
    function pausedWords(run, byTrial) {
      if (!run.paused_note || !(byTrial || pausedNow)) return "";
      return byTrial
        ? "The trial settings pause protection, so in use they would block nothing. This shows what Petasos would do without the pause."
        : run.paused_note;
    }
    var liveIncomplete = Boolean(baseline && (baseline.timed_out || baseline.checks_incomplete));
    // Nothing to hide needs no section of its own; text that was hidden, or could not be, does.
    var hidingMatters = ["off", "not_installed", "none", "unchecked"].indexOf(result.anonymization.code) < 0;
    var sameWords = baseline && result.outcome.sentence === baseline.outcome.sentence;
    output = h(
      Panel,
      { title: ran && ran.trial ? "Trial result" : "Result", className: "petasos-result", id: "petasos-try-result" },
      live,
      result.paused_note && !baseline && (trialPaused || pausedNow)
        ? h(Notice, { tone: "warning", title: trialPaused ? "Protection is paused in these trial settings" : "Protection is paused" }, result.paused_note)
        : null,
      stale
        ? h(Notice, { tone: "info", title: "Out of date" }, "The text, the trial settings or the saved settings changed since this check. Press Check to run it again.")
        : null,
      baseline && result.outcome.label !== baseline.outcome.label
        ? h("p", { className: "petasos-compare-lead" }, "The trial settings change the answer from “" + baseline.outcome.label + "” to “" + result.outcome.label + "”.")
        : null,
      baseline
        ? h(
            "div",
            { className: "petasos-compare", role: "group", "aria-label": "Trial and live results" },
            h(CompareCell, {
              run: result,
              which: "trial",
              label: "With trial settings (not saved)",
              brief: sameWords,
              paused: pausedWords(result, ran && ran.paused),
            }),
            h(CompareCell, {
              run: baseline,
              which: "live",
              label: "With your live settings",
              brief: sameWords,
              paused: pausedWords(baseline, false),
            })
          )
        : h(OutcomeHead, { outcome: result.outcome }),
      h(ColdStart, { answer: result, prefix: baseline ? "With trial settings: " : "" }),
      baseline ? h(ColdStart, { answer: baseline, prefix: "With your live settings: " }) : null,
      baseline && sameWords ? h("p", { className: "petasos-decision-text" }, "Both: " + result.outcome.sentence) : null,
      incomplete || liveIncomplete
        ? h(
            Notice,
            { tone: "warning", title: "This result is incomplete" },
            (incomplete && liveIncomplete
              ? "Neither run completed every check"
              : incomplete
                ? baseline
                  ? why + " in the run with trial settings"
                  : why
                : "The run with your live settings did not complete every check") +
              ", so matches may be missing. The list of checks below shows which ones are confirmed."
          )
        : null,
      ran && ran.text
        ? h(
            "div",
            { className: "petasos-try-preview" },
            h(
              "p",
              { className: "petasos-label" },
              (ran.mode === "tool" ? "What the agent would pass to " + ran.tool : ran.mode === "command" ? "The command that was checked" : "The text that was checked") +
                ((result.findings || []).some(function (finding) { return finding.span; }) ? ", with the match marked" : "")
            ),
            h(Marked, { text: ran.text, findings: result.findings, label: "The checked text with matches marked" })
          )
        : null,
      elsewhereState[0] && elsewhereState[0].missed && !stale && !baseline
        ? h(
            "div",
            { "data-petasos-elsewhere": "missed" },
            h(
              Notice,
              { tone: "warning" },
              "This answer is only for the way you picked. Petasos could not check what happens if the agent " +
                elsewhereState[0].missed.map(function (use) { return USES[use].unseen; }).join(" or ") +
                ", and that answer could be stricter." +
                (elsewhereState[0].why ? " " + elsewhereState[0].why : "")
            )
          )
        : null,
      elsewhereState[0] && elsewhereState[0].use && !stale && !baseline
        ? h(
            "div",
            { className: "petasos-row-actions", "data-petasos-elsewhere": elsewhereState[0].use },
            h("p", { className: "petasos-strong" }, USES[elsewhereState[0].use].other + ", the answer would be: " + elsewhereState[0].outcome.label + "."),
            h(
              Btn,
              {
                outlined: true,
                onClick: function () {
                  var there = elsewhereState[0].input;
                  modeState[1](there.mode);
                  if (there.direction) directionState[1](there.direction);
                  showResult.current = true;
                  run(undefined, there);
                },
              },
              "Show that check"
            )
          )
        : null,
      focusLine ? h("p", { className: "petasos-strong" }, focusLine) : null,
      ignoredIn(result).length ? h(IgnoredMatch, { ignored: result.turned_off, allowed: letThrough(result) }) : null,
      ignoredIn(baseline).length ? h(IgnoredMatch, { ignored: baseline.turned_off, allowed: letThrough(baseline), live: true }) : null,
      (result.findings || []).length
        ? h(
            Fragment,
            null,
            h("h4", { className: "petasos-subhead" }, baseline ? "What matched with the trial settings" : "What matched"),
            h(FindingList, { findings: result.findings, onQuiet: quiet, canQuiet: Boolean(catalog) && !trialInvalid }),
            result.findings_omitted ? h("p", { className: "petasos-secondary" }, plural(result.findings_omitted, "more match", "more matches") + " not shown.") : null
          )
        : (ignoredIn(result).length || result.guardrail) && !incomplete
          ? null
          : h(
            "p",
            { className: "petasos-secondary" },
            incomplete
              ? "No match was found, but the result is incomplete: " + why.charAt(0).toLowerCase() + why.slice(1) + "."
              : unscanned(result)
                ? "No check read this input under " + (baseline ? "the trial" : "these") + " settings, so there was nothing to match."
              : baseline
                ? "Nothing in this input counts as a match under the trial settings."
                : "Nothing in this input counts as a match under these settings."
          ),
      hidingMatters
        ? h(
            Fragment,
            null,
            h("h4", { className: "petasos-subhead" }, "Personal information"),
            h("p", { className: "petasos-secondary" }, result.anonymization.sentence),
            result.anonymized && result.anonymized.trim()
              ? h("pre", { className: "petasos-message", "aria-label": "Text with personal information hidden" }, result.anonymized)
              : null
          )
        : null,
      h(
        Disclosure,
        {
          // A cut-short run opens its list: which checks finished is then the first question.
          key: incomplete || liveIncomplete ? "checks-open" : "checks",
          id: "petasos-try-checks",
          label: (baseline ? "With trial settings, " : "") + checksLine(result.scanners),
          defaultOpen: incomplete || liveIncomplete,
        },
        liveIncomplete ? h("h4", { className: "petasos-subhead" }, "Checks with trial settings") : null,
        h(ScannerTakePart, { scanners: result.scanners }),
        liveIncomplete
          ? h(
              Fragment,
              null,
              h("h4", { className: "petasos-subhead" }, "Checks with your live settings"),
              h(ScannerTakePart, { scanners: baseline.scanners })
            )
          : null,
        hidingMatters ? null : h("p", { className: "petasos-secondary" }, result.anonymization.sentence)
      ),
      h(
        Disclosure,
        {
          id: "petasos-try-risk",
          label: "Conversation risk after this input alone" + (result.risk.tier ? ": " + result.risk.tier.toLowerCase() : ""),
        },
        h("p", null, result.risk.sentence),
        // A block next to "normal" reads as two verdicts.
        ["block", "approve", "flag"].indexOf(result.outcome.code) >= 0 && result.risk.tier === "Normal"
          ? h("p", { className: "petasos-secondary" }, "The result above does not come from this score. One match is enough for it; the score is for warning signs that add up over a conversation.")
          : null,
        h("p", { className: "petasos-secondary" }, result.risk.threshold_sentence),
        h("p", { className: "petasos-secondary" }, result.risk.note)
      ),
      h(
        Disclosure,
        { label: "Technical detail", openLabel: "Hide technical detail", remember: "tryit-technical" },
        result.message
          ? h(
              Fragment,
              null,
              h("p", { className: "petasos-label" }, "What the agent would see"),
              h("pre", { className: "petasos-message" }, result.message)
            )
          : null,
        h(TechnicalFindings, { findings: result.findings, confidenceHelp: result.confidence_help }),
        result.normalized_changed && result.normalized
          ? h(
              Fragment,
              null,
              h("p", { className: "petasos-label" }, "How Petasos read it"),
              h("p", { className: "petasos-secondary" }, "Disguised characters were turned into plain ones before checking:"),
              h("pre", { className: "petasos-message" }, result.normalized)
            )
          : null
      )
    );
  }

  var quieted = suppressed() || [];
  var savedSuppress = (rowsByPath(catalog && catalog.settings)["rules.suppress"] || {}).value || [];
  var trialQuieted = quieted.filter(function (rule) {
    return savedSuppress.indexOf(rule) < 0;
  });
  var sentences = sentencesState[0];
  var trialPanel = trialOn
    ? h(
        Panel,
        {
          id: "petasos-trial",
          title: "Trial settings",
          description: "For Try it only. Nothing is saved. Choosing Live settings keeps this trial for later.",
          actions: candidate || advancedState[0]
            ? h(
                Btn,
                {
                  ghost: true,
                  onClick: function () {
                    beginRun();
                    runningState[1](false);
                    startingState[1](null);
                    setCandidate(null);
                    advancedState[1]("");
                    advancedErrorState[1]("");
                    baselineState[1](null);
                    resultState[1](null);
                  },
                },
                "Clear trial"
              )
            : null,
        },
        !catalog && props.catalogFailure
          ? h(
              Notice,
              {
                tone: "destructive",
                title: "The saved settings could not be loaded",
                action: h(Btn, { onClick: props.onRetryCatalog }, "Try again"),
              },
              "The job, the strictness and the rules already turned off are unknown until they load, so a trial cannot be built on them."
            )
          : null,
        catalog
          ? h(
              "div",
              { className: "petasos-trial-grid" },
              h(Choice, {
                id: "petasos-try-job",
                label: (catalog.labels && catalog.labels.role) || "Job",
                value: (candidate && candidate.role) || "saved",
                options: [{ value: "saved", label: "As saved: " + roleLabel(catalog, stored.role) }].concat(
                  (catalog.roles || []).map(function (role) {
                    return { value: role.name, label: role.label || role.name };
                  })
                ),
                onChange: function (value) {
                  updateCandidate({ role: value === "saved" ? "" : value });
                },
              }),
              h(Choice, {
                id: "petasos-try-level",
                label: (catalog.labels && catalog.labels.level) || "Strictness",
                value: (candidate && candidate.level) || "saved",
                options: [{ value: "saved", label: "As saved: " + levelLabel(catalog, stored.level) }].concat(
                  (catalog.levels || []).map(function (level) {
                    return { value: level.name, label: level.label || level.name };
                  })
                ),
                onChange: function (value) {
                  updateCandidate({ level: value === "saved" ? "" : value });
                },
              })
            )
          : null,
        h(
          "div",
          { className: "petasos-choice" },
          h("p", { className: "petasos-label" }, "Rules turned off for this trial"),
          trialQuieted.length
            ? h(
                "ul",
                { className: "petasos-quieted" },
                trialQuieted.map(function (rule) {
                  return h(
                    "li",
                    { key: rule },
                    h(
                      "span",
                      { className: "petasos-quieted-name" },
                      h("span", { className: "petasos-block" }, sentences[rule] || lastPart(rule)),
                      h(Ident, { className: "petasos-faint" }, rule)
                    ),
                    h(Btn, { outlined: true, disabled: trialInvalid, onClick: function () { unquiet(rule); }, "aria-label": "Turn " + rule + " back on" }, "Turn back on")
                  );
                })
              )
            : h("p", { className: "petasos-secondary" }, "None. Use Try without this rule on a match.")
        ),
        h(
          Disclosure,
          {
            label: "Technical detail",
            openLabel: "Hide technical detail",
            defaultOpen: Boolean(advancedState[0]) && leafCount((candidate && candidate.overrides) || {}) > (quieted.length ? 1 : 0),
          },
          h(C.Label, { className: "petasos-label", htmlFor: "petasos-try-overrides" }, "Other trial settings, as JSON"),
          h(
            "p",
            { className: "petasos-help", id: "petasos-try-overrides-help" },
            'Write nested settings as nested maps. For example {"rules": {"confidence_floor": 0.8}}.'
          ),
          h("textarea", {
            id: "petasos-try-overrides",
            className: "petasos-textarea petasos-mono-area",
            rows: 7,
            "aria-invalid": advancedError ? "true" : undefined,
            "aria-describedby": "petasos-try-overrides-help" + (advancedError ? " petasos-try-overrides-error" : ""),
            placeholder: '{"rules": {"confidence_floor": 0.8}}',
            value: advancedState[0],
            onChange: function (e) {
              interacted.current = true;
              var text = e.target.value;
              advancedState[1](text);
              if (!text.trim()) {
                updateCandidate({ overrides: "" });
                advancedErrorState[1]("");
                return;
              }
              var parsed;
              try {
                parsed = JSON.parse(text);
              } catch (_e) {
                parsed = undefined;
              }
              var wrong = parsed === undefined ? "This is not valid JSON yet." : trialProblem(parsed, knownPaths(catalog && catalog.settings));
              if (wrong) {
                advancedErrorState[1](wrong + " Until it is fixed, nothing is checked or copied with these trial settings.");
                return;
              }
              updateCandidate({ overrides: parsed });
              advancedErrorState[1]("");
            },
          }),
          advancedError ? h("p", { className: "petasos-field-error", id: "petasos-try-overrides-error", role: "alert" }, advancedError) : null
        ),
        trial.length && !trialInvalid
          ? h("p", { className: "petasos-trial-line" }, h("strong", null, "Trying: "), trial.join(", ") + ". Not saved.")
          : null,
        candidate
          ? h(
              "div",
              { className: "petasos-row-actions" },
              h(
                Btn,
                {
                  outlined: true,
                  id: "petasos-try-copy",
                  disabled: trialInvalid,
                  onClick: function () {
                    var clash = draftConflicts(props.draft, candidate, knownPaths(catalog && catalog.settings));
                    if (clash.length) {
                      rememberCopyOpener();
                      copyState[1](clash);
                      return;
                    }
                    props.onStage(candidate);
                    go("settings", { review: "1" });
                  },
                },
                "Copy to Settings"
              ),
              h(
                "span",
                { className: "petasos-secondary" },
                draftIsEmpty(props.draft)
                  ? "Nothing is saved until you press Save there."
                  : "Copying adds this trial to the unsaved changes already in Settings. Nothing is saved until you press Save there."
              )
            )
          : null
      )
    : null;

  var clashes = copyState[0] || [];
  var settingRows = rowsByPath(catalog && catalog.settings);
  var settingLabels = (catalog && catalog.labels) || {};
  return h(
    "div",
    { className: "petasos-stack" },
    h(
      "div",
      { className: "petasos-split petasos-split-try" },
      h("div", { className: "petasos-stack" }, input, trialPanel),
      h("div", null, output)
    ),
    h(C.ConfirmDialog, {
      open: clashes.length > 0,
      title: "Replace unsaved changes in Settings?",
      description:
        "Settings already has a different unsaved value for: " +
        clashes
          .map(function (path) {
            return settingLabels[path] || rowLabel(settingRows[path] || { path: path });
          })
          .join(", ") +
        ". Copying replaces " +
        (clashes.length === 1 ? "it" : "them") +
        " with the trial's value. Your other unsaved changes are kept.",
      confirmLabel: "Replace and copy",
      cancelLabel: "Keep mine",
      onCancel: function () {
        copyState[1](null);
      },
      onConfirm: function () {
        copyState[1](null);
        props.onStage(candidate);
        go("settings", { review: "1" });
      },
    })
  );
}
