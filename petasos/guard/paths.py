# What a word names, the links on the way and the folders above share one cache and one budget.
"""Match owned paths, directories, and wildcard forms."""

from __future__ import annotations

import fnmatch
import math
import os
import posixpath
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from petasos.guard import disk
from petasos.guard.bounds import _SEEN_LIMIT, _TOO_LONG, _UNREADABLE, _Work
from petasos.guard.surface import _KINDS, GuardrailHit, GuardrailSurface, path_kind

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from petasos.guard.shell import _Rules


_MAX_BRACES = 64
# Links followed on the way to one path, the most Linux follows too.
_MAX_LINKS = 40
# The longest text a link can hold on Linux. A link that would lead further is not read.
_MAX_LINK_TEXT = 4096
# The tag Windows gives a junction.
_JUNCTION = 0xA0000003
_GLOB = re.compile(r"[*?\[]")
_BRACES = re.compile(r"\{([^{}]*)\}")
_BASH_DRIVE = re.compile(r"/(?:(?:cygdrive|mnt)/)?([A-Za-z])(/.*)?")
_DRIVE_PREFIX = re.compile(r"[A-Za-z]:")
# What stands before the drive or the device in a device path.
_DEVICE = re.compile(r"//[?.]/|/\?\?/")
# A drive's administrative share on this machine: //localhost/C$/x is C:/x.
_ADMIN_SHARE = re.compile(
    r"(?://\?/UNC/|//)(?:localhost|127(?:\.\d{1,3}){3})/([A-Za-z])\$(/.*)?", re.IGNORECASE
)

# A variable a word names, written $NAME or ${NAME}.
_VAR_NAME = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)")
_VAR_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")

# The word as written, the values of the variables it names, the working
# directory, HERMES_HOME, HOME, ``above``, ``hedge``, ``links``, ``wild``,
# ``made``, ``tree``, ``unlinks`` and ``reader``.
_SeenKey = tuple[
    str,
    tuple[tuple[str, str | None], ...],
    str,
    str,
    str,
    bool,
    bool,
    str,
    bool,
    bool,
    bool,
    bool,
    int,
]

# The words of one command.
_Argv = tuple[str, ...]

# How the links on the way to a path count (see ``_match_path``).
_Links = Literal["replaced", "entered", "ignored", "removed"]


@dataclass(frozen=True, slots=True)
class _Owned:
    """Protected paths with their kinds, and the roots they are kept in."""

    paths: Mapping[str, str]
    roots: tuple[str, ...]
    # Where the links on the way to those paths and roots stand. Removing or
    # replacing one changes what the protected path is; passing through does not.
    links: Mapping[str, str] = field(default_factory=dict)
    # Where such a link leads. A folder there that holds a protected path
    # counts as one inside a root does.
    linked_roots: tuple[str, ...] = ()
    # The same paths and roots as written through those links. A wildcard is
    # compared as text, so one that stands before a link needs this spelling.
    spelled: Mapping[str, str] = field(default_factory=dict)
    spelled_roots: tuple[str, ...] = ()
    # Links the call's own commands make to a protected path or a folder above
    # one, which are not on the disk yet, and the commands that made them
    # (see ``_note_link``).
    made: dict[str, str] = field(default_factory=dict, compare=False, repr=False)
    # Links the call makes that lead anywhere else. A ``..`` after one can
    # still reach a protected path.
    others: dict[str, str] = field(default_factory=dict, compare=False, repr=False)
    # Where a copy or move in the call puts folders, and which ones it takes
    # there. The links already in them go along (see ``_from_copies``). These
    # only add a reading: they never enter ``makers``, which sets one aside.
    # Each is kept with the command that did it. Read again in a loop, that
    # command puts the same links there and does not write through them.
    carried: dict[str, tuple[tuple[str, int], ...]] = field(
        default_factory=dict, compare=False, repr=False
    )
    # The same for a name or place written with a wildcard: the folder the
    # names land in, the wildcard they match, and the folder they come from.
    carried_wild: dict[tuple[str, str, str, int], None] = field(
        default_factory=dict, compare=False, repr=False
    )
    # What the call moves away or removes, where the disk no longer tells what
    # is there, and the folders it makes.
    gone: set[str] = field(default_factory=set, compare=False, repr=False)
    born: set[str] = field(default_factory=set, compare=False, repr=False)
    makers: set[int] = field(default_factory=set, compare=False, repr=False)
    # Each copy, move or ``ln`` by its words. The number stands for the command
    # above, so its words are not hashed again for every file it names.
    numbers: dict[_Argv, int] = field(default_factory=dict, compare=False, repr=False)
    # Whether the call's commands run once, in the order written, with nothing
    # filled in by another command. Only then may a form that is known to be
    # harmless be left alone.
    straight: bool = field(default=False, compare=False)
    # One is made for each recognition, so the fields below are its own: the
    # work it has left, the answers it has already worked out, and the rules it
    # compares with (see ``shell._rules_for``). A long line is judged from
    # several starting words, and the same words come round again. The cache
    # of answers keeps at most ``_SEEN_LIMIT`` characters.
    work: _Work = field(default_factory=_Work, compare=False, repr=False)
    # A protected file the call only sends (see ``GuardrailHit.sent``).
    sent: list[GuardrailHit] = field(default_factory=list, compare=False, repr=False)
    seen: dict[_SeenKey, GuardrailHit | None] = field(
        default_factory=dict, compare=False, repr=False
    )
    rules: list[tuple[GuardrailSurface, _Rules]] = field(
        default_factory=list, compare=False, repr=False
    )
    # Where a name may stand when the folder a command runs in is not known (see
    # ``folders_near``).
    near: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # Kinds of change already found, which this reading passes over (see ``new``).
    found: frozenset[str] = frozenset()
    # Where each path already looked up leads, or ``None`` where nothing stands
    # (see ``_leads``).
    places: dict[str, str | None] = field(default_factory=dict, compare=False, repr=False)
    # The text of each link already read, or ``None`` for what is not a link.
    targets: dict[str, str | None] = field(default_factory=dict, compare=False, repr=False)

    def new(self, kind: str, target: str) -> GuardrailHit | None:
        """A change to report, or ``None`` when one of its kind was found before."""
        return None if kind in self.found else GuardrailHit(kind, target)

    def forget(self) -> None:
        """Drop what a reading noted of the call's own links, folders and answers."""
        for noted in (self.made, self.others, self.carried, self.carried_wild):
            noted.clear()
        for places in (self.gone, self.born, self.makers, self.sent):
            places.clear()
        self.relinked()

    def number(self, argv: _Argv) -> int:
        """The number of the command with these words, from 1. The same words have the same one."""
        return self.numbers.setdefault(argv, len(self.numbers) + 1)

    def relinked(self, maker: int | None = None) -> None:
        """Note that paths lead somewhere else now: earlier answers no longer hold.

        ``maker`` made the link itself, so when it is read again it does not
        write through that link.
        """
        if maker is not None:
            self.makers.add(maker)
        self.seen.clear()
        self.work.retained = 0


