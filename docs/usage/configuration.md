# Configuration

Petasos stores its Protection switch, job, strictness and overrides through Hermes's plugin-settings writer, under `plugins.entries.petasos.settings`. The library resolves the same settings document into one immutable `PetasosConfig` tree.

Start with [jobs and strictness](jobs-and-strictness.md). Use Settings in the Petasos tab of the Hermes web dashboard (`hermes dashboard`) for individual changes, or [everyday commands](commands.md) to change a simple value. Settings reports when the change applies. A running agent retains restart-bound values until it restarts. Hermes plans to remove that dashboard; Petasos keeps protecting without it.

`config set` changes one simple value. It refuses a list, such as `egress.sink_tools`. Set a list in Settings, or write it in the profile's `config.yaml`, beside the settings already there:

```yaml
plugins:
  entries:
    petasos:
      settings:
        overrides:
          egress:
            sink_tools:
              - mcp_mail_send
```

`mcp_mail_send` stands for your own tool's name. The list replaces the default list. `hermes petasos doctor` names the home that holds the file, and `hermes petasos doctor --verbose` shows the list in use.

The [generated settings reference](../reference/settings.md) lists every path, label, help sentence, type, choice, bound, default and restart requirement. [Generated layer tables](../reference/layers.md) show what the job and strictness contribute. The [generated rule reference](../reference/rules.md) lists each built-in rule and whether it can be turned off. Hand-written configuration does not bypass validation.

Secrets are supplied separately from settings; see [credentials](../deployment/credentials.md). Library callers can build a tree directly or resolve a settings document; see [library use](library.md).
