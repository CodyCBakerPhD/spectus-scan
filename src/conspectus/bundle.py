"""
What the web page reads: the records of the `data` branch joined into few files, for the `viewer` branch.

The page, https://github.com/con/spectus, is a static site that reads these files straight from GitHub. One file per
owner and month, `{owner}/{YYYYMM}.jsonl`, keeps it to a few requests however many repositories there are, and
`manifest.json` beside them says which there are. A file that would grow too large for GitHub goes on in
`{owner}/{YYYYMM}.2.jsonl` and so on. Where schedules are kept alive, `keepalive.jsonl` holds the newest record of that
for each repository. Everything here can be made again from the `data` branch.
"""

import datetime
import functools
import json
import pathlib
import re
import shutil
import typing

import jsonschema

from . import keepalive, records
from .storage import DataStore

MANIFEST_SCHEMA_PATH = records.SCHEMAS_DIRECTORY / "manifest.schema.json"
# To be raised when the page has to be changed before it can read what is written here
FORMAT = 1
# GitHub refuses a push with a file of more than 100 MB, and with it everything else in that push
LARGEST_FILE = 50_000_000

_MONTH_FILE = re.compile(r"\d{6}\.jsonl")


@functools.cache
def _validator() -> jsonschema.Draft201909Validator:
    schema = json.loads(MANIFEST_SCHEMA_PATH.read_text())
    return jsonschema.Draft201909Validator(schema, format_checker=jsonschema.Draft201909Validator.FORMAT_CHECKER)


class _JoinedFiles:
    """The files that the records of an owner and month are written to, one after the other."""

    def __init__(self, output_dir: pathlib.Path, /) -> None:
        self._output_dir = output_dir
        # The number of parts of each `{owner}/{YYYYMM}`, and the size of the last of them
        self._parts: dict[str, int] = {}
        self._sizes: dict[str, int] = {}

    @property
    def split(self) -> dict[str, int]:
        """The number of parts of each file that is in more than one."""
        return {name: parts for name, parts in self._parts.items() if parts > 1}

    def append(self, name: str, lines: typing.Iterable[str], /) -> bool:
        """Append lines to a file, going on in a new part whenever one is full, and return whether there were any."""
        file: typing.TextIO | None = None
        try:
            for line in lines:
                size = len(line.encode())
                if name not in self._parts or self._sizes[name] + size > LARGEST_FILE:
                    self._parts[name] = self._parts.get(name, 0) + 1
                    self._sizes[name] = 0
                    if file is not None:
                        file.close()
                        file = None
                if file is None:
                    part = self._parts[name]
                    path = self._output_dir / f"{name}{'' if part == 1 else f'.{part}'}.jsonl"
                    path.parent.mkdir(exist_ok=True)
                    file = path.open("a")
                file.write(line)
                self._sizes[name] += size
        finally:
            if file is not None:
                file.close()
        return file is not None


def _clear(directory: pathlib.Path, /) -> None:
    """Empty a directory, but for the `.git` of a checkout."""
    for path in directory.iterdir():
        if path.name == ".git":
            continue
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()


def write_bundle(*, data_dir: pathlib.Path, output_dir: pathlib.Path, now: datetime.datetime) -> dict[str, typing.Any]:
    """
    Write the bundle of the records in a checkout of the `data` branch, in place of whatever is in `output_dir`.

    Returns
    -------
    dict
        The manifest.

    """
    store = DataStore(data_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    _clear(output_dir)

    repositories: dict[str, list[str]] = {}
    joined = _JoinedFiles(output_dir)
    for repository in store.repositories():
        for path in sorted((store.directory / repository).iterdir()):
            if not _MONTH_FILE.fullmatch(path.name):
                continue
            with path.open() as file:
                # A record keeps the name its repository had before it was renamed; it is filed under the one it has now
                lines = (
                    records.to_line(records.from_line(line) | {"repository": repository}) + "\n"
                    for line in file
                    if line.strip()
                )
                if joined.append(f"{repository.partition('/')[0]}/{path.stem}", lines):
                    repositories.setdefault(repository, []).append(path.stem)

    manifest: dict[str, typing.Any] = {
        "format": FORMAT,
        "generated_at": records.format_datetime(now),
        "repositories": repositories,
    }
    if joined.split:
        manifest["parts"] = joined.split
    kept = [record for record in keepalive.KeepaliveStore(data_dir).newest().values() if record["workflows"]]
    if kept:
        manifest["keepalive_at"] = max(record["checked_at"] for record in kept)
        ordered = sorted(kept, key=lambda record: record["repository"].casefold())
        text = "".join(keepalive.to_line(record) + "\n" for record in ordered)
        (output_dir / "keepalive.jsonl").write_text(text)
    _validator().validate(manifest)
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=4) + "\n")
    return manifest
