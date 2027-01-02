import datetime
import json

import pytest

from conspectus.bundle import write_bundle
from conspectus.cache import Cache
from conspectus.github import GitHubClient, HttpResponse
from conspectus.keepalive import KeepaliveStore, Keeper, render_summary

from .conftest import NOW

NIGHTLY = "on:\n  schedule:\n    - cron: '0 3 * * *'\n  push:\n"
SAML = HttpResponse(
    status=403,
    headers={},
    body=b'{"message":"Resource protected by organization SAML enforcement."}',
)
UNAUTHORIZED = HttpResponse(status=401, headers={}, body=b'{"message":"Bad credentials"}')
FORBIDDEN = HttpResponse(status=200, headers={}, body=b'{"errors": [{"type": "FORBIDDEN", "message": "no"}]}')
DAY = datetime.timedelta(days=1)


@pytest.fixture
def add(github):
    """Add a workflow to a repository, which is made if it is not there yet."""

    def add_workflow(full_name: str, name: str, text: str | None = NIGHTLY, **fields):
        repository = github.repositories.get(full_name) or github.add_repository(full_name)
        workflow = github.add_workflow(repository, name)
        workflow.text = text
        for field, value in fields.items():
            setattr(workflow, field, value)
        return workflow

    return add_workflow


@pytest.fixture
def keep(github, clock, data_dir, cache_dir):
    """Keep schedules alive as a fresh scan would: reading the cache and the data branch from disk."""
    pauses = []

    def run(*, regardless: bool = False, dry_run: bool = False):
        cache = Cache(cache_dir)
        client = GitHubClient(token="token", cache=cache, transport=github, sleep=lambda _: None, now=clock)
        store = KeepaliveStore(data_dir)
        keeper = Keeper(client=client, cache=cache, store=store, dry_run=dry_run, now=clock, sleep=pauses.append)
        return keeper.run(regardless=regardless)

    run.pauses = pauses
    return run


def kept(data_dir) -> dict[str, dict]:
    return {record["repository"]: record for record in KeepaliveStore(data_dir).newest().values()}


def test_scheduled_workflows_are_pinged_and_recorded(github, add, keep, data_dir):
    add("con/a", "Nightly")
    add("con/a", "Tests", "on: push")
    add("con/a", "Empty", None)
    add("dandi/b", "Weekly", NIGHTLY.replace("0 3 * * *", "0 3 * * 1"), state="disabled_inactivity")
    add("dandi/c", "Tests", "on: [push")

    result = keep()
    assert github.enabled == ["con/a/nightly.yml", "dandi/b/weekly.yml"]
    assert (result.pinged, result.repositories, result.turned_on) == (2, 2, ["dandi/b/weekly.yml"])
    assert (result.warnings, result.failed, result.skipped) == ([], None, None)
    assert keep.pauses == [1, 1]
    assert kept(data_dir) == {
        "con/a": {
            "id": github.repositories["con/a"].node_id,
            "repository": "con/a",
            "checked_at": "2026-10-17T12:00:00Z",
            "workflows": [
                {
                    "name": "Nightly",
                    "path": ".github/workflows/nightly.yml",
                    "schedules": ["0 3 * * *"],
                    "pinged_at": "2026-10-17T12:00:00Z",
                    "was_disabled": False,
                    "error": None,
                },
            ],
        },
        "dandi/b": {
            "id": github.repositories["dandi/b"].node_id,
            "repository": "dandi/b",
            "checked_at": "2026-10-17T12:00:00Z",
            "workflows": [
                {
                    "name": "Weekly",
                    "path": ".github/workflows/weekly.yml",
                    "schedules": ["0 3 * * 1"],
                    "pinged_at": "2026-10-17T12:00:00Z",
                    "was_disabled": True,
                    "error": None,
                },
            ],
        },
    }
    # Repositories without a schedule cost nothing but their share of the query
    assert [url for url, _ in github.rest_requests("/repos/")] == [
        f"https://api.github.com/repos/{name}/actions/workflows?per_page=100" for name in ("con/a", "dandi/b")
    ]


