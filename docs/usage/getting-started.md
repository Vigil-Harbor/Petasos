# Getting started with Hermes

Petasos checks an agent's tool calls and the text tools return. Install it in each Hermes profile you want guarded. It needs Hermes 0.23.1 or newer.

## Install and check

Run this in your terminal:

```bash
hermes plugins install https://github.com/Vigil-Harbor/Petasos.git#hermes-plugin/petasos --enable --yes-deps
```

If the profile already has Petasos 0.5, follow [upgrading](upgrading.md) instead: Hermes will not install over it.

Restart Hermes after installation so it uses the new environment. Run `hermes petasos doctor`; its first line says whether this profile is protected. `hermes dashboard` opens the Hermes web dashboard, which holds the Petasos tab. On current Hermes versions it prints a link that signs your browser in once; the dashboard's address alone shows a sign-in page. Read the report's next steps if a check is missing, settings are rejected, or Hermes is not loading Petasos. The report checks the install; it does not prove that every running agent has adopted a change.

Hermes plans to remove that dashboard. Petasos protects your agent without it: doctor says whether you are protected, and [everyday commands](commands.md) change the settings.

### When Petasos is not loaded

Hermes may say that `petasos` is not a command, or the Petasos tab may say it is not loaded. Run:

```bash
hermes plugins doctor petasos
```

An `ERROR` line gives the reason Hermes could not load the plugin, for example a missing Python module. The agent is not protected while that error stands, even though `hermes plugins list` shows the plugin as enabled. Run the README's install command again with `--force` added, which replaces the plugin with the current release. It also removes any optional check you had added, so add each one back with `hermes petasos scanner add presidio` or `hermes petasos scanner add prompt_guard`. Then restart Hermes and run `hermes petasos doctor`. If there is no error, the dashboard probably started before the plugin was turned on: restart it.

### Which Hermes home a command uses

If you have more than one Hermes home or profile, check the target before you change anything. A `petasos` command run without `--home` picks the first of these that is set:

1. the `HERMES_HOME` environment variable;
2. the profile you made active in Hermes;
3. Hermes's default home.

On Windows, `HERMES_HOME` may already be set for your account. Then `petasos doctor` reads that home and `petasos hermes install` writes to it. The `Home:` line in doctor's report shows the directory and why it was chosen. `petasos hermes install --dry-run` shows the target and writes nothing. To choose one yourself, add `--home` with the directory, and `--profile` with a profile's name.

## Install a checkout

This is for people working on Petasos itself. With the checkout installed in your Python environment, run `petasos hermes install`. This packages that build as a wheel under `petasos-wheels` in your Hermes home and asks Hermes to install it into the environment new Hermes processes use. Every profile shares that environment, so the other profiles you installed this way move to the same build; the command names them first. Running the command again refreshes the plugin files and wheel. When that Python has no Hermes in it, the command writes the files and prints the Hermes command that turns the plugin on.

Use `petasos hermes install --dry-run` to preview the development install. Add `--home /tmp/petasos-docs-home` when you want a throwaway target rather than the home Hermes selects. `--profile` selects a named profile under the target home; see the [command reference](../reference/commands.md).

A profile you export does not carry the build with it. After importing it into another Hermes, run `petasos hermes install` for that profile there. Until you do, one of two things happens. If the Python that Hermes itself runs on already has a Petasos the plugin can use, the profile runs with that build, which may not be the one you exported. If not, Petasos blocks the profile's tool calls and prints that command.

## Make the two choices

Choose a job and strictness in Overview or Settings. [Jobs and strictness](jobs-and-strictness.md) explains how the choices combine. Settings shows individual changes and says which need a restart. Hermes Desktop also exposes the basic plugin settings.

Overview shows which checks are running or missing. [Scanner setup](scanners.md) explains how to add one. Activity shows recorded enforcement events. Try it checks a sample using a private trial: it runs no tool, changes no conversation and adds no Activity record. Its risk score describes that input alone.

## Check who can change protection

Hermes's plugin list controls whether Petasos loads. Petasos's Protection switch pauses its checks while the plugin stays loaded. Doctor and Overview show both switches.

Read [guardrail integrity](guardrail-integrity.md) before allowing unattended work or handing the agent powerful tools. A recognized attempt to change a guardrail needs a person or is refused. It is always refused while another plugin that checks tool calls loads before Petasos, such as Hermes's own `disk-cleanup` or `security-guidance`; [that page](guardrail-integrity.md#open) says why. Account permissions still determine what a disguised write can change.

The [host evidence](../architecture/hermes-host-facts.md) records isolated checks and two live ones. A running gateway used a saved setting from the agent's next tool call. A kanban worker that started before a change has not been checked; verify settings refresh there yourself.