# Stands for a folder that is not known. It is on no disk, and deep enough that a
# few ``..`` stay beneath it.
UNSEEN = os.path.join(os.path.abspath(os.sep), "petasos-unseen", *["-"] * 16)


# A part of a folder's name that only the shell can work out, ``%X%`` in cmd.
_WORKED_OUT = re.compile(r"[$`]|%[^%/\\]+%")
_FOLDER_MARKS = re.compile(r"[$`)}%]")


def _unknown_folder(raw: str, env: Mapping[str, str]) -> tuple[str, ...]:
    """Where ``raw`` may lead when the shell works a part of it out, else nothing.

    What stands after that part is kept, so ``$X/.hermes`` is still a ``.hermes``.
    """

    def literal(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(2)
        # Expansion is one pass: characters in a value are literal, not more syntax.
        return _FOLDER_MARKS.sub(" ", env[name]) if name in env else match.group(0)

    syntax = _VAR_REFERENCE.sub(literal, raw)
    if not _WORKED_OUT.search(syntax):
        return ()
    text = _expand_vars(raw, env).replace("\\", "/")
    end = max(match.end() for match in _FOLDER_MARKS.finditer(syntax))
    rest = text[end:].partition("/")[2]
    below = [part for part in posixpath.normpath(rest).split("/") if part not in {".", ".."}]
    return tuple(dict.fromkeys((os.path.join(UNSEEN, *below), UNSEEN)))


def folders_near(owned: _Owned) -> dict[str, tuple[str, ...]]:
    """Protected paths, and folders above them in the host's home, by their last name.

    ``config.yaml``, ``.env``, a profile's name and a model's folder are left out: they
    may stand in any project.
    """
    found: dict[str, dict[str, None]] = {}
    places = (*owned.paths.items(), *owned.links.items())
    # The plugin first: the package has the same name, and the plugin is the one a
    # command is more likely to mean.
    for path, kind in sorted(places, key=lambda place: place[1] == "package"):
        found.setdefault(os.path.basename(path), {})[path] = None
        root = next((root for root in owned.roots if _within(path, (root,))), None)
        while kind != "package" and root is not None and path != root:
            path = os.path.dirname(path)
            found.setdefault(os.path.basename(path), {})[path] = None
    return {
        name: tuple(places)
        for name, places in found.items()
        if name in {"plugins", "profiles"}
        or re.search("hermes|petasos", name, re.IGNORECASE)
        or (
            name not in {"config.yaml", ".env"}
            and any(owned.paths.get(place, "package") != "package" for place in places)
        )
    }


def _from_unseen(written: str, owned: _Owned, *, removed: bool) -> list[str]:
    """Where ``written`` may stand, when it starts from a folder that is not known.

    ``hermes`` alone is the program, unless the command removes or moves it, and
    ``profiles`` alone may be any project's.
    """
    start = os.path.normcase(os.path.join(os.path.abspath(os.sep), "petasos-unseen"))
    parts = _parts(os.path.normpath(written))
    if parts[: len(_parts(start))] != _parts(start):
        return []
    rest = [part for part in parts[len(_parts(start)) :] if part != "-"]
    if not rest or rest == ["profiles"] or (rest == ["hermes"] and not removed):
        return []
    return [os.path.join(place, *rest[1:]) for place in owned.near.get(rest[0], ())]


def normalize_path_text(text: str) -> str:
    """The guard's path comparison: unicode escapes, slashes, then a resolved absolute path.

    A relative path is not resolved. That is the comparison the existing
    self-modification check uses, and this function stays identical to it.
    """
    return _resolved(_clean(text))


def _clean(text: str) -> str:
    """``text`` as the system spells a path, with its links not yet followed."""
    cleaned = re.sub(r"\\u([0-9a-fA-F]{4})", lambda match: chr(int(match.group(1), 16)), text)
    share = cleaned.startswith("\\\\")
    cleaned = cleaned.replace("\\\\", "/").replace("\\", "/")
    if os.name == "nt":
        if share and not cleaned.startswith("//"):
            # The two backslashes before a machine's name are not one that was doubled.
            cleaned = f"/{cleaned}"
        # The long-path and device prefixes name the same file as the plain drive path.
        device = _DEVICE.sub("", cleaned, count=1) if _DEVICE.match(cleaned) else ""
        if device[1:2] == ":":
            cleaned = device
        elif device[:7].casefold() == "volume{":
            # Under this prefix the system answers with the drive's plain path.
            cleaned = f"//./{device}"
        elif device[:4].casefold() == "unc/":
            cleaned = f"//{device[4:]}"
        drive = _ADMIN_SHARE.fullmatch(cleaned)
        if drive is not None:
            cleaned = f"{drive.group(1)}:{drive.group(2) or '/'}"
        cleaned = _native_drive(cleaned)
    return os.path.normcase(cleaned.replace("/", os.sep))


def _resolved(cleaned: str) -> str:
    if disk._elsewhere(cleaned):
        return os.path.normcase(os.path.normpath(cleaned))
    try:
        path = Path(cleaned)
        if path.is_absolute():
            cleaned = os.path.normcase(str(path.resolve(strict=False)))
    except (OSError, ValueError, RuntimeError):
        pass
    return cleaned


def _look(path: str) -> str | None:
    """Where ``path`` leads, or ``None`` when nothing stands there. Its folder is resolved."""
    if disk._elsewhere(path):
        return _resolved(path)
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError):
        pass
    return _resolved(path)