def test_what_is_not_ours_to_keep_alive_is_left_alone(github, add, keep, data_dir, capsys):
    add("con/a", "Off", state="disabled_manually")
    add("con/a", "Forked", state="disabled_fork")
    add("con/a", "Dynamic", state="active").path = "dynamic/pages/pages-build-deployment"
    add("con/hidden", "Nightly")
    github.repositories["con/hidden"].private = True
    add("con/old", "Nightly")
    github.repositories["con/old"].archived = True
    add("con/theirs", "Nightly")
    github.repositories["con/theirs"].can_push = False

    result = keep()
    assert (github.enabled, kept(data_dir), result.failed) == ([], {}, None)
    # A private repository is named nowhere, and not even asked about
    assert "hidden" not in render_summary(result, dry_run=False) + capsys.readouterr().out
    assert not github.rest_requests("hidden")


def test_it_is_done_once_a_week(github, add, keep, clock, data_dir, cache_dir):
    add("con/a", "Nightly")
    assert keep().skipped is None

    clock.now += 6 * DAY
    github.clear_requests()
    assert "less than a week ago" in keep().skipped
    # Without the cache, the records tell
    (cache_dir / "keepalive.json").unlink()
    assert "less than a week ago" in keep().skipped
    assert github.requests == []

    clock.now += DAY
    assert keep().skipped is None
    assert len(github.enabled) == 2
    assert kept(data_dir)["con/a"]["workflows"][0]["pinged_at"] == "2026-10-24T12:00:00Z"
    assert len((data_dir / "keepalive/202610.jsonl").read_text().splitlines()) == 2

    assert keep(regardless=True).pinged == 1


def test_a_rejected_token_is_tried_again_a_day_later(github, add, keep, clock, data_dir):
    add("con/a", "Nightly")
    github.failures = [UNAUTHORIZED]
    assert "401" in keep().failed
    clock.now += DAY / 2
    assert "less than a day ago" in keep().skipped
    clock.now += DAY / 2
    assert keep().failed is None
    assert list(kept(data_dir)) == ["con/a"]


def test_what_an_attempt_got_to_is_not_repeated(github, add, keep, clock):
    for name in ("con/a", "con/b", "con/c"):
        add(name, "Nightly")
    github.refusing["con/b"] = HttpResponse(status=401, headers={}, body=b"expired")
    assert "401" in keep().failed
    assert github.enabled == ["con/a/nightly.yml"]

    github.refusing.clear()
    clock.now += DAY
    assert keep().failed is None
    assert github.enabled == ["con/a/nightly.yml", "con/b/nightly.yml", "con/c/nightly.yml"]
    clock.now += 7 * DAY
    assert keep().pinged == 3


def test_what_was_refused_is_tried_again_a_day_later(github, add, keep, clock, data_dir):
    for name in ("con/a", "con/b"):
        add(name, "Nightly")
    github.refusing["con"] = SAML
    assert "nothing could be pinged" in keep().failed
    clock.now += DAY
    assert "nothing could be pinged" in keep().failed
    github.refusing.clear()
    clock.now += DAY
    assert (keep().pinged, github.enabled) == (2, ["con/a/nightly.yml", "con/b/nightly.yml"])
    assert all(record["workflows"][0]["error"] is None for record in kept(data_dir).values())


def test_only_what_is_refused_being_left_is_no_failure(github, add, keep, clock):
    for name in ("con/a", "locked/b", "other/c"):
        add(name, "Nightly")
    github.refusing |= {"locked": SAML, "other/c": UNAUTHORIZED}
    assert "401" in keep().failed
    del github.refusing["other/c"]
    github.repositories["other/c"].archived = True
    clock.now += DAY
    result = keep()
    # The one that worked did so the day before
    assert (result.pinged, len(result.warnings), result.failed) == (0, 1, None)


def test_a_first_round_that_is_killed_goes_on_a_day_later(github, add, keep, clock, data_dir, monkeypatch):
    for name in ("con/a", "con/b", "con/c"):
        add(name, "Nightly")
    append = KeepaliveStore.append

    def killed_after_one(self, record):
        append(self, record)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(KeepaliveStore, "append", killed_after_one)
        with pytest.raises(KeyboardInterrupt):
            keep()
    clock.now += DAY / 24
    assert "less than a day ago" in keep().skipped
    clock.now += DAY
    assert keep().failed is None
    assert github.enabled == ["con/a/nightly.yml", "con/b/nightly.yml", "con/c/nightly.yml"]
    assert len(kept(data_dir)) == 3


