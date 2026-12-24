# Sensitive-data egress

Petasos can stop detected personal information or remembered source text from leaving through configured tools. It cannot make a general promise that financial data stays on the machine.

## Choose the boundaries

Control where inference runs: Petasos does not intercept model requests. A remote model can receive data already in the conversation without an outbound tool call. Operating-system network controls must also cover shell commands and other routes outside the configured sink tools.

Configure `egress.sink_tools` with the actual tool names that send data out. Use full Hermes MCP wire names when applicable; Petasos's deterministic canonicalization is not Hermes's fuzzy tool resolution. Review `egress.taint_namespaces` for source tools whose returned text should be remembered and blocked on a later relay. The [settings reference](../reference/settings.md) describes the fields and their limits.

Personal details stop a call to a listed tool when the check rates them high or critical:

- **Critical:** card, IBAN, US bank account and US social security numbers, and crypto wallet addresses.
- **High:** email addresses, phone numbers, IP addresses, and US driver's licence and passport numbers.
- **Not stopped:** names, places, dates, and nationality, religious or political groups. These are rated medium, so a listed tool sends them even when the check finds them.

A severity you set for a rule in `rules.severity_overrides` counts here.

A key, token or password follows the same list, at any severity. A call to a listed tool is blocked when a check finds what looks like one. In every other call it is recorded in Activity as `noticed_in_call` and the call runs. That includes a command in the terminal, and an address given to `browser_navigate`, `web_extract` or `web_search`. Add such a tool to the list to have its calls blocked too. A tool on the list that only reads is stopped for what a check finds, but it still runs while a check is unavailable. While the checks are still starting, the built-in check decides about keys in the same way.

Matches weaker than `rules.confidence_floor` are dropped before this decision. The Coding job sets it to 0.6, so a key or personal details that a check reports with less confidence than that can leave.

The taint fence matches normalized substrings, not general data flow. Paraphrases, summaries and re-encoding can evade it. Personal-information detection also does not recognize every balance, merchant or amount as sensitive. Use both as additional controls, alongside restricted destinations and appropriate inference placement.

## Operate the profile

Set these lists in Settings, in the Petasos tab of the Hermes web dashboard (`hermes dashboard`), or in the profile's `config.yaml`. The [configuration guide](../usage/configuration.md) shows how to write one there; `config set` does not take lists. Check the intended home and scanners with `hermes petasos doctor`. Review [guardrail integrity](../usage/guardrail-integrity.md) so the agent cannot simply weaken those settings through a recognized change. A machine-level pin affects all profiles using that managed directory.

Read [deployment hardening](hardening.md) before admitting unattended access. No live banking connector or model provider was exercised for this guide.
