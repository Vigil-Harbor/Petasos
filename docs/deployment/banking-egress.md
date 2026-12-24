# Sensitive-data egress

Petasos can stop detected personal information or remembered source text from leaving through configured tools. It cannot make a general promise that financial data stays on the machine.

## Choose the boundaries

Control where inference runs: Petasos does not intercept model requests. A remote model can receive data already in the conversation without an outbound tool call. Operating-system network controls must also cover shell commands and other routes outside the configured sink tools.

Petasos covers four groups of sending tools:

- The names in `egress.sink_tools`. Add your own here. Petasos's deterministic canonicalization is not Hermes's fuzzy tool resolution, so write the name Hermes shows.
- A tool whose name says that it sends, such as `slack_post_message` or `forward_email`. The first verb decides, so `gmail_get_message` is not covered. A name with no verb Petasos knows is covered when it names something that is sent, as `create_tweet` does. Only the tool's own name is read, never the MCP server's.
- An MCP tool whose name Hermes shortened. Hermes cuts names at 64 characters and ends them in a hash, so the name may no longer say what the tool does. The message and the Activity row say that the name was shortened.
- Hermes's own tools that reach a person or another agent, such as `message_agent` and `kanban_comment`. For `discord` and `cronjob_manage` the arguments decide: fetching messages is not sending, and neither is a scheduled job with `deliver` set to `local`. A job that names no target counts as sending, because it answers in the chat it was made from.

Turn off `egress.recognise_tools` to cover only the names in the list. An empty list turns the whole protection off.

These ways out are not covered:

- The terminal, browser and web tools. The guard and Hermes's own approvals judge those calls.
- The agent's final reply in a chat, and a file it uploads there with a `MEDIA:` line. Neither passes a hook that Petasos can stop.
- A sending tool whose name does not say so, such as `create_issue`. Add it to the list.

Review `egress.taint_namespaces` for source tools whose returned text should be remembered and blocked on a later relay. The [settings reference](../reference/settings.md) describes the fields and their limits.

A key, token or password follows the same rule. A call to a tool that sends is blocked when a check finds what looks like one. In every other call it is recorded in Activity as `noticed_in_call` and the call runs. That includes a command in the terminal, and an address given to `browser_navigate`, `web_extract` or `web_search`. Add such a tool to the list to have its calls blocked too. A tool on the list that only reads is stopped for what a check finds, but it still runs while a check is unavailable.

Matches weaker than `rules.confidence_floor` are dropped before this decision. The Coding job sets it to 0.6, so a key or personal details that a check reports with less confidence than that can leave.

The taint fence matches normalized substrings, not general data flow. Paraphrases, summaries and re-encoding can evade it. Personal-information detection also does not recognize every balance, merchant or amount as sensitive. Use both as additional controls, alongside restricted destinations and appropriate inference placement.

## Operate the profile

Use Settings in the Petasos tab to configure lists. Check the intended home and scanners with `hermes petasos doctor`. Review [guardrail integrity](../usage/guardrail-integrity.md) so the agent cannot simply weaken those settings through a recognized change. A machine-level pin affects all profiles using that managed directory.

Read [deployment hardening](hardening.md) before admitting unattended access. No live banking connector or model provider was exercised for this guide.
