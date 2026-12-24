# Hermes catalog guards, read only

Catalog clone: `NousResearch/hermes-agent` at `7cc97ea7350a834371e3744e0aa15c27bcc770bc`. Each plugin was checked out at the catalog pin. Source was read. Nothing was installed or executed.

PET-329 named twenty plugins. The ones that actually inspect content are kept below. The rest are listed after the table.

Chat means a user message or the prompt sent to the model. Tool results means the text a tool returns. Tool calls means the planned call and its arguments.

## Content guards

| Plugin | Pin | Chat | Tool results | Tool calls | What the source shows |
|---|---|---|---|---|---|
| injection-guard | `33a44c73` | no | yes, selected tools | no | `tool_execution` middleware scans web, browser, file, mail and similar results, redacts matches, wraps the rest as untrusted data. README: pasted chat is out of scope. |
| injection-shield | `50ef097e` | yes | yes | yes | Hooks: `pre_llm_call`, `transform_tool_result`, `pre_tool_call`, `post_tool_call`, `transform_llm_output`. Default mode is audit. |
| prompt-firewall | `8eb1d893` | notice only | yes | yes | Quarantines injection patterns in tool results. `pre_llm_call` adds a trust-boundary notice and reads the user message for write grants. It does not claim to scan the user message for injection. |
| hermes-guard | `6b8a32db` | yes | no | yes | `pre_llm_call` scans the inbound message. `pre_tool_call` blocks RCE patterns, credential paths and call-id races. No tool-result hook. |
| camel-guard | `4cbfca3a` | yes, for intent | marks as untrusted | yes | After untrusted tool output, sensitive tools need authority from the current user request. Default mode is off. It does not pattern-scan the tool text for injection phrases. |
| agent-security-guard | `c024e244` | turn marker | wraps selected results | yes | Wraps web, search and browser results as data. After outside content, risky tool calls go to approval. It sees tool calls, not the inside of a shell command. |
| umi-custom-qwen4-template-injection-guard | `d2a6eea4` | records model | yes, special tokens | no | Escapes Qwen4 special-token literals in tool results. Not a general injection guard. |
| privacy-shield | `04d8b490` | yes, PII | no injection scan | no | Tokenizes personal data in user messages and outgoing requests. Content guard for PII, not for injection. |
| secret-guard | `b823a9eb` | yes, secrets | yes, secrets | yes, secrets | Blocks or redacts registered secrets in chat, tool calls and tool results. macOS only. |
| secretshield | `d3561130` | replies | post_tool_call | yes | Scans tool-call arguments and finished replies for credential material. |
| hermes-sentinel | `2132c318` | yes, secrets | redacts and truncates | yes, repeats | Blocks a turn whose user message holds a credential-shaped string. Redacts tool results. Not an injection scanner. |
| egress-guard | `6c127c47` | replies | yes, secrets and small counts | yes | Redacts credentials in tool arguments and results. Sends upload-like commands to approval. |

## Named, not kept as content guards

| Plugin | Why it is out |
|---|---|
| hermes-security | Repository security review, not a runtime content guard. |
| hermes-security-plugin | Remote header and pentest lookup tools. |
| hermes-guardian | Tool-call policy by name and path. |
| hermes-safeguard | On-chain transaction guard. |
| hermes-sentinel | Kept above as a credential and loop guard, not an injection guard. |
| sentinel-security | Scans scripts before they run. |
| agent-security-guard | Kept above. |
| aisecuritywarden | Loads secrets from a vault. |
| camel-guard | Kept above. |
| barrier-shield | Optional damper on tool batch sizes. |
| memory-shield | Protects memory files from writes. |
| privacy-shield | Kept above as a PII guard. |
| secret-guard | Kept above as a secret guard. |
| secretshield | Kept above as a secret guard. |
| egress-guard | Kept above as an egress and secret guard. |
| sessionguard | Session checkpoints, not a content guard. |

Also seen and not kept: `injection-range` is a fire drill, `hermes-plugin-guard` reviews plugin code without running it.

## What this means for Petasos

Most catalog injection guards that see tool results do not see chat, or the reverse. `injection-shield` is the one that claims chat, tool results and tool calls together. `hermes-guard` sees chat and tool calls, not tool results. `injection-guard` and `prompt-firewall` see tool results, not a full chat injection scan.

None of these plugins were run. Coverage above is from the catalog entry, `plugin.yaml`, and the hook registration in source.