def test_a_repository_that_cannot_be_reached_any_more_says_so(github, add, keep, clock, data_dir, monkeypatch):
    for name in ("con/a", "con/listed", "con/never", "con/read"):
        add(name, "Nightly")
    github.unanswerable[github.repositories["con/never"].node_id] = FORBIDDEN
    keep()
    clock.now += 7 * DAY
    github.unanswerable[github.repositories["con/read"].node_id] = FORBIDDEN
    usual = github._rest
    missing = HttpResponse(status=404, headers={}, body=b"")
    monkeypatch.setattr(github, "_rest", lambda url, headers: missing if "con/listed/" in url else usual(url, headers))
    result = keep()
    assert (result.pinged, len(result.warnings), result.failed) == (1, 3, None)
    now = kept(data_dir)
    assert {name: record["workflows"][0]["error"] for name, record in now.items()} == {
        "con/a": None,
        "con/listed": "Its workflows could not be listed",
        "con/read": "Its workflow files could not be read",
    }
    assert now["con/read"]["workflows"][0]["pinged_at"] == "2026-10-17T12:00:00Z"
    assert now["con/read"]["checked_at"] == "2026-10-24T12:00:00Z"


def test_a_repository_that_is_not_to_be_kept_alive_any_more_is_dropped(github, add, keep, clock, data_dir):
    for name in ("con/a", "con/archived", "con/theirs", "con/hidden"):
        add(name, "Nightly")
    keep()
    github.repositories["con/archived"].archived = True
    github.repositories["con/theirs"].can_push = False
    github.repositories["con/hidden"].private = True
    clock.now += 7 * DAY
    keep()
    workflows = {name: record["workflows"] for name, record in kept(data_dir).items()}
    assert (workflows["con/archived"], workflows["con/theirs"]) == ([], [])
    # That it is not listed may have other reasons, so that its last ping grows old
    assert workflows["con/hidden"][0]["pinged_at"] == "2026-10-17T12:00:00Z"
    lines = (data_dir / "keepalive/202610.jsonl").read_text()
    clock.now += 7 * DAY
    keep(dry_run=True)
    assert (data_dir / "keepalive/202610.jsonl").read_text() == lines


def test_a_refusal_keeps_the_time_of_the_last_ping(github, add, keep, clock, data_dir):
    add("con/a", "Nightly")
    add("locked/b", "Nightly")
    add("locked/b", "Weekly")
    add("locked/c", "Nightly")
    keep()

    clock.now += 7 * DAY
    github.refusing["locked"] = SAML
    github.clear_requests()
    result = keep()
    # An organization that does not let the token in is asked once
    assert len([url for method, url, _, _ in github.requests if method == "PUT" and "locked" in url]) == 1
    assert len(result.warnings) == 1
    assert "SAML" in result.warnings[0]
    assert (result.pinged, result.failed) == (1, None)
    for name in ("locked/b", "locked/c"):
        for workflow in kept(data_dir)[name]["workflows"]:
            assert workflow["pinged_at"] == "2026-10-17T12:00:00Z"
            assert "SAML" in workflow["error"]


def test_a_workflow_that_was_never_pinged_says_so(github, add, keep, data_dir):
    add("con/a", "Nightly")
    github.refusing["con/a"] = HttpResponse(status=422, headers={}, body=b'{"message":"Unable to enable"}')
    assert "nothing could be pinged" in keep().failed
    (workflow,) = kept(data_dir)["con/a"]["workflows"]
    assert workflow["pinged_at"] is None
    assert workflow["error"] == "Unable to enable (422)"

    github.refusing["con/a"] = HttpResponse(status=403, headers={}, body=b"<html>")
    keep(regardless=True)
    (workflow,) = kept(data_dir)["con/a"]["workflows"]
    assert workflow["error"] == "GitHub gave no reason (403)"


def test_a_repository_that_cannot_be_read_does_not_hold_the_others_up(github, add, keep, data_dir):
    for name in ("con/a", "con/b", "con/c"):
        add(name, "Nightly")
    github.unanswerable[github.repositories["con/b"].node_id] = FORBIDDEN
    result = keep()
    assert sorted(kept(data_dir)) == ["con/a", "con/c"]
    assert [warning.partition(":")[0] for warning in result.warnings] == ["con/b"]


