"""Argument handling for the ``petasos`` command.

The words a person reads are produced by ``doctor``, ``install``, and
``migrate_cmd``. This module only chooses which one to run.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from typing import TYPE_CHECKING, Any

from petasos.hermes.config_set import set_one
from petasos.hermes.doctor import examine, render_json, render_text
from petasos.hermes.home import resolve_hermes_config_path
from petasos.hermes.install import install_plugin, refresh_plugin
from petasos.hermes.invocation import (
    advice_home,
    fresh_shell_home,
    invocation,
    started_in,
    under_hermes,
)
from petasos.hermes.invocation import command as advice_command
from petasos.hermes.migrate_cmd import migrate_profile
from petasos.hermes.pin_cmd import change_pin
from petasos.hermes.scanners_cmd import change_scanner
from petasos.hermes.stops_cmd import add_stops_parser, lift_stop, list_stops
from petasos.hermes.target import resolve_target

if TYPE_CHECKING:
    from pathlib import Path


@invocation(registered=False)
def main(argv: list[str] | None = None) -> int:
    """Parse ``argv`` and run one subcommand. Return the exit status."""
    _survive_any_name()
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return 2 if code is None else int(code)
    if getattr(args, "scanner_command", None) == "prepare":
        return _prepare(args)
    with _advice_for(args):
        return _dispatch(args, parser)


def _survive_any_name() -> None:
    """Print a letter the output cannot carry as an escape instead of crashing.

    Windows sends piped output through a code page that cannot hold every
    name, so a home under one of those names would end the command.
    """
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")


def _advice_for(args: argparse.Namespace) -> contextlib.AbstractContextManager[None]:
    """Retain the target when a plain command in a fresh shell would lose it."""
    home = getattr(args, "home", None)
    profile = getattr(args, "profile", None)
    chosen = None
    # A target that cannot be resolved is reported by the command itself.
    with contextlib.suppress(Exception):
        target, _reason = resolve_target(home=home, profile=profile)
        # Plain commands are suggested only when a fresh shell provably
        # reaches this same home.
        explicit = home is not None or profile is not None
        chosen = target if explicit else fresh_shell_home(target)
    return advice_home(chosen)


def _dispatch(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    command = getattr(args, "command", None)
    if command == "doctor":
        return _doctor(args)
    if command == "hermes":
        if getattr(args, "hermes_command", None) == "refresh":
            return _refresh(args)
        if getattr(args, "hermes_command", None) in {"pin", "unpin"}:
            return _pin(args, remove=args.hermes_command == "unpin")
        if getattr(args, "hermes_command", None) != "install":
            print(
                f"Choose a hermes command. Try: {advice_command('hermes install')} --help",
                file=sys.stderr,
            )
            return 2
        return _install(args)
    if command == "config":
        return _config(args)
    if command == "scanner":
        if getattr(args, "scanner_command", None) == "prepare":
            return _prepare(args)
        return _scanner(args)
    if command == "stops":
        return _stops(args)
    parser.print_help(sys.stderr)
    return 2


def _doctor(args: argparse.Namespace) -> int:
    try:
        try:
            home, reason = resolve_target(home=args.home, profile=args.profile)
        except ValueError as exc:
            print(" ".join(str(exc).splitlines()), file=sys.stderr)
            return 2
        report = examine(home, home_reason=reason)
        if args.json:
            sys.stdout.write(render_json(report))
        else:
            sys.stdout.write(
                render_text(report, verbose=bool(args.verbose), color=_color(args.json))
            )
        return report.exit_code
    except Exception as exc:
        print(f"Doctor could not confirm protection ({type(exc).__name__}).", file=sys.stderr)
        return 2


def _tell(text: str) -> None:
    """Print ``text`` now, so a person can read it before the next write."""
    sys.stdout.write(text)
    sys.stdout.flush()


def _tell_home(home: Path, reason: str) -> None:
    _tell(f"Home: {home} ({reason})\n")


def _install(args: argparse.Namespace) -> int:
    if args.run and not args.released:
        print(
            "--run only applies to the released installer. "
            "The development install writes the plugin files itself. "
            "Add --released --run to run Hermes's installer.",
            file=sys.stderr,
        )
        return 2
    try:
        home, reason = resolve_target(home=args.home, profile=args.profile)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    result = install_plugin(
        home,
        home_reason=reason,
        dry_run=bool(args.dry_run),
        force=bool(args.force),
        released=bool(args.released),
        run=bool(args.run),
        color=_color(False),
        tell=_tell,
    )
    sys.stdout.write(result.text)
    return result.exit_code


def _refresh(args: argparse.Namespace) -> int:
    try:
        home, reason = resolve_target(home=args.home, profile=args.profile)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    _tell_home(home, reason)
    result = refresh_plugin(home, home_reason=reason, color=_color(False))
    sys.stdout.write(result.text)
    return result.exit_code


def _refresh_parser(sub: Any) -> None:
    parser = sub.add_parser(
        "refresh",
        help="Ask Hermes to load the development wheel already saved in the plugin directory.",
    )
    _target_flags(parser)


def _pin(args: argparse.Namespace, *, remove: bool) -> int:
    try:
        home, reason = resolve_target(home=args.home, profile=args.profile)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    _tell_home(home, reason)
    text, code = change_pin(
        home,
        remove=remove,
        write=bool(args.write),
        accept_profile_changes=bool(getattr(args, "accept_profile_changes", False)),
    )
    sys.stdout.write(text)
    return code


def _pin_parsers(sub: Any) -> None:
    for name in ("pin", "unpin"):
        parser = sub.add_parser(name, help="Fix settings at machine level, or remove that pin.")
        _target_flags(parser)
        parser.add_argument("--write", action="store_true", help="Prepare the change shown above.")
        if name == "unpin":
            parser.add_argument(
                "--accept-profile-changes",
                action="store_true",
                help="Accept the profile changes that will take effect when the pin is removed.",
            )


def _scanner(args: argparse.Namespace) -> int:
    action = getattr(args, "scanner_command", None)
    if action not in {"add", "remove"}:
        print(
            f"Choose add or remove. Try: {advice_command('scanner add')} prompt_guard",
            file=sys.stderr,
        )
        return 2
    try:
        home, reason = resolve_target(home=args.home, profile=args.profile)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    _tell_home(home, reason)
    text, code = change_scanner(home, str(args.name), present=action == "add")
    sys.stdout.write(text)
    return code


def _prepare(args: argparse.Namespace) -> int:
    from petasos.scanners.prepare import PrepareContext, prepare, terminal_attached
    from petasos.scanners.registry import spec_for

    spec = spec_for(str(args.name))
    if spec is None:
        print("There is no scanner with that name.", file=sys.stderr)
        return 2
    result = prepare(
        spec,
        PrepareContext(
            interactive=terminal_attached(),
            retry_command=args.retry_command or f"petasos scanner prepare {spec.id}",
            # Standard output carries the result alone, so a caller can parse it.
            notify=lambda sentence: print(sentence, file=sys.stderr, flush=True),
        ),
    )
    if args.json:
        print(json.dumps({"state": result.state, "sentence": result.sentence}))
    else:
        print(result.sentence)
    return 0 if result.ready else 2


def _config(args: argparse.Namespace) -> int:
    action = getattr(args, "config_command", None)
    if action == "migrate":
        return _migrate(args)
    if action == "set":
        return _config_set(args)
    hint = advice_command("config set --help")
    print(f"Choose a config command. Try: {hint}", file=sys.stderr)
    return 2


def _config_set(args: argparse.Namespace) -> int:
    try:
        home, reason = resolve_target(home=args.home, profile=args.profile)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    _tell_home(home, reason)
    text, code = set_one(home, str(args.key), str(args.value))
    sys.stdout.write(text)
    return code


def _migrate(args: argparse.Namespace) -> int:
    try:
        home, reason = resolve_target(home=args.home, profile=args.profile)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.write:
        _tell_home(home, reason)
    result = migrate_profile(
        home,
        home_reason=reason,
        write=bool(args.write),
        proceed=bool(args.proceed),
    )
    sys.stdout.write(result.text)
    return result.exit_code


def _stops(args: argparse.Namespace) -> int:
    try:
        home, _reason = resolve_target(home=args.home, profile=args.profile)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    lifting = getattr(args, "stops_command", None) == "lift"
    text, code = lift_stop(home, str(args.id)) if lifting else list_stops(home)
    sys.stdout.write(text)
    return code


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="petasos",
        description="Set up Petasos and check that it is protecting a Hermes agent.",
    )
    sub = parser.add_subparsers(dest="command")

    doctor = sub.add_parser(
        "doctor",
        help="Say whether Petasos is protecting one Hermes profile, and what to do if it is not.",
    )
    _target_flags(doctor)
    doctor.add_argument(
        "--json",
        action="store_true",
        help="Print the same report as JSON for a script.",
    )
    doctor.add_argument(
        "--verbose",
        action="store_true",
        help="Add paths, versions, and every setting with where it came from.",
    )
    doctor.set_defaults(command="doctor")

    hermes = sub.add_parser("hermes", help="Install Petasos into a Hermes profile.")
    hermes_sub = hermes.add_subparsers(dest="hermes_command")
    _pin_parsers(hermes_sub)
    _refresh_parser(hermes_sub)
    install = hermes_sub.add_parser(
        "install",
        help="Put the plugin in place and turn it on. Running it again updates the files.",
    )
    _target_flags(install)
    install.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would change, and change nothing.",
    )
    install.add_argument(
        "--force",
        action="store_true",
        help="Replace a plugin directory that is not already Petasos.",
    )
    install.add_argument(
        "--released",
        action="store_true",
        help=(
            "Print the README's install command, for this home, instead of writing files. "
            "A normal install runs that command directly and does not need this option."
        ),
    )
    install.add_argument(
        "--run",
        action="store_true",
        help="With --released, run that command from this Python.",
    )
    install.set_defaults(command="hermes", hermes_command="install")

    config = sub.add_parser("config", help="Work with Petasos settings.")
    config_sub = config.add_subparsers(dest="config_command")
    migrate = config_sub.add_parser(
        "migrate",
        help="Show the new settings that match an old petasos: section.",
    )
    _target_flags(migrate)
    migrate.add_argument(
        "--write",
        action="store_true",
        help="Store the new settings through Hermes. The old section is left in place.",
    )
    migrate.add_argument(
        "--proceed",
        action="store_true",
        help="With --write, store the settings even when some old values were not copied.",
    )
    migrate.set_defaults(command="config", config_command="migrate")
    _add_config_set(config_sub)

    _scanner_parser(sub)
    add_stops_parser(sub, _target_flags)
    return parser


def _scanner_parser(sub: Any) -> None:
    scanner = sub.add_parser(
        "scanner",
        help="Add or remove one scanner's packages in the environment Hermes runs.",
    )
    scanner_sub = scanner.add_subparsers(dest="scanner_command")
    prepare = scanner_sub.add_parser(
        "prepare", help="Prepare an installed scanner for use in this Python environment."
    )
    prepare.add_argument("name", help="Scanner name, for example presidio.")
    prepare.add_argument("--json", action="store_true", help="Print setup state as JSON.")
    prepare.add_argument("--retry-command", help=argparse.SUPPRESS)
    for name, help_text in (
        (
            "add",
            "Install and prepare one scanner for use after a restart. "
            f"Example: {advice_command('scanner add prompt_guard')}",
        ),
        (
            "remove",
            "Remove one scanner's packages. "
            f"Example: {advice_command('scanner remove prompt_guard')}",
        ),
    ):
        parser = scanner_sub.add_parser(name, help=help_text, description=help_text)
        parser.add_argument(
            "name",
            help="Scanner name, for example prompt_guard, presidio, or semgrep.",
        )
        _target_flags(parser)
        parser.set_defaults(command="scanner", scanner_command=name)


def _add_config_set(config_sub: Any) -> None:
    example = advice_command("config set scanners.semgrep.enabled off")
    setter = config_sub.add_parser(
        "set",
        help=f"Change one setting. Example: {example}",
        description=f"Change one setting. Example: {example}",
    )
    setter.add_argument("key", help="The setting, such as scanners.semgrep.enabled or role.")
    setter.add_argument(
        "value",
        help="The new value: true or false for switches; a choice such as off or balanced.",
    )
    _target_flags(setter)
    setter.set_defaults(command="config", config_command="set")


def _target_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--home",
        help="Hermes home to use. The default is the one the plugin would use.",
    )
    text = "Profile name under that home. 'default' is the home with no profile."
    if under_hermes():
        text += (
            " Hermes reads this too, and stops when the home it starts in has no such "
            "profile. For a profile that only the home you name has, leave this out and "
            "name the profile's folder: --home HOME/profiles/NAME."
        )
    parser.add_argument("--profile", help=text)


@invocation(registered=True)
def install_registered_cli(parser: argparse.ArgumentParser) -> None:
    """Add Petasos subcommands to the parser Hermes created for ``hermes petasos``.

    Hermes calls this while it is building ``hermes --help``. The handler is
    :func:`run_registered`, which Hermes sets as the command function.
    """
    sub = parser.add_subparsers(dest="petasos_command")
    _pin_parsers(sub)
    _refresh_parser(sub)
    doctor = sub.add_parser(
        "doctor",
        help="Say whether Petasos is protecting this profile, and what to do if it is not.",
    )
    _target_flags(doctor)
    doctor.add_argument(
        "--json",
        action="store_true",
        help="Print the same report as JSON for a script.",
    )
    doctor.add_argument(
        "--verbose",
        action="store_true",
        help="Add paths, versions, and every setting with where it came from.",
    )
    install = sub.add_parser(
        "install",
        help="Refresh the plugin files for this profile and turn the plugin on.",
    )
    _target_flags(install)
    install.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would change, and change nothing.",
    )
    install.add_argument(
        "--force",
        action="store_true",
        help="Replace a plugin directory that is not already Petasos.",
    )
    install.add_argument(
        "--released",
        action="store_true",
        help=(
            "Print the README's install command, for this home, instead of writing files. "
            "A normal install runs that command directly and does not need this option."
        ),
    )
    install.add_argument(
        "--run",
        action="store_true",
        help="With --released, run that command from this Python.",
    )
    config = sub.add_parser("config", help="Work with Petasos settings.")
    config_sub = config.add_subparsers(dest="config_command")
    migrate = config_sub.add_parser(
        "migrate",
        help="Show the new settings that match an old petasos: section.",
    )
    _target_flags(migrate)
    migrate.add_argument(
        "--write",
        action="store_true",
        help="Store the new settings through Hermes. The old section is left in place.",
    )
    migrate.add_argument(
        "--proceed",
        action="store_true",
        help="With --write, store the settings even when some old values were not copied.",
    )
    _add_config_set(config_sub)
    _scanner_parser(sub)
    add_stops_parser(sub, _target_flags)


@invocation(registered=True)
def run_registered(args: argparse.Namespace) -> int:
    """Run the subcommand Hermes parsed for ``hermes petasos``. Return the exit status."""
    if getattr(args, "home", None) is not None and getattr(args, "profile", None) is None:
        args.profile = _profile_hermes_took()
    with started_in(resolve_hermes_config_path().path.parent), _advice_for(args):
        return _dispatch_registered(args)


def _profile_hermes_took() -> str | None:
    """The ``--profile`` typed after ``petasos``, which Hermes reads and removes first.

    Without ``--home`` it already chose the home. With one, that choice is
    replaced, and the profile is under the home that was named. Typed before
    ``petasos`` it only says where Hermes starts, as in the commands Petasos
    prints, and the words after it are still as they were typed. The module is
    not imported here: importing it applies the flag again.
    """
    if "petasos" in sys.argv:
        words = sys.argv[sys.argv.index("petasos") :]
        if sys.orig_argv[-len(words) :] == words:
            return None
    asked = getattr(sys.modules.get("hermes_cli.main"), "explicit_cli_profile", None)
    name = asked() if callable(asked) else None
    return name if isinstance(name, str) else None


def _dispatch_registered(args: argparse.Namespace) -> int:
    command = getattr(args, "petasos_command", None)
    if command == "doctor":
        return _doctor(args)
    if command == "install":
        return _install(args)
    if command == "refresh":
        return _refresh(args)
    if command in {"pin", "unpin"}:
        return _pin(args, remove=command == "unpin")
    if command == "config":
        return _config(args)
    if command == "scanner":
        if getattr(args, "scanner_command", None) == "prepare":
            return _prepare(args)
        return _scanner(args)
    if command == "stops":
        return _stops(args)
    print(
        "Choose a command: doctor, install, refresh, scanner, stops, or config migrate.",
        file=sys.stderr,
    )
    return 2


def _color(json_output: bool) -> bool:
    if json_output:
        return False
    return sys.stdout.isatty()
