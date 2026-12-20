"""
Audio album builder as a library. See description.
"""

import copy
import fnmatch
import functools
import inspect
import os
import re
import shutil
import sys
import threading
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import mkstemp
from time import perf_counter
from typing import Literal

import mutagen
from yaspin import yaspin

PY_VERSION = (3, 10, 0)

assert sys.version_info >= PY_VERSION, (
    f"Python {PY_VERSION[0]}.{PY_VERSION[1]}.{PY_VERSION[2]} or later required."
)


RE_INT = re.compile(r"\d+")


def str_strip_numbers(str_alphanum: str) -> list[int]:
    """
    Returns a vector of integer numbers
    embedded in a string argument.

    >>> str_strip_numbers("ab11cdd02.144")
    [11, 2, 144]
    >>> str_strip_numbers("foxtrot")
    []
    """
    return [int(x) for x in RE_INT.findall(str_alphanum)]


def str_key(str: str) -> tuple[int, list[int] | str]:
    """
    Key function for strings; strings with embedded numbers
    to be sorted naturally.

    Returns a tuple whose first element is a discriminator and
    whose second element is the value to compare. Strings with
    embedded numbers are compared numerically, strings without
    them are compared lexicographically, and a string with
    a lesser discriminator sorts first.

    >>> str_key("7a3b")
    (1, [7, 3])
    >>> str_key("10a2t")
    (1, [10, 2])
    >>> str_key("bravo")
    (0, 'bravo')
    >>> str_key("7a3b") < str_key("10a2t")
    True
    """
    nums = str_strip_numbers(str)
    if nums:
        return (1, nums)
    return (0, str)


def _dir_groom(src: Path) -> tuple[list[Path], list[Path]]:
    """
    Returns (
        a sorted list of directories in src directory,
        a sorted list of audiofiles in src directory
    )
    """
    if _is_audiofile(src):
        dirs: list[Path] = []
        files: list[Path] = [Path(src.name)]
    else:
        lex = _ARGS.sort_lex
        lst = os.listdir(src)
        dirs = sorted(
            [Path(x) for x in lst if (src / x).is_dir()],
            key=(lambda p: (0, str(p))) if lex else lambda p: str_key(str(p)),
            reverse=_ARGS.reverse,
        )
        files = sorted(
            [Path(x) for x in lst if _is_audiofile(src / x)],
            key=(lambda p: (0, p.stem)) if lex else lambda p: str_key(p.stem),
            reverse=_ARGS.reverse,
        )
    return dirs, files


type _DirWalkEntry = tuple[int, Path, Path]
"""🔸| index,  staircase down the tree from source root to  🎧 ⮞⮞,  audiofile  🎧 |🔸"""
type _DirWalkIterator = Iterator[_DirWalkEntry]
"""Iterator over source audiofiles"""


def _dir_walk(src: Path, step_down: Path, fcount: list[int]) -> _DirWalkIterator:
    """
    Walks down the src tree, accumulating step_down on each recursion level.
    Yields source audiofiles, one at a time.
    """
    dirs, files = _dir_groom(src)

    def walk_into(dirs: list[Path]) -> _DirWalkIterator:
        for directory in dirs:
            yield from _dir_walk(src / directory, step_down / directory, fcount)

    def walk_along(files: list[Path]) -> _DirWalkIterator:
        for file in files:
            entry: _DirWalkEntry = fcount[0], step_down, file
            yield entry
            fcount[0] += fcount[1]  # [counter, const increment_by]

    if _ARGS.reverse:
        yield from walk_along(files)
        yield from walk_into(dirs)
    else:
        yield from walk_into(dirs)
        yield from walk_along(files)


# ⮟ ⮟ ⮟ Legacy three-way sorting ⮟ ⮟ ⮟


type Ordering = Literal[-1, 0, 1]
"""
LT (negative), EQ (zero), GT (positive)
"""


def strcmp_c(str_x, str_y) -> Ordering:
    """
    Compares strings; also lists of integers using 'string semantics'.

    >>> strcmp_c("aardvark", "bobo")
    -1
    >>> strcmp_c([1, 4], [1, 4, 16])
    -1
    >>> strcmp_c([2, 8], [2, 2, 3])
    1
    >>> strcmp_c([11, 2], [0xb, 2])
    0
    """
    return 0 if str_x == str_y else -1 if str_x < str_y else 1