def _leads(written: str, places: dict[str, str | None], work: _Work) -> str:
    """``_resolved``, with every look at the disk kept in ``places``.

    Nothing stands beneath a missing folder, so nothing is looked up there.
    Paths that share folders share those looks, and one path costs at most
    one for each part that exists and one more. When the time is up the rest of
    the path stays as written, and the spent budget is what is reported.
    """
    try:
        path = Path(written)
        if not path.is_absolute():
            return written
        # Windows takes ``..`` and trailing dots out of a path before it follows links.
        path = Path(os.path.abspath(written)) if os.name == "nt" else path
    except (OSError, ValueError):
        return written
    if path.anchor.startswith(("//", "\\\\")):
        if written not in places:
            places[written] = disk.look(work, _resolved, written, written)
        return places[written] or written
    here = path.anchor
    missing = 0
    for part in path.parts[1:]:
        if part == "..":
            here = os.path.dirname(here)
            missing = max(0, missing - 1)
            continue
        here = os.path.join(here, part)
        if missing:
            missing += 1
            continue
        if here not in places:
            places[here] = disk.look(work, _look, here, None)
        found = places[here]
        if found is None:
            missing = 1
        else:
            here = found
    return os.path.normcase(here)


def _link_text(path: str) -> str | None:
    """What the link at ``path`` says, or ``None`` when it is not a link or nothing is there."""
    if disk._elsewhere(path):
        return None
    try:
        return os.readlink(path)
    except (OSError, ValueError):
        return None


def _links_crossed(
    written: str,
    resolved: str,
    places: dict[str, str | None],
    targets: dict[str, str | None],
    work: _Work,
) -> list[tuple[str, tuple[str, ...]]]:
    """Where each link on the way from ``written`` to ``resolved`` stands, and the parts after it.

    The folder a link stands in is resolved; the link itself is not. With no
    parts after it the path ends at the link, so that a command may act on
    the link instead of what it leads to. A path that resolves to itself
    crossed none, which costs no look at the disk. One with a ``..`` can
    cross a link and still come back to its own text, so it is always walked.
    ``places`` and ``targets`` keep what was read, for the next path through the
    same folders.
    """
    found: list[tuple[str, tuple[str, ...]]] = []
    if not os.path.isabs(written):
        return found
    path = Path(written)
    if ".." not in path.parts and os.path.normpath(written) == resolved:
        return found
    while len(found) < _MAX_LINKS:
        here = Path(path.anchor)
        parts = path.parts[1:]
        for index, part in enumerate(parts):
            if part == "..":
                here = here.parent
                continue
            step = str(here / part)
            if step not in targets:
                targets[step] = disk.look(work, _link_text, step, None)
            target = targets[step]
            if target is None:
                here = here / part
                continue
            place = os.path.join(_leads(str(here), places, work), part)
            found.append((place, parts[index + 1 :]))
            if target.startswith("\\\\?\\") and target[5:6] == ":":
                target = target[4:]
            path = Path(here, target, *parts[index + 1 :])
            break
        else:
            break
    return found


def _entered(
    raw: str,
    env: Mapping[str, str],
    cwd: str,
    *,
    native: bool,
    shell: bool = False,
    owned: _Owned,
) -> tuple[str, ...]:
    """The directory a command is in after it enters ``raw``.

    A directory reached through a link keeps the way it was written, so a
    later relative path still shows that it crosses the link. A shell's
    ``cd`` (``shell``) also takes ``..`` back out of the link as written,
    where the system goes above the link's target: both are returned when
    they differ. Raises ``_Unreadable`` as ``_expand_path`` does. What a look
    at the disk found is kept in ``owned``.
    """
    places, targets, work = owned.places, owned.targets, owned.work
    written = _written_paths(raw, env, cwd, hedge=False)[0 if native else -1]
    resolved = _leads(written, places, work)
    plain = os.path.normpath(written)
    if not os.path.isabs(written) or (
        plain == resolved and not _links_crossed(written, resolved, places, targets, work)
    ):
        return (resolved,)
    if not shell:
        return (written,)
    return (plain,) if _leads(plain, places, work) == resolved else (written, plain)


def _note_link(
    owned: _Owned,
    place: str,
    source: str,
    env: Mapping[str, str],
    cwd: str,
    *,
    maker: int,
) -> bool:
    """Remember that ``place`` will lead to ``source`` once this command has run.

    Only a source that is a protected path, or holds one at any depth, is
    kept: a link to anything else leads nowhere the guard looks. A link's text
    is read against the folder the link stands in, and ``ln -r`` reads it
    against the working directory, so both are kept. False when the link
    leads to a protected path from a place a wildcard names, or further than
    a link's text can be long: neither is read.
    """
    for written in _written_paths(place, env, cwd, hedge=False):
        folder, name = os.path.split(written.rstrip(os.sep))
        for base in dict.fromkeys((cwd, folder)):
            for item in _written_paths(source, env, base, hedge=False):
                if not owned.work.spend_path(len(written) + len(item)):
                    return True
                stands = os.path.join(_leads(folder, owned.places, owned.work), name)
                through = _through_made(item, owned, made=stands)
                if any(len(target) > _MAX_LINK_TEXT for target in through):
                    return False
                for target in (_leads(item, owned.places, owned.work), *through):
                    reaching = _reaching(target, owned)
                    # A link that led there already changes no earlier answer.
                    changed = not reaching and owned.others.get(stands) != target
                    if changed and not _GLOB.search(written):
                        owned.others[stands] = target
                        owned.relinked()
                    for reached in reaching:
                        # A link made from a wildcard is named for what it matched.
                        matched = target != reached and _GLOB.search(name) is not None
                        named = os.path.basename(reached) if matched else name
                        spot = os.path.join(_leads(folder, owned.places, owned.work), named)
                        if _GLOB.search(spot):
                            return False
                        if spot != reached and owned.made.get(spot) != reached:
                            owned.made[spot] = reached
                            owned.relinked(maker)
    return True


def _note_gone(owned: _Owned, word: str, env: Mapping[str, str], cwd: str) -> None:
    """Remember that this command takes away what ``word`` names. A wildcard may name anything."""
    for written in _written_paths(word, env, cwd, hedge=False):
        place = _leads(written, owned.places, owned.work)
        owned.gone.add(Path(place).anchor if _GLOB.search(place) else place)


