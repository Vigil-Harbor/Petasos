# Everyday commands

Run Petasos commands in your own terminal, outside the guarded conversation. Use `--home` or `--profile` when you need to select a particular Hermes profile. After `hermes petasos`, `--profile` finds only profiles of the Hermes home you started, so name a profile of another home by its folder: `--home HOME/profiles/NAME`. Check the home printed by doctor before changing anything.

## Find out what is running

Run `hermes petasos doctor`. Add `--verbose` for paths, versions and each resolved setting's origin, or `--json` for a script. Read the verdict and its next steps. The exit status is 0 when everything is in order, 1 when something needs a look and 2 when doctor could not confirm protection. A profile of the same Hermes that still has the 0.5 plugin counts as something to look at. A profile that is a link to a folder elsewhere is not read: doctor names it, with the command that checks it, and the status stays about the profile you asked for. Doctor examines the install and can ask Hermes to validate the plugin; it does not check that every running agent has restarted.

## Change protection

Use `hermes petasos config set role coding` to select a job, or `hermes petasos config set level strict` to choose strictness. These are examples; consult [jobs and strictness](jobs-and-strictness.md) before choosing. The command uses Hermes's settings writer and tells you when a change applies. It does not take a list; the [configuration guide](configuration.md) says where to set one.

Run `hermes petasos config set enabled false` to pause protection and `hermes petasos config set enabled true` to resume. Paused calls pass unchecked and are recorded. Hermes must still load the plugin for its switch to matter.

## Let a stopped conversation go on

When a conversation reaches the last limit, Petasos stops it. The stop holds after Hermes restarts. The usual way on is a new conversation, because what stopped the old one is still in its history.

`hermes petasos stops` lists the stopped conversations with their ids, the time of the stop, and where and when each began if Hermes can say. `hermes petasos stops lift <id>` lets one go on from a risk score of zero, with no restart. Activity then shows who lifted the stop and when. Run it yourself, in a terminal that Hermes did not open: when the agent tries to, Petasos treats it as a change to its protection, and asks you or refuses. That is the main barrier. As a second one, the command itself refuses when it sees that Hermes ran it for an agent, which an agent can hide.

If a line of the list is damaged, a stop on that line does not hold. `hermes petasos doctor` says so.

Risk scores are not kept. After a restart, a conversation that was close to a stop starts from zero.

## Add a check or repair an install

`hermes petasos scanner add presidio` adds the personal-information check's packages to the plugin's dependency list and asks Hermes to rebuild its environment, then prepares the English model in the new environment. If Hermes cannot build the environment, the list is put back. If preparation cannot finish, it prints what is needed; run the same command again to resume. When the extra is already listed, the list is left alone, Hermes builds nothing for a list it has already built, and preparation runs. `hermes petasos scanner remove presidio` removes that extra and keeps the cached model. Restart Hermes afterwards; a running process keeps its environment. `hermes petasos scanner add prompt_guard` likewise installs and prepares the gated model, prompting once for a token when needed; it exits 2 with the remaining step if setup cannot finish. Neither model downloads during Hermes scans. See [scanner setup](scanners.md) for model prerequisites.

`hermes petasos install --dry-run` previews a development refresh. `hermes petasos install` refreshes the plugin files and this build's wheel and enables the plugin through Hermes.

## Convert a settings file or fix a pin

`hermes petasos config migrate` previews conversion of a flat `petasos:` section. Read its notes before adding `--write`; conversion uses Hermes's writer and leaves the source section in place. A pin prevents profile settings writes.

`hermes petasos pin` and `hermes petasos unpin` preview changes. Read [guardrail integrity](guardrail-integrity.md) before preparing either change with `--write`.

The [generated command reference](../reference/commands.md) contains all arguments and help, including the `hermes petasos` commands registered inside Hermes. Ask for help without making a change:

```bash
hermes petasos config set --help
```
