import datetime
import json
import pathlib

import pytest

from spectus_scan.bundle import write_bundle
from spectus_scan.records import from_line
from spectus_scan.storage import DataStore

from .conftest import NOW, config


def record(run_id: int, repository: str, created_at: str = "2026-10-05T08:09:00Z") -> dict:
    return {"id": run_id, "repository": repository, "created_at": created_at, "updated_at": created_at}


@pytest.fixture
def output_dir(tmp_path: pathlib.Path) -> pathlib.Path:
    return tmp_path / "viewer-branch"


def ids(path: pathlib.Path) -> list[int]:
    return [from_line(line)["id"] for line in path.read_text().splitlines()]


def test_records_are_joined_by_owner_and_month(data_dir, output_dir):
    DataStore(data_dir).append(
        [
            record(1, "con/spectus", "2026-09-05T00:00:00Z"),
            record(2, "con/spectus"),
            # A name that would be left out of a site on GitHub Pages
            record(3, "con/.github"),
            record(4, "dandi/dandi-cli"),
        ],
    )
    (data_dir / "data/con/spectus/notes.txt").write_text("not a month")

    manifest = write_bundle(data_dir=data_dir, output_dir=output_dir, now=NOW)
    assert manifest == {
        "format": 1,
        "generated_at": "2026-10-17T12:00:00Z",
        "repositories": {
            "con/.github": ["202610"],
            "con/spectus": ["202609", "202610"],
            "dandi/dandi-cli": ["202610"],
        },
    }
    assert json.loads((output_dir / "manifest.json").read_text()) == manifest
    files = sorted(str(path.relative_to(output_dir)) for path in output_dir.rglob("*.jsonl"))
    assert files == ["con/202609.jsonl", "con/202610.jsonl", "dandi/202610.jsonl"]
    assert ids(output_dir / "con/202610.jsonl") == [3, 2]


def test_records_are_given_the_name_their_repository_has_now(data_dir, output_dir):
    store = DataStore(data_dir)
    store.append([record(1, "con/old")])
    store.rename("con/old", "con/new")
    write_bundle(data_dir=data_dir, output_dir=output_dir, now=NOW)
    (line,) = (output_dir / "con/202610.jsonl").read_text().splitlines()
    assert json.loads(line) == {"2026-10-05T08:09": record(1, "con/new")}


def test_a_bundle_replaces_the_one_before_it_but_not_its_checkout(data_dir, output_dir):
    (output_dir / ".git").mkdir(parents=True)
    (output_dir / "gone").mkdir()
    (output_dir / "gone/202601.jsonl").write_text("old")
    (output_dir / "stray.txt").write_text("old")
    DataStore(data_dir).append([record(1, "con/spectus")])
    for _ in range(2):
        write_bundle(data_dir=data_dir, output_dir=output_dir, now=NOW)
    assert sorted(path.name for path in output_dir.iterdir()) == [".git", "con", "manifest.json"]
    assert ids(output_dir / "con/202610.jsonl") == [1]


def test_a_file_too_large_for_github_goes_on_in_parts(data_dir, output_dir, monkeypatch):
    runs = [record(index, f"con/{'ab'[index % 2]}") for index in range(1, 11)]
    DataStore(data_dir).append([*runs, record(11, "dandi/c")])
    line = len((data_dir / "data/dandi/c/202610.jsonl").read_bytes())
    monkeypatch.setattr("spectus_scan.bundle.LARGEST_FILE", 4 * line)

    manifest = write_bundle(data_dir=data_dir, output_dir=output_dir, now=NOW)
    assert manifest["parts"] == {"con/202610": 3}
    parts = [output_dir / f"con/202610{part}.jsonl" for part in ("", ".2", ".3")]
    assert all(path.stat().st_size <= 4 * line for path in parts)
    assert sorted(run_id for path in parts for run_id in ids(path)) == list(range(1, 11))
    assert len(list(output_dir.rglob("*.jsonl"))) == 4


def test_a_month_without_records_is_not_listed(data_dir, output_dir):
    DataStore(data_dir).append([record(1, "con/a")])
    (data_dir / "data/con/a/202609.jsonl").write_text("\n")
    manifest = write_bundle(data_dir=data_dir, output_dir=output_dir, now=NOW)
    assert manifest["repositories"] == {"con/a": ["202610"]}
    assert not (output_dir / "con/202609.jsonl").exists()


def test_there_is_a_manifest_before_there_are_records(data_dir, output_dir):
    assert write_bundle(data_dir=data_dir, output_dir=output_dir, now=NOW)["repositories"] == {}


def test_what_a_scan_records_can_be_bundled(github, make_scanner, data_dir, output_dir):
    workflow = github.add_workflow(github.add_repository("con/spectus"), "Tests")
    runs = [github.add_run(workflow, f"2026-10-{day}T09:00:00Z") for day in (15, 16)]
    make_scanner()[0].scan(config(repositories=["con/spectus"]))
    later = NOW + datetime.timedelta(minutes=1)
    assert write_bundle(data_dir=data_dir, output_dir=output_dir, now=later)["generated_at"] == "2026-10-17T12:01:00Z"
    assert ids(output_dir / "con/202610.jsonl") == [run.database_id for run in runs]