def _note_born(owned: _Owned, word: str, env: Mapping[str, str], cwd: str) -> None:
    """Remember that ``word`` names a folder once this ``mkdir`` has run."""
    for written in _written_paths(word, env, cwd, hedge=False):
        place = _leads(written, owned.places, owned.work)
        owned.born.add(place)
        owned.gone.discard(place)


def _surely_folder(owned: _Owned, raw: str, env: Mapping[str, str], cwd: str) -> bool:
    """Whether ``raw`` is a folder now: on the disk and not taken away, or made by the call.

    A wildcard with a slash after it stands for folders that are there.
    """
    for written in _written_paths(raw, env, cwd, hedge=False):
        if _GLOB.search(written):
            return written.endswith(os.sep)
        place = _leads(written, owned.places, owned.work)
        parts = _parts(place)
        above = (os.path.join(*parts[:index]) for index in range(1, len(parts) + 1))
        if place in owned.born or disk.look(owned.work, disk._is_folder_here, written, False):
            return owned.gone.isdisjoint(above)
    return False


def _note_carried(
    owned: _Owned,
    destination: str,
    source: str,
    env: Mapping[str, str],
    cwd: str,
    *,
    within: bool,
    itself: bool,
    maker: int,
) -> None:
    """Remember that this command puts the folder ``source`` in ``destination``.

    ``within`` puts it there under its own name, ``itself`` makes the
    destination the copy. Both hold when the text and the disk do not say
    which. Nothing is listed: a path is looked up under its old place when a
    later command names it, so a wildcard over many files costs nothing.
    """
    noted = False
    for written in _written_paths(source, env, cwd, hedge=False):
        folder, name = os.path.split(written.rstrip(os.sep))
        wild = _GLOB.search(written) is not None
        named = folder if wild else written
        # A folder this call moved or linked before is read where it was.
        origins = [named, *_origins(named, owned), *_through_made(named, owned)]
        if not wild:
            origins = [
                item
                for item in origins
                if disk.look(owned.work, disk._is_folder_here, item, False)
                or disk.look(owned.work, disk._is_link_here, item, False)
            ]
        # A plain file is one look at the disk. Only a folder or a link is followed.
        if not owned.work.spend_path(len(written) if origins else 8):
            return
        for spot in _written_paths(destination, env, cwd, hedge=False) if origins else ():
            place = _leads(spot, owned.places, owned.work)
            for origin in dict.fromkeys(map(os.path.normpath, origins)):
                noted = True
                if wild or _GLOB.search(place):
                    parent, last = (origin, name) if wild else os.path.split(origin)
                    if within:
                        owned.carried_wild[place, last, parent, maker] = None
                    if itself:
                        owned.carried_wild[place, "", os.path.join(parent, last), maker] = None
                    continue
                spots = [place] if itself else []
                spots += [os.path.join(place, name)] if within else []
                for landed in spots:
                    known = owned.carried.get(landed, ())
                    if (origin, maker) not in known and owned.work.spend_path(
                        len(landed) + len(known)
                    ):
                        owned.carried[landed] = (*known, (origin, maker))
    if noted:
        owned.relinked()


def _origins(written: str, owned: _Owned) -> list[str]:
    """``written`` as the paths it was copied or moved from in this call."""
    return [os.path.join(old, *rest) for _new, old, rest in _moved_from(written, owned)]


def _moved_from(
    written: str, owned: _Owned, reader: int = 0
) -> list[tuple[str, str, tuple[str, ...]]]:
    """Each folder on the way to ``written`` that this call puts there, but not ``reader`` itself.

    Given as its new place, its old place and the parts after it.
    """
    found: list[tuple[str, str, tuple[str, ...]]] = []
    if not (owned.carried or owned.carried_wild):
        return found
    parts = _parts(written)
    for index in range(1, len(parts) + 1) if owned.carried else ():
        new = os.path.join(*parts[:index])
        for old, maker in owned.carried.get(new, ()):
            if maker != reader and owned.work.spend_path(len(old) + len(written)):
                found.append((new, old, parts[index:]))
    for place, name, folder, maker in owned.carried_wild:
        at = _parts(place)
        if not owned.work.spend_path(len(at)):
            break
        if maker == reader or len(parts) < len(at) or not _covers(at, parts, whole=False):
            continue
        rest = parts[len(at) :]
        # The name stays among the parts: what it matched may itself be a link.
        if name and not (rest and (_GLOB.search(rest[0]) or _segment_matches(rest[0], name))):
            continue
        if owned.work.spend_path(len(folder) + len(written)):
            found.append((os.path.join(*parts[: len(parts) - len(rest)]), folder, rest))
    return found


def _from_copies(
    written: str, owned: _Owned, *, unlinks: bool = False, reader: int = 0
) -> list[str]:
    """Where ``written`` leads through a link that a copied or moved folder holds.

    A link with a relative target is read from its new place, and one that
    ``written`` ends at is left out when the command removes it (``unlinks``).
    """
    found: list[str] = []
    for new, old, rest in _moved_from(written, owned, reader):
        whole = os.path.join(old, *rest)
        if not _GLOB.search(whole):
            found += _rebased(new, old, rest, owned, unlinks=unlinks)
            continue
        for item in _wild_links(whole, owned):
            if _GLOB.search(old) or _GLOB.search(new) or ".." in rest:
                found.append(item)
            else:
                # A link it matched is read from its new place too.
                found += _rebased(new, old, _parts(item)[len(_parts(old)) :], owned, unlinks=False)
    return found


def _rebased(
    new: str, old: str, rest: tuple[str, ...], owned: _Owned, *, unlinks: bool
) -> list[str]:
    """Where ``rest`` leads from ``new``, through the first link that ``old`` holds on the way."""
    found: list[str] = []
    whole = os.path.join(old, *rest)
    itself = _link_target(old, owned)
    if itself is not None and (rest or not unlinks):
        found.append(os.path.join(os.path.dirname(new), itself, *rest))
    for index, part in enumerate(rest):
        old, new = os.path.join(old, part), os.path.join(new, part)
        if part == "..":
            break
        target = _link_target(old, owned)
        if target is None:
            continue
        if not (unlinks and index == len(rest) - 1):
            start = os.path.dirname(old if os.path.isabs(target) else new)
            found.append(os.path.join(start, target, *rest[index + 1 :]))
        break
    else:
        # The folder it was in is a link, or is itself reached through one.
        follows = not unlinks or (itself is not None and bool(rest))
        if follows and _leads(whole, owned.places, owned.work) != os.path.normpath(whole):
            found.append(whole)
    return found