def strcmp_naturally(str_x: str, str_y: str) -> Ordering:
    """
    If both strings contain digits, returns numerical comparison based on the numeric
    values embedded in the strings, otherwise returns the standard string comparison.
    The idea of the natural sort as opposed to the standard lexicographic sort is one of coping
    with the possible absence of the leading zeros in 'numbers' of files or directories.
    Unnumbered strings sort before numbered ones.

    >>> strcmp_naturally("2charlie", "10alfa")
    -1
    >>> strcmp_naturally("charlie", "zulu")
    -1
    >>> strcmp_naturally("charlie", "2alfa")
    -1
    >>> strcmp_naturally("2charlie", "charlie")
    1
    """
    num_x = str_strip_numbers(str_x)
    num_y = str_strip_numbers(str_y)
    match (bool(num_x), bool(num_y)):
        case (True, True):
            return strcmp_c(num_x, num_y)
        case (False, False):
            return strcmp_c(str_x, str_y)
        case (False, True):
            return -1
        case _:
            return 1


def _path_compare(path_x: Path, path_y: Path) -> Ordering:
    """
    Compares two paths (directories).
    """
    return (
        strcmp_c(str(path_x), str(path_y))
        if _ARGS.sort_lex
        else strcmp_naturally(str(path_x), str(path_y))
    )


def _file_compare(path_x: Path, path_y: Path) -> Ordering:
    """
    Compares two paths, filenames only, ignoring extensions.
    """
    return (
        strcmp_c(path_x.stem, path_y.stem)
        if _ARGS.sort_lex
        else strcmp_naturally(path_x.stem, path_y.stem)
    )


def _dir_groom_cmp(src: Path) -> tuple[list[Path], list[Path]]:
    """
    Returns (
        a sorted list of directories in src directory,
        a sorted list of audiofiles in src directory
    )
    """
    if _is_audiofile(src):
        dirs: list[Path] = []
        files: list[Path] = [Path(src.name)]
    else:
        lst = os.listdir(src)
        dirs = sorted(
            [Path(x) for x in lst if (src / x).is_dir()],
            key=functools.cmp_to_key(_path_compare),
            reverse=_ARGS.reverse,
        )
        files = sorted(
            [Path(x) for x in lst if _is_audiofile(src / x)],
            key=functools.cmp_to_key(_file_compare),
            reverse=_ARGS.reverse,
        )
    return dirs, files


# ⮝ ⮝ ⮝ Legacy three-way sorting ⮝ ⮝ ⮝


def _audiofiles_count(directory: Path, spinner=None) -> tuple[int, int]:
    """
    Returns full recursive count of audiofiles in directory.
    """
    if _is_audiofile(directory, spinner):
        return 1, directory.stat().st_size

    if directory.is_file():
        return 0, 0

    cnt, size = 0, 0

    for root, _dirs, files in os.walk(directory):
        for name in files:
            abs_path = Path(root) / name
            if _is_audiofile(abs_path, spinner):
                if spinner and cnt % 10 == 0:
                    spinner.text = name
                cnt += 1
                size += abs_path.stat().st_size
    return cnt, size


def _dst_calculate() -> str:
    """
    Calculates destination directory, if any, to be appended to
    the destination path collected from the command line.
    """
    return (
        ""
        if _ARGS.drop_dst
        else (
            ((str(_ARGS.album_num).zfill(2) + "-") if _ARGS.album_num else "")
            + (
                _artist_part(suffix=" - ") + _ARGS.unified_name
                if _ARGS.unified_name
                else _ARGS.src.stem
                if _ARGS.src.is_file()
                else _ARGS.src.name
            )
        )
    )


