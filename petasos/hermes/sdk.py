"""Let a plugin written for Hermes's plugin SDK run the same adapter.

An SDK plugin gets typed events and a services object, where ``register`` in
``petasos.hermes.plugin`` expects a context and keyword arguments. This module
turns one into the other. It decides nothing, and it imports nothing from
Hermes: the plugin directory does that.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from petasos.hermes.commands import install_registered_cli, run_registered
from petasos.hermes.home import resolve_hermes_config_path
from petasos.hermes.host import plugin_loaded

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping


class Settings(Protocol):
    """The SDK's ``services.settings``."""

    def get(self, key: str, default: object = None) -> object:
        """The stored setting, or ``default`` when it was never set."""
        ...


class Event(Protocol):
    """What every SDK event says about its own fields."""

    @property
    def present(self) -> frozenset[str]:
        """The fields Hermes supplied."""
        ...

    @property
    def empty_ids(self) -> frozenset[str]:
        """The ids Hermes supplied as an empty string, which read as None."""
        ...


class SdkHost:
    """What ``register`` uses of a Hermes context. It holds one home's handlers."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        # Hermes binds the profile's home while it runs a plugin's setup.
        self.home_path = resolve_hermes_config_path().path.parent
        self.hooks: dict[str, list[Callable[..., object]]] = {}

    def get_config(self, key: str, default: object = None) -> object:
        """The stored setting, or ``default`` when it was never set."""
        return self._settings.get(key, default)

    def register_hook(self, name: str, handler: Callable[..., object]) -> None:
        """Keep ``handler`` for :meth:`deliver`."""
        self.hooks.setdefault(name, []).append(handler)

    def wrap_tool(self, handler: Callable[..., object]) -> None:
        """Keep the check that runs after Hermes's questions and before the tool."""
        self.register_hook("before_run", handler)

    def has_plugin(self, plugin_id: str) -> bool:
        """Whether another plugin runs in this home."""
        return plugin_loaded(plugin_id)

    def register_cli_command(self, *_command: object) -> None:
        """Nothing to do: the plugin declares :func:`commands` before setup runs."""

    def deliver(self, name: str, event: Event) -> object:
        """Call the handler for ``name`` with the arguments Hermes gave the event."""
        (handler,) = self.hooks[name]
        fields = {field: getattr(event, field) for field in event.present}
        return handler(**fields | dict.fromkeys(event.empty_ids, ""))


@dataclass(frozen=True)
class Command:
    """One ``hermes petasos`` command, in the terms the SDK declares it with."""

    name: str
    help: str
    arguments: tuple[Mapping[str, object], ...]
    run: Callable[[Mapping[str, object]], int]


def commands() -> tuple[Command, ...]:
    """Every command ``hermes petasos`` has, read from the parser that defines them."""
    parser = argparse.ArgumentParser(prog="hermes petasos")
    install_registered_cli(parser)
    return tuple(_walk(parser, "petasos", "Check Petasos and update its settings.", {}))


def _walk(
    parser: argparse.ArgumentParser, name: str, summary: str, chosen: Mapping[str, object]
) -> Iterator[Command]:
    arguments = []
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            summaries = {item.dest: item.help or "" for item in action._choices_actions}
            for word, child in action.choices.items():
                yield from _walk(
                    child, f"{name} {word}", summaries[word], {**chosen, action.dest: word}
                )
        elif not isinstance(action, argparse._HelpAction):
            arguments.append(_argument(action))
    fixed = {**chosen, **parser._defaults}

    def run(values: Mapping[str, object]) -> int:
        return run_registered(argparse.Namespace(**{**fixed, **values}))

    yield Command(name, summary, tuple(arguments), run)


def _argument(action: argparse.Action) -> Mapping[str, object]:
    """One option or word. A kind this does not know is an error, not a guess."""
    flag = isinstance(action, argparse._StoreTrueAction)
    if not flag and (type(action) is not argparse._StoreAction or action.nargs is not None):
        raise TypeError(f"No SDK form for the argument {action.dest}")
    hidden = action.help == argparse.SUPPRESS
    return {
        "name": action.option_strings[0] if action.option_strings else action.dest,
        "help": "" if hidden else action.help or "",
        "flag": flag,
        "hidden": hidden,
    }