def _link_target(place: str, owned: _Owned) -> str | None:
    """The text of the link at ``place``, as a path, or ``None`` when there is none."""
    target = disk.look(owned.work, _link_text, place, None)
    if target is None:
        return None
    if target.startswith("\\\\?\\") and target[5:6] == ":":
        target = target[4:]
    return os.path.normcase(target)


def _names_made_link(word: str, owned: _Owned, env: Mapping[str, str], cwd: str) -> bool:
    """Whether ``word`` is, as written, a link this call makes, and nothing beyond it."""
    if not owned.made or word.endswith(("/", "\\")) or _GLOB.search(word) or "{" in word:
        return False
    places = _written_paths(word, env, cwd, hedge=False)
    return any(
        os.path.join(_leads(folder, owned.places, owned.work), name) in owned.made
        for folder, name in map(os.path.split, places)
    )


def _reaching(target: str, owned: _Owned) -> list[str]:
    """``target``, or what its wildcard covers, when a protected path is there or beneath."""
    if not _GLOB.search(target):
        reaches = _kind_of(target, owned) or any(_within(item, (target,)) for item in owned.paths)
        return [target] if reaches else []
    wanted = Path(target).parts
    covered = (parts for parts in map(_parts, owned.paths) if _covers(wanted, parts, whole=False))
    return list(dict.fromkeys(str(Path(*parts[: len(wanted)])) for parts in covered))


def _parts(path: str) -> tuple[str, ...]:
    return Path(path).parts


def _through_made(
    written: str, owned: _Owned, *, unlinks: bool = False, reader: int = 0, made: str = ""
) -> list[str]:
    """Where ``written`` leads through the links this call makes.

    Each part is read in turn, as the system does, so a ``..`` after a link
    leaves its target. A wildcard is compared with every link made.

    ``written`` can be the text of a link that is being made at ``made``. It
    may start at the link that stood there before, but a way that comes back
    to ``made`` goes round in a circle. It is left out: kept as the link's
    text, it would be followed again at the next reading and only grow.
    """
    known = owned.made or owned.others or owned.carried or owned.carried_wild
    if not known or not os.path.isabs(written):
        return []
    pending = [written, _leads(written, owned.places, owned.work)]
    pending += [
        item
        for spelled in tuple(pending)
        for item in _from_copies(spelled, owned, unlinks=unlinks, reader=reader)
    ]
    starts = frozenset(pending)
    found: dict[str, None] = dict.fromkeys(pending[2:])
    for _ in range(_MAX_LINKS):
        if not pending:
            break
        item = pending.pop()
        path = Path(item)
        here = path.anchor
        onward: list[str] = []
        for index, part in enumerate(path.parts[1:], start=2):
            here = os.path.dirname(here) if part == ".." else os.path.join(here, part)
            if here == made and item not in starts:
                found.pop(item, None)
                break
            wild = _GLOB.search(here) is not None
            # A long path costs what it takes to copy it.
            cost = len(owned.made) * len(here) if wild else 1 + len(here) // 256
            if not owned.work.spend_path(cost):
                return list(found)
            reached = [links[here] for links in (owned.made, owned.others) if here in links]
            if wild:
                wanted = _parts(here)
                reached += [
                    target
                    for place, target in owned.made.items()
                    if len(_parts(place)) == len(wanted)
                    and _covers(wanted, _parts(place), whole=True)
                ]
            onward += [os.path.join(target, *path.parts[index:]) for target in reached]
        else:
            fresh = [spelled for spelled in dict.fromkeys(onward) if spelled not in found]
            found.update(dict.fromkeys(fresh))
            pending += fresh
    return list(found)


def _wild_links(written: str, owned: _Owned) -> list[str]:
    """The paths a wildcard reaches on the disk through a link.

    What it matches without one is compared as text (see ``_glob_kind``).
    Every entry read is charged to the path budget.
    """
    found: list[str] = []
    pending = [(Path(written).anchor, _parts(written)[1:])] if os.path.isabs(written) else []
    while pending:
        folder, rest = pending.pop()
        at = next((index for index, part in enumerate(rest) if _GLOB.search(part)), None)
        if at is None:
            item = os.path.join(folder, *rest)
            if _leads(item, owned.places, owned.work) != os.path.normpath(item):
                found.append(item)
            continue
        folder = os.path.join(folder, *rest[:at])
        try:
            if disk._elsewhere(folder):
                continue
            entries = disk.look(owned.work, os.scandir, folder, None)
            if entries is None:
                return found
            with entries:
                for entry in entries:
                    if not owned.work.spend_path(8):
                        return found
                    name = os.path.normcase(entry.name)
                    if not _segment_matches(name, rest[at]):
                        continue
                    after = rest[at + 1 :]
                    if disk.look(owned.work, _is_link, entry, False):
                        found.append(os.path.join(folder, name, *after))
                    if not after:
                        continue
                    if disk.look(owned.work, os.DirEntry.is_dir, entry, False):
                        if not owned.work.spend_path(100):
                            return found
                        pending.append((os.path.join(folder, name), after))
        except (OSError, ValueError):
            continue
    return found


def _is_link(entry: os.DirEntry[str]) -> bool:
    if entry.is_symlink() or os.name != "nt":
        return entry.is_symlink()
    return getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) == _JUNCTION


def _links_carried(
    source: str, owned: _Owned, env: Mapping[str, str], cwd: str, *, itself: bool
) -> list[tuple[str, str]]:
    """The links a copy or move of ``source`` takes along, and their place beneath it.

    Those this call made there, and with ``itself`` the one ``source`` is.
    """
    found: list[tuple[str, str]] = []
    for written in _written_paths(source, env, cwd, hedge=False):
        plain = os.path.normpath(written)
        leads = _leads(plain, owned.places, owned.work)
        crossed = _links_crossed(plain, leads, owned.places, owned.targets, owned.work)
        if itself and any(not rest for _place, rest in crossed):
            found.append((leads, ""))
        if owned.made and owned.work.spend_path(len(owned.made) * len(plain)):
            for place, target in owned.made.items():
                if _within(place, (plain,)):
                    found.append((target, place[len(plain) :]))
    return found


