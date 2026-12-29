# Guardrail integrity

This page is about an agent that tries to switch off or loosen its own protection. Petasos asks about, or refuses, the changes it recognizes, such as disabling the plugin, editing its settings, or removing its files or package.

It does not recognize every one. It reads tool names, paths and command text, so a disguised command can get past it, and some changes that weaken protection are not on its list. This holds for all three states below. To rule such changes out, the agent's account must not be able to write those files: see [deployment hardening](../deployment/hardening.md).

Doctor and Overview report the state. The setting is `tools.self_change`; its choices and the session approval duration are in the [settings reference](../reference/settings.md).

## Open

This is the default. A change Petasos recognizes needs a fresh approval from a person. When nobody can answer, it is refused, also when you allowed the same kind of change earlier in that conversation. Hermes 0.23.x does not tell Petasos that a turn started by itself, so there your earlier session approval still covers such a turn; Hermes 1.0.7 and 1.1.0 do. The [hardening guide](../deployment/hardening.md#before-unattended-work) lists the turns Petasos cannot tell apart. A one-call approval covers that call. A session approval covers later changes of the same kind only, and the question says what that kind covers: a yes to a restart does not cover switching Petasos off. The [table of kinds](../architecture/guardrail-integrity.md#kinds-of-change) has every rule. The approval expires after the configured duration, when the session ends or when Hermes is restarted, whichever comes first. It does not carry into another conversation. A standing Hermes approval does not grant future guardrail changes: Petasos gives later requests new keys. If the host would approve without asking a person, Petasos blocks the change.

**Beside another plugin.** Hermes shows a person one plugin's question for each tool call: that of the plugin it loaded first. It loads them by name, unless one says it needs another first. If a plugin that checks tool calls loads before Petasos, you could be answering its question and not Petasos's, and a yes would let the change through. So the agent then cannot change Petasos's protection at all, whatever anyone answers, and cannot send a key or credential file that Petasos would ask about. That includes a command over 10,000 characters that sends one, which Petasos leaves to Hermes to ask about when it is shorter. This holds even if that plugin never asks, because Petasos cannot know. The refusal names the plugin and tells you to make the change yourself, outside the agent. Try it cannot see the agent's other plugins, so it answers as if there were none. Everything else works as before, and a plugin that loads after Petasos changes nothing. A default Hermes has no such plugin switched on. `disk-cleanup`, which ships with it, is one once you enable it. `security-guidance` also checks tool calls, but loads after Petasos.

Petasos also asks about a command it cannot read, such as text run from a variable. An answer to that covers the one call, even when you choose "for this session". Hermes shows that choice on every question, and Petasos cannot remove it. The same holds when Petasos asks about a command that sends a key or credential file to another machine: the next one is asked about again, for the same file too.

## Blocked

Changes Petasos recognizes are refused, even when a person is there. The support job starts in this state. For any other job, turn it on in your terminal:

```bash
hermes petasos config set tools.self_change never
```

It applies from the agent's next tool call. You can still change settings yourself, in your terminal or the settings form.

## Pinned

A pin fixes the complete Petasos settings, both Hermes plugin lists and the effective plugin-check timeout in Hermes's managed configuration. Petasos reads the pinned settings whole instead of merging in profile values. A protected pin file and directory require administrator access to change. The settings form and Petasos settings commands refuse profile writes while that pin is in force.

**A pin applies to every profile on the machine using that managed directory.** The profile used to take the snapshot does not limit its scope. Both plugin lists are fixed as whole lists, so profile settings cannot add a plugin to them or take one off.

Run `hermes petasos pin` to preview the values and scope. With `--write`, the command either replaces an already writable managed file or prepares a private merged document and prints system commands for an administrator to review and run. Never run Petasos or Python with administrator rights. Run `hermes petasos doctor` afterwards.

`hermes petasos unpin` previews removal and `--write` carries it out. When a profile holds settings that differ from the pin, the preview lists them and `--write` refuses, because they would take effect. Review them, then use `--accept-profile-changes --write`.

## Read the limits

A pin does not protect plugin files, the Python environment, the event record or the list of stopped conversations. Run `hermes petasos doctor` after any change to plugins, pinned or not. A pin does not install Petasos in a profile that lacks it, and it does not stop safe mode, which starts Hermes without Petasos. An account that can redirect `HERMES_MANAGED_DIR` can bypass the managed directory. Keep those surfaces outside the agent's control with operating-system permissions and isolation.

Doctor distinguishes a full pin from a partial pin, a writable pin, a pin not in force and a changed profile. A writable pin does not protect settings from the same account. A manually written managed file without Petasos's pin record can leave mapping entries and unset values open. Do not treat those states as pinned protection.

The [design and isolated evidence](../architecture/guardrail-integrity.md) record the tested limits. Administrator ownership and native Windows pinning were not exercised. See [deployment hardening](../deployment/hardening.md) for the surrounding controls.
