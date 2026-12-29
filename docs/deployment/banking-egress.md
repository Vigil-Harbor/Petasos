# Sensitive-data egress

Petasos can stop detected personal information or remembered source text from leaving through configured tools. It cannot make a general promise that financial data stays on the machine.

## Choose the boundaries

Control where inference runs: Petasos does not intercept model requests. A remote model can receive data already in the conversation without an outbound tool call. Operating-system network controls must also cover shell commands and other routes outside the configured sink tools.

Petasos covers four groups of sending tools:

- The names in `egress.sink_tools`. Add your own here. Petasos's deterministic canonicalization is not Hermes's fuzzy tool resolution, so write the name Hermes shows. For an MCP tool, its own name without the server's is enough: `http_request` covers `mcp__office__http_request`, whatever the server is called, as long as Hermes shows the name whole. The name does not say where the server's part ends, so a listed name covers every MCP tool whose name ends in it after a double underscore. `http_request` also covers a tool named `preview__http_request`, and a listed `preview__http_request` also covers `http_request` on a server named `preview`. To cover one server's tool and no other, list the whole name Hermes shows, `mcp__office__http_request`: a name that begins with `mcp__` covers that tool alone. A name Hermes has shortened cannot be matched against the tool's own name: keep `egress.recognise_tools` on, which covers every shortened name, or list the shortened name as Hermes shows it. Such a call is judged as sending, and is stopped only when it also carries personal details, a key or remembered source text.
- A tool whose name says that it sends, such as `slack_post_message` or `forward_email`. The first verb decides, so `gmail_get_message` is not covered. A name that is nothing but the thing sent, such as `email` or `sms`, is covered too. A name with a verb Petasos does not know, such as `analyze_email` or `create_tweet`, is not. Only the tool's own name is read, never the MCP server's.
- An MCP tool whose name Hermes shortened. Hermes cuts names at 64 characters and ends them in a hash, so the name may no longer say what the tool does. The message and the Activity row say that the name was shortened.
- Hermes's own tools that reach a person or another agent, such as `message_agent` and `kanban_comment`. For `discord` and `cronjob_manage` the arguments decide: fetching messages is not sending. A scheduled job is sending when the call names a place other than `local` for its output or its failure notices. A new job that names no place is sending only when it is made in a chat, because Hermes answers there. In the CLI and the TUI Hermes saves the output on the machine. A change that leaves delivery alone is not sending, so a job that already delivers to a chat can be given new text.

Turn off `egress.recognise_tools` to cover only the names in the list. An empty list turns the whole protection off.

These ways out are not covered:

- The terminal, browser and web tools. The guard and Hermes's own approvals judge those calls.
- The agent's final reply in a chat, and a file it uploads there with a `MEDIA:` line. Neither passes a hook that Petasos can stop.
- A sending tool whose name does not say so, such as `create_issue` or `create_tweet`. Add it to the list.

Review `egress.taint_namespaces` for source tools whose returned text should be remembered and blocked on a later relay. The [settings reference](../reference/settings.md) describes the fields and their limits.

Personal details stop a call to a tool that sends when the check rates them high or critical:

- **Critical:** card, IBAN, US bank account and US social security numbers, and crypto wallet addresses.
- **High:** email addresses, phone numbers, IP addresses, and US driver's licence and passport numbers.
- **Not stopped:** names, places, dates, and nationality, religious or political groups. These are rated medium, so the call goes ahead even when the check finds them.

A severity you set for a rule in `rules.severity_overrides` counts here.

A key, token or password follows the same rule, at any severity. A call to a tool that sends is blocked when a check finds what looks like one. In every other call it is recorded in Activity as `noticed_in_call` and the call runs. That includes a command in the terminal, and an address given to `browser_navigate`, `web_extract` or `web_search`. Add such a tool to the list to have its calls blocked too. A tool on the list that only reads is stopped for what a check finds, but it still runs while a scanner is unavailable. While the checks are still starting, and after they failed to start, the built-in check decides about keys in the same way and by the same rule settings. A settings file that cannot be read then turns every rule back on until it can. The answer is the same as with all checks up only when `fail_mode` is `open`; under `degraded` and `closed` a tool that acts is refused until they are up, whatever the rules say. A tool that sends goes ahead only after a check for keys read the whole call and found none, whatever `fail_mode` says. When that check runs out of time, breaks or cannot run, the call is refused, also for a tool that only reads. So is a call with more than 1,000,000 characters of arguments; it can be sent in parts. Nobody is asked in these cases, because a yes would send what was not checked. That holds for a command that sends a key or credential file too, which a person is asked about otherwise. The agent reads: "This call sends data out, and Petasos could not check all of it for keys, tokens and passwords. If the call is very long, send it in parts." When time ran out, the message says that instead. When the full checks break, the built-in check runs on a tool that sends and only reads, and one it finds nothing in goes ahead only when `fail_mode` is `open`.

Matches weaker than `rules.confidence_floor` are dropped before this decision. The Coding job sets it to 0.6, so a key or personal details that a check reports with less confidence than that can leave.

The taint fence matches normalized substrings, not general data flow. Paraphrases, summaries and re-encoding can evade it. Personal-information detection also does not recognize every balance, merchant or amount as sensitive. Use both as additional controls, alongside restricted destinations and appropriate inference placement.

## Operate the profile

Set these lists in Settings, in the Petasos tab of the Hermes web dashboard (`hermes dashboard`), or in the profile's `config.yaml`. The [configuration guide](../usage/configuration.md) shows how to write one there; `config set` does not take lists. Check the intended home and scanners with `hermes petasos doctor`. Review [guardrail integrity](../usage/guardrail-integrity.md) so the agent cannot simply weaken those settings through a recognized change. A machine-level pin affects all profiles using that managed directory.

Read [deployment hardening](hardening.md) before admitting unattended access. No live banking connector or model provider was exercised for this guide.