def _is_folder(owned: _Owned, raw: str, env: Mapping[str, str], cwd: str) -> bool:
    return any(
        disk.look(owned.work, disk._is_folder_here, item, False)
        for item in _written_paths(raw, env, cwd, hedge=False)
    )


def _is_root(owned: _Owned, raw: str, env: Mapping[str, str], cwd: str) -> bool:
    """Whether ``raw`` is a protected root, or a folder above one."""
    places = _expand_path(raw, owned, env, cwd, hedge=False)
    return any(_within(root, places) for root in owned.roots)


def _native_drive(text: str) -> str:
    """``/c/Users/x`` as ``c:/Users/x``. Anything else is returned unchanged.

    Hermes runs its Windows terminal and file tools through Git Bash, where
    drive C is the directory ``/c``. Cygwin and WSL spell it ``/cygdrive/c``
    and ``/mnt/c``. Applied on Windows only.
    """
    match = _BASH_DRIVE.fullmatch(text)
    if match is None:
        return text
    return f"{match.group(1)}:{match.group(2) or '/'}"


def _owned(
    protected: Iterable[str],
    surface: GuardrailSurface,
    package: Iterable[str],
) -> _Owned:
    """Normalised path to its kind. A later label does not hide an earlier one.

    The environment the package is installed in is a root, so removing that
    environment is recognised.
    """
    found: dict[str, str] = {}
    links: dict[str, str] = {}
    spelled: dict[str, str] = {}
    places: dict[str, str | None] = {}
    targets: dict[str, str | None] = {}
    # What is protected is not the call's to choose, so it is worked out whole.
    work = _Work(until=math.inf)

    def own(raw: str, kind: str | None = None) -> str:
        written = _clean(raw)
        key = _resolved(written)
        for place, rest in _links_crossed(written, key, places, targets, work):
            for known, spelling in ((links, place), (spelled, os.path.join(place, *rest))):
                if kind is None:
                    known.setdefault(spelling, path_kind(key))
                else:
                    known[spelling] = kind
        return key

    roots = {normalize_path_text(str(raw)) for raw in surface.roots}
    environment = normalize_path_text(sys.prefix)
    for raw in package:
        key = own(str(raw), "package")
        found.setdefault(key, "package")
        if _within(key, (environment,)):
            roots.add(environment)
    for raw in protected:
        key = own(str(raw))
        found.setdefault(key, path_kind(key))
    for kind, paths in surface.paths.items():
        if kind not in _KINDS:
            continue
        for raw in paths:
            found[own(str(raw), kind)] = kind
    spelled_roots: set[str] = set()
    for raw in surface.roots:
        written = _clean(str(raw))
        key = _resolved(written)
        for place, rest in _links_crossed(written, key, places, targets, work):
            links.setdefault(place, "whole")
            spelled_roots.add(os.path.join(place, *rest))
    linked_roots = {_resolved(place) for place in links if _within(place, roots)}
    return _Owned(
        found,
        tuple(sorted(roots)),
        links,
        tuple(sorted(linked_roots)),
        spelled,
        tuple(sorted(spelled_roots)),
    )


def _within(candidate: str, roots: Iterable[str]) -> bool:
    """True when ``candidate`` is one of ``roots`` or is inside one."""
    for root in roots:
        prefix = root if root.endswith(os.sep) else root + os.sep
        if candidate == root or candidate.startswith(prefix):
            return True
    return False


def _match_path(
    raw: str,
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
    *,
    above: bool = False,
    hedge: bool = True,
    links: _Links = "replaced",
    wild: bool = False,
    made: bool = True,
    tree: bool = False,
    unlinks: bool = False,
    reader: int = 0,
) -> GuardrailHit | None:
    """``raw`` as a protected path, or as something inside one.

    A relative name is tried against the working directory, then against
    ``HERMES_HOME`` and ``HOME``, because the directory the command really
    runs in is not known. ``hedge=False`` keeps only the working directory.
    ``above`` also matches a directory inside a root that holds a protected
    path, and a wildcard there that covers one, against the working
    directory only.

    ``links`` says what the command may do to a link on the way. By default
    it may replace the one the path ends at. ``"entered"`` is for a folder it
    puts something into: the link itself stays, unless it stands inside a
    protected folder. ``"ignored"`` compares only where the path leads, for a
    word that is run or read and never written to. ``"removed"`` is for a
    program that takes away the link a path ends at and leaves its target.

    ``wild`` reads a wildcard as ``above`` does, but only one that reaches a
    protected path itself. ``tree`` is for a command that moves, removes or
    locks everything beneath the path: a directory that holds a protected path
    counts wherever it stands, not only inside a root. ``made=False`` sets
    aside the links this call's commands make (see ``_note_link``).
    ``unlinks`` is for a command that removes the link ``raw`` ends at, when
    this call's commands took that link along (see ``_from_copies``).
    ``reader`` is the copy or move this path is judged for, when an earlier
    reading of it may have put folders there.

    Working out a new answer spends the recognition's path budget. Once it
    is gone the answer is that the command is too long to inspect. After an
    entry too large for the cache, every answer is new.
    """
    # Everything the answer is worked out from, so a changed variable is a new
    # question. The word stays as written: braces and quotes are read before its
    # variables, so two words that expand alike can still name different paths.
    # A brace group can join a name to the text after it, so names are read from
    # each brace reading.
    try:
        variants = _brace_variants(raw)
    except _BraceLimit:
        return GuardrailHit("settings", _TOO_LONG)
    named = {name for variant in variants for name in _VAR_NAME.findall(variant)}
    key: _SeenKey = (
        raw,
        tuple(sorted((name, env.get(name)) for name in named)),
        cwd,
        env.get("HERMES_HOME", ""),
        env.get("HOME", ""),
        above,
        hedge,
        links,
        wild,
        made,
        tree,
        unlinks,
        reader,
    )
    if not owned.work.uncached and key in owned.seen:
        return owned.seen[key]
    # The work grows with the word and the directory it is read against, so
    # a working directory that keeps growing (``cd a; cd a; ...``) runs the
    # budget out instead of costing quadratic time. Each reading of a word's
    # brace groups is a path of its own and is paid for as one.
    if not owned.work.spend_path(len(variants) * (len(raw) + len(cwd) + 16)):
        return GuardrailHit("settings", _TOO_LONG)
    try:
        found: GuardrailHit | None = _find_path(
            variants,
            owned,
            env,
            cwd,
            above=above,
            hedge=hedge,
            links=links,
            wild=wild,
            made=made,
            tree=tree,
            unlinks=unlinks,
            reader=reader,
        )
    except _Unreadable:
        owned.work.unreadable = True
        found = GuardrailHit("settings", _UNREADABLE)
    if owned.work.uncached:
        return found
    # What the key keeps, with a little for the entry itself.
    size = sum(len(part) for part in (raw, cwd, key[3], key[4]))
    size += sum(len(name) + len(value or "") for name, value in key[1]) + 64
    if owned.work.retained + size > _SEEN_LIMIT:
        owned.seen.clear()
        owned.work.retained = 0
    if size > _SEEN_LIMIT:
        # An entry larger than the whole cache is not kept. Caching stops for
        # the rest of the recognition: what the cache held before it is gone,
        # and nothing kept after it may answer a question for free.
        owned.work.uncached = True
        return found
    owned.seen[key] = found
    owned.work.retained += size
    return found