def _album() -> _DirWalkIterator:
    """
    Sets up boilerplate required by the options and returns the ammo belt generator of
    (index, list of subdirectories to be joined
    at destination if necessary, source audiofile name) tuples.
    """
    if _FILES_TOTAL < 1:
        _show(f' {WARNING_ICON} No supported audio files here: "{_ARGS.src}".')
        sys.exit(1)

    if not _ARGS.drop_dst and not _ARGS.dry_run:
        if _ARGS.dst_dir.exists():
            if _ARGS.overwrite:
                try:
                    shutil.rmtree(_ARGS.dst_dir)
                except FileNotFoundError:
                    _show(f' {WARNING_ICON} Failed to remove "{_ARGS.dst_dir}".')
                    sys.exit(1)
            else:
                _show(
                    f' {WARNING_ICON} Target directory "{_ARGS.dst_dir}" already exists.'
                )
                sys.exit(1)
        _ARGS.dst_dir.mkdir()

    src = _ARGS.src
    # A very special case of a single file as the source.
    if src.is_file():
        if _is_audiofile(src):
            _ARGS.src = src.parent
        else:
            _show(f' {WARNING_ICON} Not an audio file: "{src}".')
            sys.exit(1)

    return _dir_walk(src, Path(""), [_FILES_TOTAL, -1] if _ARGS.reverse else [1, 1])


def human_rough(
    bytes: int, units: tuple[str, ...] = ("", "kB", "MB", "GB", "TB", "PB", "EB")
) -> str:
    """
    Returns a human readable string representation of bytes, roughly rounded.

    >>> human_rough(42)
    '42'
    >>> human_rough(1800)
    '1kB'
    >>> human_rough(123456789)
    '117MB'
    >>> human_rough(1024 ** 4)
    '1TB'
    """
    return (
        str(bytes) + units[0] if bytes < 1024 else human_rough(bytes >> 10, units[1:])
    )


@dataclass(frozen=True)
class Unit:
    suffix: str
    decimals: int
    expression: str
    name: str


UNIT_LIST: list[Unit] = [
    Unit("", 0, "1024^0", "Byte"),
    Unit("kB", 0, "1024^1", "Kilobyte"),
    Unit("MB", 1, "1024^2", "Megabyte"),
    Unit("GB", 2, "1024^3", "Gigabyte"),
    Unit("TB", 2, "1024^4", "Terabyte"),
    Unit("PB", 2, "1024^5", "Petabyte"),
    Unit("EB", 2, "1024^6", "Exabyte"),
    Unit("ZB", 2, "1024^7", "Zettabyte"),
    Unit("YB", 2, "1024^8", "Yottabyte"),
]