@pytest.mark.parametrize(
    "answer",
    [HttpResponse(status=502, headers={}, body=b""), HttpResponse(status=401, headers={}, body=b"")],
)
def test_an_outage_stops_it(github, add, keep, answer):
    add("con/a", "Nightly")
    github.unanswerable[github.repositories["con/a"].node_id] = answer
    assert str(answer.status) in keep().failed


def test_a_list_of_workflows_that_is_refused_is_reported(github, add, keep, data_dir, monkeypatch):
    add("con/a", "Nightly")
    add("con/b", "Nightly")
    usual = github._rest

    def refuse_a(url, headers):
        return HttpResponse(status=404, headers={}, body=b"") if "con/a/" in url else usual(url, headers)

    monkeypatch.setattr(github, "_rest", refuse_a)
    result = keep()
    assert list(kept(data_dir)) == ["con/b"]
    assert "con/a: its workflows could not be listed" in result.warnings[0]

    monkeypatch.setattr(github, "_rest", lambda _url, _headers: UNAUTHORIZED)
    assert "401" in keep(regardless=True).failed


def test_a_repository_without_schedules_any_more_is_dropped(github, add, keep, clock, data_dir, tmp_path):
    workflow = add("con/a", "Nightly")
    add("con/b", "Nightly")
    keep()
    workflow.text = "on: push"
    clock.now += 7 * DAY
    keep()
    assert kept(data_dir)["con/a"]["workflows"] == []
    write_bundle(data_dir=data_dir, output_dir=tmp_path / "viewer", now=clock.now)
    (line,) = (tmp_path / "viewer/keepalive.jsonl").read_text().splitlines()
    assert next(iter(json.loads(line).values()))["repository"] == "con/b"


def test_a_renamed_repository_is_listed_once(github, add, keep, clock, data_dir):
    add("con/old", "Nightly")
    keep()
    github.rename("con/old", "con/new")
    clock.now += 7 * DAY
    keep()
    assert list(kept(data_dir)) == ["con/new"]


def test_a_repository_not_checked_for_long_is_forgotten(github, add, keep, clock, data_dir):
    add("con/a", "Nightly")
    add("con/gone", "Nightly")
    keep()
    github.repositories.pop("con/gone")
    for week in range(1, 10):
        clock.now += 7 * DAY
        keep()
        assert ("con/gone" in kept(data_dir)) == (7 * week < 60)


def test_a_dry_run_changes_nothing(github, add, keep, data_dir, cache_dir):
    add("con/a", "Nightly", state="disabled_inactivity")
    result = keep(dry_run=True, regardless=True)
    assert (result.pinged, result.turned_on) == (1, ["con/a/nightly.yml"])
    assert (github.enabled, kept(data_dir), cache_dir.exists()) == ([], {}, False)
    assert "would be pinged: 1" in render_summary(result, dry_run=True)


def test_the_bundle_says_when_schedules_were_last_kept_alive(add, keep, data_dir, tmp_path):
    output_dir = tmp_path / "viewer"
    assert "keepalive_at" not in write_bundle(data_dir=data_dir, output_dir=output_dir, now=NOW)
    assert not (output_dir / "keepalive.jsonl").exists()
    add("con/b", "Nightly")
    add("Con/a", "Nightly")
    keep()
    manifest = write_bundle(data_dir=data_dir, output_dir=output_dir, now=NOW)
    assert manifest["keepalive_at"] == "2026-10-17T12:00:00Z"
    lines = (output_dir / "keepalive.jsonl").read_text().splitlines()
    assert [next(iter(json.loads(line).values()))["repository"] for line in lines] == ["Con/a", "con/b"]


def test_the_summary_lists_what_was_turned_on_again(github, add, keep):
    add("con/a", "Nightly", state="disabled_inactivity")
    add("locked/b", "Nightly")
    github.refusing["locked"] = SAML
    summary = render_summary(keep(), dry_run=False)
    assert "pinged: 1, in 2 repositories" in summary
    assert "  - `con/a/nightly.yml`" in summary
    assert "Problems: 1" in summary
    assert "Nothing to do: schedules were kept alive on 2026-10-17" in render_summary(keep(), dry_run=False)