def _find_path(
    variants: list[str],
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
    *,
    above: bool,
    hedge: bool,
    links: _Links,
    wild: bool,
    made: bool,
    tree: bool,
    unlinks: bool,
    reader: int,
) -> GuardrailHit | None:
    for written in variants:
        stripped = written.strip()
        if not stripped:
            continue
        # The shell keeps a space or a control character at either end of a
        # word, so `` /../x`` steps out of a folder named by a space. A host
        # tool may strip a path argument, so the stripped path counts too.
        for variant in dict.fromkeys((written, stripped)):
            found = _find_variant(
                variant,
                owned,
                env,
                cwd,
                above=above,
                hedge=hedge,
                links=links,
                wild=wild,
                made=made,
                tree=tree,
                unlinks=unlinks,
                reader=reader,
            )
            if found is not None:
                return found
    return None


def _find_variant(
    variant: str,
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
    *,
    above: bool,
    hedge: bool,
    links: _Links,
    wild: bool,
    made: bool,
    tree: bool,
    unlinks: bool,
    reader: int,
) -> GuardrailHit | None:
    glob = (above or wild or tree) and _GLOB.search(variant) is not None
    here = _written_paths(variant, env, cwd, hedge=False)
    here += [
        found for item in tuple(here) for found in _from_unseen(item, owned, removed=above or tree)
    ]
    if made:
        here += [
            found
            for item in tuple(here)
            for found in _through_made(item, owned, unlinks=unlinks, reader=reader)
        ]
    if glob:
        here += [found for item in tuple(here) for found in _wild_links(item, owned)]
    elsewhere = _written_paths(variant, env, cwd, hedge=True) if hedge else []
    for written in dict.fromkeys((*here, *elsewhere)):
        candidate = _led_to(written, links, owned)
        located = _kind_of(candidate, owned)
        if located is not None and (hit := owned.new(*located)):
            return hit
        # A link inside a protected folder is part of it, wherever it leads.
        whole = _leads(written, owned.places, owned.work)
        crossed = (
            _links_crossed(written, whole, owned.places, owned.targets, owned.work)
            if links != "ignored"
            else []
        )
        for place, rest in crossed:
            if not owned.work.spend_path(len(place)):
                return GuardrailHit("settings", _TOO_LONG)
            located = _kind_of(place, owned)
            if (
                located is None
                and not rest
                and place in owned.links
                and not (
                    links == "entered"
                    and disk.look(owned.work, disk._is_folder_here, candidate, True)
                )
            ):
                located = owned.links[place], place
            if located is not None and (hit := owned.new(*located)):
                return hit
            if links == "removed" and not rest:
                break
    leads = (_led_to(written, links, owned) for written in here)
    for candidate in leads if above or glob or tree else ():
        kind = _holds(candidate, owned, links) if above else None
        if kind is None and glob:
            kind = _glob_kind(candidate, owned, links, whole=not above)
        if kind is None and tree:
            kind = _holds_anywhere(candidate, owned, glob=glob)
        if kind is not None and (hit := owned.new(kind, candidate)):
            return hit
    return None


def _led_to(written: str, links: _Links, owned: _Owned) -> str:
    """``written`` resolved, except that a link to be removed is its own place."""
    folder, name = os.path.split(written)
    if links == "removed" and name and disk.look(owned.work, disk._is_link_here, written, False):
        return os.path.join(_leads(folder, owned.places, owned.work), name)
    return _leads(written, owned.places, owned.work)


class _BraceLimit(ValueError):
    """A word's complete brace expansion exceeds the inspection limit."""


def _brace_variants(word: str) -> list[str]:
    """Expand at most 64 complete readings, checking fan-out before copying.

    The pattern has one non-overlapping character class, so an unterminated
    group costs one scan. At most 64 bounded expansion steps can copy a word.
    """
    pending = [word]
    done: list[str] = []
    while pending:
        item = pending.pop()
        match = next((m for m in _BRACES.finditer(item) if "," in m.group(1)), None)
        if match is None:
            done.append(item)
            continue
        group = match.group(1)
        count = group.count(",") + 1
        if len(done) + len(pending) + count > _MAX_BRACES:
            raise _BraceLimit
        prefix, suffix = item[: match.start()], item[match.end() :]
        for option in group.split(","):
            pending.append(prefix + option + suffix)
    return done


def _joint_kind(kinds: Iterable[str]) -> str | None:
    """The kind of one change that reaches all of ``kinds``, or ``None`` for none."""
    found = set(kinds)
    return found.pop() if len(found) == 1 else "whole" if found else None


def _holds(candidate: str, owned: _Owned, links: _Links) -> str | None:
    """The kind of what is protected beneath ``candidate``, a directory inside a root."""
    roots, entries = [*owned.roots], [*owned.paths.items()]
    if links != "ignored":
        roots += owned.linked_roots
        entries += owned.links.items()
    if not _within(candidate, roots):
        return None
    prefix = candidate if candidate.endswith(os.sep) else candidate + os.sep
    return _joint_kind(kind for entry, kind in entries if entry.startswith(prefix))


def _holds_anywhere(candidate: str, owned: _Owned, *, glob: bool) -> str | None:
    """The kind of what is protected beneath ``candidate``, or beneath what its wildcard covers."""
    wanted = _parts(candidate)
    return _joint_kind(
        kind
        for entry, kind in (*owned.paths.items(), *owned.links.items(), *owned.spelled.items())
        if _within(entry, (candidate,)) or (glob and _covers(wanted, _parts(entry), whole=False))
    )