def integer_log_base(b: int, n: int) -> int:
    if n < b:
        return 0
    return 1 + integer_log_base(b, n // b)


def human_fine(n: int) -> str:
    """
    Returns a human readable string representation of bytes, nicely rounded.

    >>> human_fine(42)
    '42'
    >>> human_fine(1800)
    '2kB'
    >>> human_fine(123456789)
    '117.7MB'
    """
    if n > 1:
        true_exp = integer_log_base(1024, n)
        unit_idx = min(true_exp, len(UNIT_LIST) - 1)
        quotient = n / (1024**unit_idx)
        unit = UNIT_LIST[unit_idx]
        return f"{quotient:.{unit.decimals}f}{unit.suffix}"
    if n == 0:
        return "0"
    if n == 1:
        return "1"
    return f"human_fine() error; bytes: {n}"


def _artist_part(*, prefix="", suffix="") -> str:
    """
    Returns Artist, nicely shaped to be a part of a directory/file name.
    """
    if _ARGS.artist:
        return prefix + _ARGS.artist + suffix
    return ""


def _file_decorate(i: int, step_down: Path, file: Path) -> str:
    """
    Prepends zero padded decimal i to path name.
    """
    if _ARGS.strip_decorations and _ARGS.tree_dst:
        return file.name
    if _ARGS.strip_decorations and _FILES_TOTAL == 1:
        prefix = ""
    else:
        prefix = str(i).zfill(len(str(_FILES_TOTAL))) + (
            "-[" + str(step_down).replace(os.sep, "][") + "]-"
            if _ARGS.prepend_subdir_name and not _ARGS.tree_dst and step_down.parts
            else "-"
        )
    return prefix + (
        _ARGS.unified_name + _artist_part(prefix=" - ") + file.suffix
        if _ARGS.unified_name
        else file.name
    )


def _mutagen_file(name: Path, spinner=None):
    """
    Returns Mutagen thing, if name looks like an audio file path, else returns None.
    """
    global _INVALID_TOTAL, _SUSPICIOUS_TOTAL
    ext = name.suffix.lstrip(".").upper()
    atp = _ARGS.file_type

    if atp:
        if "*" in atp or "?" in atp or "[" in atp:
            if not fnmatch.fnmatch(name.name, atp):
                return None
        else:
            if ext != atp.lstrip(".").upper():
                return None

    name_to_print: str = str(name) if _ARGS.verbose else name.name

    try:
        file = mutagen.File(name, easy=True)
    except mutagen.MutagenError as mt_error:
        if spinner:
            spinner.write(f" {INVALID_ICON} >>{mt_error}>> {name_to_print}")
        _INVALID_TOTAL += 1
        return None

    if file is None and ext in KNOWN_EXTENSIONS:
        if spinner:
            spinner.write(f" {SUSPICIOUS_ICON} {name_to_print}")
        _SUSPICIOUS_TOTAL += 1
    return file


def _is_audiofile(name: Path, spinner=None) -> bool:
    """
    Returns True, if name is an audio file, else returns False.
    """
    if name.is_file():
        file = _mutagen_file(name, spinner)
        if file is not None:
            return True
    return False


def _album_copy() -> None:
    """
    Runs through the ammo belt and does copying, in the reverse order if necessary.
    """

    artist_initials: str = initials(_ARGS.artist) if _ARGS.artist else ""

    def set_tags(i: int, source: Path, path: Path) -> None:
        def make_title(tagging: str) -> str:
            if _ARGS.file_title_num:
                return str(i) + ">" + source.stem
            if _ARGS.file_title:
                return source.stem
            return str(i) + " " + tagging

        audio = _mutagen_file(path)
        if audio is None:
            return

        if not _ARGS.drop_tracknumber:
            audio["tracknumber"] = str(i) + "/" + str(_FILES_TOTAL)
        if _ARGS.artist and _ARGS.album:
            audio["title"] = make_title(artist_initials + " - " + _ARGS.album)
            audio["artist"] = _ARGS.artist
            audio["album"] = _ARGS.album
        elif _ARGS.artist:
            audio["title"] = make_title(_ARGS.artist)
            audio["artist"] = _ARGS.artist
        elif _ARGS.album:
            audio["title"] = make_title(_ARGS.album)
            audio["album"] = _ARGS.album
        audio.save()

    wait_warn = (
        (lambda: _show("Wait...", flush=True, end="\r"))
        if _ARGS.verbose > 0
        else lambda: _show("⏳", flush=True, end="")
    )

    def file_copy(src_file: Path, dst_file: Path, delay: float = 5.0) -> None:
        t = threading.Timer(delay, wait_warn)
        t.start()
        try:
            shutil.copy(src_file, dst_file)
        finally:
            t.cancel()
            t.join()
        if src_file.stat().st_size != dst_file.stat().st_size:
            raise OSError(f'file_copy: corrupt dst 🔸"{dst_file}"🔸')

    def copy_and_set_via_tmp(index: int, src: Path, dst: Path) -> None:
        fd, path = mkstemp(suffix=src.suffix)
        tmp = Path(path)
        os.close(fd)
        shutil.copy(src, tmp)
        set_tags(index, src, tmp)
        file_copy(tmp, dst)
        os.remove(tmp)

    def track_copy(entry: _DirWalkEntry) -> tuple[int, int]:
        i, src_step_down, src_file = entry
        dst_step_down = src_step_down if _ARGS.tree_dst else Path("")

        src = _ARGS.src / src_step_down / src_file
        dst_file = _file_decorate(i, src_step_down, src_file)
        dst_path = _ARGS.dst_dir / dst_step_down
        dst = dst_path / dst_file

        src_bytes, dst_bytes = src.stat().st_size, 0

        if not _ARGS.dry_run:
            dst_path.mkdir(parents=True, exist_ok=True)
            if dst.is_file():
                _SHORT_LOG.append(
                    f'File "{dst.name}" already copied. Review your options.'
                )
            else:
                copy_and_set_via_tmp(i, src, dst)
                dst_bytes = dst.stat().st_size

        if _ARGS.verbose:
            _show(
                f"{i:>4}/{_FILES_TOTAL}  {dst_step_down / dst_file}",
                end="",
            )
            if dst_bytes != src_bytes:
                if dst_bytes == 0:
                    _show(f"  {COLUMN_ICON} {human_fine(src_bytes)}", end="")
                else:
                    _show(f"  {COLUMN_ICON} {(dst_bytes - src_bytes):+d}", end="")
            _show("")
        else:
            _show(".", end="", flush=True)

        return src_bytes, dst_bytes

    _show(f" {_ARGS.dst_dir}{os.sep} >>>")

    if not _ARGS.verbose:
        _show("Starting ", end="", flush=True)

    src_total, dst_total, files_total = 0, 0, 0

    # The machine gun
    for track in _album():
        entry: _DirWalkEntry = track
        src_bytes, dst_bytes = track_copy(entry)
        src_total += src_bytes
        dst_total += dst_bytes
        files_total += 1

    if _ARGS.verbose:
        _show(f" >>> {_ARGS.dst_dir}{os.sep}")

    _show(f" {DONE_ICON} Done ({files_total}, {human_fine(dst_total)}", end="")
    if _ARGS.dry_run:
        _show(f"; Volume: {human_fine(src_total)}", end="")
    _show(f"; {format_duration(perf_counter() - _START_TIME)}).")
    if files_total != _FILES_TOTAL:
        _show(f"Fatal error. files_total: {files_total}, _FILES_TOTAL: {_FILES_TOTAL}")


def format_duration(seconds: float) -> str:
    """
    Format a duration for human display:
    seconds with one decimal below a minute, minutes with integer
    seconds at or above a minute.

    >>> format_duration(0.0)
    '0.0s'
    >>> format_duration(12.34)
    '12.3s'
    >>> format_duration(59.4)
    '59.4s'
    >>> format_duration(59.6)
    '1m 0s'
    >>> format_duration(60.0)
    '1m 0s'
    >>> format_duration(65.4)
    '1m 5s'
    >>> format_duration(185.9)
    '3m 6s'
    """
    rounded = round(seconds)
    if rounded < 60:
        return f"{seconds:.1f}s"
    m, s = divmod(rounded, 60)
    return f"{m}m {s}s"


def _show(string: str, *, end="\n", file=sys.stdout, flush=False) -> None:
    if not _ARGS.no_console:
        return print(string, end=end, file=file, flush=flush)


def safe_imports(*, unsafe: tuple[str, ...] = ("run",)) -> list[str]:
    """
    Returns a list of general purpose functions without side effects,
    presumably safe to import and run anywhere. The presence of a
    doctest is usually a good sign of safety :)

    >>> 'safe_imports' in safe_imports()
    True
    """
    return [
        m[0]
        for m in inspect.getmembers(sys.modules[__name__], inspect.isfunction)
        if __name__ == m[1].__module__ and m[0] not in unsafe and m[0][0] != "_"
    ]


def initials(authors: str) -> str:
    """
    Reduces authors to initials.

    >>> initials('Ignacio "Castigador" Vazquez-Abrams, Estefania Cassingena Navone')
    'I.V-A.,E.C.N.'
    >>> initials("Rory O'Connor, Seumas MacManus, Christine McConnell")
    "R.O'C.,S.MacM.,C.McC."
    >>> initials("Jason dinAlt, Charles d'Artagnan, D'Arcy McNickle, Ross Macdonald")
    "J.dinA.,C.d'A.,D'A.McN.,R.M."
    """

    def form_initial(name: str) -> str:
        if len(cut := name.split("'")) > 1 and cut[1]:  # Deal with '.
            if cut[1][0].islower() and cut[0]:
                return cut[0][0].upper()
            return cut[0] + "'" + cut[1][0]

        if len(name) > 1:  # Deal with prefixes.
            match name:
                case "Старший":
                    return "Ст"
                case "Младший":
                    return "Мл"
                case "Ст" | "ст" | "Sr" | "Мл" | "мл" | "Jr":
                    return name

            prefix = name[0]
            for ch in name[1:]:
                prefix += ch
                if ch.isupper():
                    return prefix

        if name in [
            "von",
            "фон",
            "van",
            "ван",
            "der",
            "дер",
            "til",
            "тиль",
            "zu",
            "цу",
            "zum",
            "цум",
            "zur",
            "цур",
            "af",
            "аф",
            "of",
            "из",
            "da",
            "да",
            "de",
            "де",
            "des",
            "дез",
            "del",
            "дель",
            "den",
            "ден",
            "di",
            "ди",
            "dos",
            "душ",
            "дос",
            "du",
            "дю",
            "la",
            "ла",
            "ля",
            "le",
            "ле",
            "las",
            "лас",
            "los",
            "лос",
            "haut",
            "от",
            "the",
        ]:
            return name[0]
        return name[0].upper()

    return COMMA.join(
        HYPH.join(
            SEP.join(form_initial(name) for name in RE_BY_SEP.split(barrel) if name)
            for barrel in author.split(HYPH)
            if barrel.replace(SEP, "").strip()
        )
        + SEP
        for author in RE_QUOTED_SUBSTRING.sub(" ", authors)
        .replace('"', " ")
        .split(COMMA)
        if author.replace(SEP, "").replace(HYPH, "").strip()
    )


SEP = "."
HYPH = "-"
COMMA = ","
RE_BY_SEP = re.compile(rf"[\s{SEP}]+")
RE_BY_HYPH = re.compile(rf"\s*(?:{HYPH}\s*)+")
RE_QUOTED_SUBSTRING = re.compile(r"\"(?:\\.|[^\"\\])*\"")

NBSP = "\U000000a0"
NNBSP = "\U0000202f"
WARNING_ICON = "\U0001f4a7"
INVALID_ICON = "\U0000274c"
SUSPICIOUS_ICON = "\U00002754"
DONE_ICON = "\U0001f7e2"
COLUMN_ICON = "\U00002b52"
USE_ICON = "\U00002728"
KNOWN_EXTENSIONS = ["MP3", "OGG", "M4A", "M4B", "OPUS", "WMA", "FLAC", "APE"]
CLEAN_CONTEXT_PARAMS = {
    "context": False,
    "verbose": 0,
    "src": None,
    "dst_dir": None,
    "drop_tracknumber": False,
    "strip_decorations": False,
    "file_title": False,
    "file_title_num": False,
    "sort_lex": False,
    "tree_dst": False,
    "drop_dst": False,
    "reverse": False,
    "overwrite": False,
    "dry_run": False,
    "count": False,
    "prepend_subdir_name": False,
    "file_type": None,
    "unified_name": None,
    "artist": None,
    "album": None,
    "album_num": None,
    "no_console": False,
}  # 22 of them.


def _ensure_clean_context_params() -> dict:
    if not CLEAN_CONTEXT_PARAMS:
        from .main import _collect_clean_context_params

        CLEAN_CONTEXT_PARAMS.update(_collect_clean_context_params())
    return CLEAN_CONTEXT_PARAMS


class RestrictedDotDict(dict):
    """
    Enables access to dictionary entries via dot notation.
    An attempt at adding a new key raises an exception.
    """

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError as k:
            raise AttributeError(k)

    def __setattr__(self, key, value):
        try:
            self[key]
        except KeyError as k:
            raise AttributeError(k)
        self[key] = value

    def __repr__(self):
        return "<RestrictedDotDict " + dict.__repr__(self) + ">"


_ARGS = RestrictedDotDict()

_FILES_TOTAL = -1
_INVALID_TOTAL = 0
_SUSPICIOUS_TOTAL = 0
_START_TIME = 0.0
_SHORT_LOG: list[str] = []


def _run() -> int:
    """
    Runs the whole Procrustes business according to
    preset context.

    To be called once either from main() or from run(),
    after setting the context.
    """
    global _FILES_TOTAL
    global _INVALID_TOTAL
    global _SUSPICIOUS_TOTAL
    global _START_TIME
    global _SHORT_LOG

    _FILES_TOTAL = -1
    _INVALID_TOTAL = 0
    _SUSPICIOUS_TOTAL = 0
    _START_TIME = perf_counter()
    _SHORT_LOG = []

    # Tweak context presumably set by main() or run().
    _ARGS.src = Path(_ARGS.src).absolute()  # Takes care of the trailing slash, too.
    _ARGS.dst_dir = Path(_ARGS.dst_dir).absolute()

    if not _ARGS.src.is_dir() and not _ARGS.src.is_file():
        _show(f' {WARNING_ICON} Source directory "{_ARGS.src}" is not there.')
        sys.exit(1)
    if not _ARGS.dst_dir.is_dir():
        _show(f' {WARNING_ICON} Target directory "{_ARGS.dst_dir}" is not there.')
        sys.exit(1)
    _ARGS.dst_dir = _ARGS.dst_dir / _dst_calculate()

    if (
        not _ARGS.count
        and not _ARGS.src.is_file()
        and _ARGS.dst_dir.is_relative_to(_ARGS.src)
    ):
        dst_msg = f'Target directory "{_ARGS.dst_dir}"'
        src_msg = f'is inside source "{_ARGS.src}"'
        if _ARGS.dry_run:
            _SHORT_LOG.append(dst_msg)
            _SHORT_LOG.append(src_msg)
            _SHORT_LOG.append("It won't run.")
        else:
            _show(f" {WARNING_ICON} {dst_msg}")
            _show(f" {WARNING_ICON} {src_msg}")
            _show(f" {WARNING_ICON} No go.")
            sys.exit(1)

    if _ARGS.unified_name and _ARGS.album is None:
        _ARGS.album = _ARGS.unified_name

    try:
        warnings.resetwarnings()
        warnings.simplefilter("ignore")

        if _ARGS.no_console:
            _FILES_TOTAL, bytes_total = _audiofiles_count(_ARGS.src)
        else:
            with yaspin() as sp:
                _FILES_TOTAL, bytes_total = _audiofiles_count(_ARGS.src, sp)

        if _ARGS.count:
            _show(
                f" {DONE_ICON if _FILES_TOTAL else WARNING_ICON}"
                + f" Valid: {_FILES_TOTAL} file(s)",
                end="",
            )
            _show(f"; Volume: {human_fine(bytes_total)}", end="")
            if _FILES_TOTAL > 1:
                _show(f"; Average: {human_fine(bytes_total // _FILES_TOTAL)}", end="")
            _show(f"; Time: {format_duration(perf_counter() - _START_TIME)}")
        else:
            _INVALID_TOTAL = 0
            _SUSPICIOUS_TOTAL = 0

            _album_copy()

        if _INVALID_TOTAL > 0:
            _show(f" {INVALID_ICON} Broken: {_INVALID_TOTAL} file(s)")
        if _SUSPICIOUS_TOTAL > 0:
            _show(f" {SUSPICIOUS_ICON} Suspicious: {_SUSPICIOUS_TOTAL} file(s)")

        for line in _SHORT_LOG:
            _show(f" {WARNING_ICON} {line}")
        _SHORT_LOG.clear()

    except KeyboardInterrupt:
        _show(f" {WARNING_ICON} Aborted manually.", file=sys.stderr)
        return 1

    return 0


def _set_args_click(context_params: dict) -> None:
    """
    To be called once from main() before _run().
    """
    global _ARGS

    _ARGS = RestrictedDotDict(copy.deepcopy(context_params))


def run(**kwargs) -> int:
    """
    Sets up context parameters manually via kwargs
    and runs the whole Procrustes business.

    To be used from Python code.
    """
    global _ARGS

    _ARGS = RestrictedDotDict(copy.deepcopy(CLEAN_CONTEXT_PARAMS))
    for k, v in kwargs.items():
        if k not in _ARGS:
            _show(f' {WARNING_ICON} Nonexistent parameter "{k}"')
            return 1
        _ARGS[k] = v

    return _run()


if __name__ == "__main__":
    print(
        f" {WARNING_ICON} Module [{Path(__file__).name}] is not runnable.",
        file=sys.stderr,
    )
    sys.exit(1)
