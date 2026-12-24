# Sensitive-data egress

Petasos can stop detected personal information or remembered source text from leaving through configured tools. It cannot make a general promise that financial data stays on the machine.

## Choose the boundaries

Control where inference runs: Petasos does not intercept model requests. A remote model can receive data already in the conversation without an outbound tool call. Operating-system network controls must also cover shell commands and other routes outside the configured sink tools.

Petasos covers three groups of sending tools:

- The names in `egress.sink_tools`. Add your own here. Petasos's deterministic canonicalization is not Hermes's fuzzy tool resolution, so write the name Hermes shows.
- A tool whose name says that it sends, such as `slack_post_message` or `GmailSendEmail`. The first word that means sending or reading decides, so `gmail_get_message` is not covered.
- Hermes's own tools that reach a person or another agent, such as `message_agent`, `discord` and `kanban_comment`.

Turn off `egress.recognise_tools` to cover only the names in the list. An empty list turns the whole protection off.

These ways out are not covered:

- The terminal, browser and web tools. The guard and Hermes's own approvals judge those calls.
- The agent's final reply in a chat, and a file it uploads there with a `MEDIA:` line. Neither passes a hook that Petasos can stop.
- A sending tool whose name does not say so, such as `create_issue`. Add it to the list.

Review `egress.taint_namespaces` for source tools whose returned text should be remembered and blocked on a later relay. The [settings reference](../reference/settings.md) describes the fields and their limits.

The taint fence matches normalized substrings, not general data flow. Paraphrases, summaries and re-encoding can evade it. Personal-information detection also does not recognize every balance, merchant or amount as sensitive. Use both as additional controls, alongside restricted destinations and appropriate inference placement.

## Operate the profile

Use Settings in the Petasos tab to configure lists. Check the intended home and scanners with `hermes petasos doctor`. Review [guardrail integrity](../usage/guardrail-integrity.md) so the agent cannot simply weaken those settings through a recognized change. A machine-level pin affects all profiles using that managed directory.

Read [deployment hardening](hardening.md) before admitting unattended access. No live banking connector or model provider was exercised for this guide.