def _holds_home(raw: str, owned: _Owned, env: Mapping[str, str], cwd: str) -> bool:
    """Whether ``raw`` names the account's home or a directory above it."""
    account = _clean(env.get("HOME") or os.path.expanduser("~"))
    home = _parts(_leads(account, owned.places, owned.work))
    return any(
        _covers(_parts(_leads(item, owned.places, owned.work)), home, whole=False)
        and len(_parts(item)) <= len(home)
        for variant in _brace_variants(raw)
        for item in _written_paths(variant, env, cwd, hedge=False)
    )


def _glob_kind(pattern: str, owned: _Owned, links: _Links, *, whole: bool = False) -> str | None:
    """The kind of what is protected and the wildcard covers, holds, or reaches into.

    Compared one path segment at a time. As in a shell, a wildcard does not
    match a name that starts with a dot unless the pattern writes the dot.
    The pattern has to reach a root: ``/home/*`` is not read as the home
    beneath it. ``whole`` leaves out one that only holds a protected path.
    """
    wanted = Path(pattern).parts
    roots, entries = [*owned.roots], [*owned.paths.items()]
    if links != "ignored":
        roots += owned.linked_roots + owned.spelled_roots
        entries += owned.spelled.items()
    if not any(_covers(wanted, Path(root).parts, whole=True) for root in roots):
        return None
    kinds = {kind for entry, kind in entries if _covers(wanted, _parts(entry), whole=whole)}
    for place, kind in owned.links.items() if links != "ignored" else ():
        have = _parts(place)
        if len(wanted) <= len(have) and _covers(wanted, have, whole=whole):
            kinds.add(kind)
    return _joint_kind(kinds)


def _covers(wanted: tuple[str, ...], have: tuple[str, ...], *, whole: bool) -> bool:
    """True when the pattern's segments match the path's, as far as both go.

    ``whole`` also needs the pattern to be at least as long as the path.
    """
    if whole and len(wanted) < len(have):
        return False
    return all(_segment_matches(part, glob) for part, glob in zip(have, wanted, strict=False))


def _segment_matches(part: str, glob: str) -> bool:
    if part.startswith(".") and not glob.startswith("."):
        return False
    return fnmatch.fnmatchcase(part, glob)


def _kind_of(candidate: str, owned: _Owned) -> tuple[str, str] | None:
    direct = owned.paths.get(candidate)
    if direct is not None:
        return direct, candidate
    for entry, kind in owned.paths.items():
        prefix = entry if entry.endswith(os.sep) else entry + os.sep
        if candidate.startswith(prefix):
            return kind, candidate
    return None


def _expand_path(
    raw: str, owned: _Owned, env: Mapping[str, str], cwd: str, *, hedge: bool = True
) -> list[str]:
    """Every path ``raw`` may name.

    A relative name is read against the working directory, and with ``hedge``
    against ``HERMES_HOME`` and ``HOME`` as well. On Windows each of those has
    two readings, the native one and Git Bash's, so the working directory
    alone can give two paths. The last of them is the shell's own reading.
    Raises ``_Unreadable`` when the system cannot look up a ``~name`` account,
    and for a device path that does not show where it leads.
    """
    return [
        _leads(item, owned.places, owned.work)
        for item in _written_paths(raw, env, cwd, hedge=hedge)
    ]


def _written_paths(raw: str, env: Mapping[str, str], cwd: str, *, hedge: bool) -> list[str]:
    """The paths of ``_expand_path`` before any link is followed."""
    text = raw
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        text = text[1:-1]
    text = _expand_vars(text, env)
    if text == "~" or text.startswith("~/"):
        home = env.get("HOME", "")
        if home:
            text = str(Path(home) / text[2:]) if text.startswith("~/") else home
        else:
            text = os.path.expanduser(text)
    elif text.startswith("~"):
        text = _expand_account(text)
    if os.name == "nt":
        # Before the absolute test: Windows reads "/c/x" as a path on the current drive.
        text = text.replace("\\", "/")
        if text.startswith("/") and not text.startswith("//"):
            text = posixpath.normpath(text)
        text = _native_drive(text)
        if disk._unplaced(text):
            raise _Unreadable(text)
    bases = [text]
    if not os.path.isabs(text):
        roots = [cwd]
        if hedge:
            roots.extend(
                root for root in (env.get(key, "") for key in ("HERMES_HOME", "HOME")) if root
            )
        # A ``..`` can climb out of a device folder it is joined to.
        devices = (_clean(root) for root in roots if root[:2] in {"\\\\", "//"})
        if any(disk._unplaced(f"{device}/{text}") for device in devices):
            raise _Unreadable(text)
        bases = [os.path.join(root, text) for root in roots]
        if os.name == "nt" and not _DRIVE_PREFIX.match(text):
            # A native program and the shell read ``..`` differently, so both
            # readings are candidates.
            bases.extend(_bash_join(root, text) for root in roots)
    return [_clean(item) for item in bases]


class _Unreadable(Exception):
    """The system refused to work out the path a word names."""


def _expand_account(text: str) -> str:
    """``~name/x`` under that account's home; an unknown account leaves it as written.

    The account lookup itself fails on a name with a NUL or a character the
    file system encoding cannot hold. That raises ``_Unreadable``, so the
    caller reports the word rather than reading it as some other path.
    """
    try:
        return os.path.expanduser(text)
    except (ValueError, OSError) as error:  # UnicodeEncodeError is a ValueError.
        raise _Unreadable(text) from error


def _bash_join(root: str, text: str) -> str:
    """The relative ``text`` under ``root`` as Git Bash joins it.

    There ``..`` climbs out of a drive's directory: from ``/c/work``,
    ``../../c/x`` is ``/c/x``. Windows itself stops at the drive.
    """
    base = root.replace("\\", "/")
    drive = _DRIVE_PREFIX.match(base)
    if drive is not None:
        base = "/" + base[0] + base[2:]
    return _native_drive(posixpath.normpath(posixpath.join(base, text)))


def _expand_vars(text: str, env: Mapping[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(2)
        return env.get(name, match.group(0))

    return _VAR_REFERENCE.sub(replace, text)
