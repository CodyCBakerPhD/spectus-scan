import json
import pathlib
import sys

import pytest

import conspectus.__main__ as cli
from conspectus.config import format_config
from conspectus.github import GitHubClient, HttpResponse

from .fake_github import FakeGitHub


def run(monkeypatch, *arguments: str) -> int:
    monkeypatch.setattr(sys, "argv", ["conspectus", *arguments])
    with pytest.raises(SystemExit) as exited:
        cli.main()
    return exited.value.code


def test_validate_config_accepts_a_valid_file(monkeypatch, tmp_path: pathlib.Path, capsys):
    path = tmp_path / "config.json"
    path.write_text(format_config({"organizations": ["con"], "repositories": []}))
    assert run(monkeypatch, "validate-config", str(path)) == 0
    assert "is valid" in capsys.readouterr().out


def test_validate_config_annotates_each_problem(monkeypatch, tmp_path: pathlib.Path, capsys):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"organizations": ["con", "con"], "repositories": []}))
    assert run(monkeypatch, "validate-config", str(path)) == 1
    out = capsys.readouterr().out
    assert f"::error file={path}::organizations: 'con' is listed more than once" in out
    assert "not formatted" in out

    assert run(monkeypatch, "validate-config", "--skip-format-check", str(path)) == 1
    assert "not formatted" not in capsys.readouterr().out


def test_scan_needs_a_token(monkeypatch, tmp_path: pathlib.Path, capsys):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert run(monkeypatch, "scan", "--config", "config.json", "--data-dir", str(tmp_path)) == 1
    assert "GITHUB_TOKEN" in capsys.readouterr().out


def test_scan_appends_and_reports(monkeypatch, tmp_path: pathlib.Path, capsys):
    github = FakeGitHub()
    workflow = github.add_workflow(github.add_repository("con/spectus"), "Tests")
    github.add_run(workflow, "2026-10-17T00:00:00Z")
    monkeypatch.setattr(cli, "GitHubClient", lambda **kwargs: GitHubClient(**kwargs, transport=github))

    config_path = tmp_path / "config.json"
    config_path.write_text(format_config({"organizations": ["nobody"], "repositories": ["con/spectus"]}))
    summary_path, output_path = tmp_path / "summary.md", tmp_path / "output"
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_path))

    arguments = ["scan", "--config", str(config_path), "--data-dir", str(tmp_path / "data")]
    code = run(monkeypatch, *arguments, "--cache-dir", str(tmp_path / "cache"), "--time-budget-minutes", "5")
    assert code == 0
    assert "::warning::nobody: no such organization or user" in capsys.readouterr().out
    assert "Records appended: 1" in summary_path.read_text()
    assert output_path.read_text() == "appended=1\n"
    assert len(list((tmp_path / "data/data/con/spectus").glob("*.jsonl"))) == 1


def test_scan_fails_when_github_rejects_the_token(monkeypatch, tmp_path: pathlib.Path, capsys):
    def reject(**kwargs):
        return HttpResponse(status=401, headers={}, body=b'{"message": "Bad credentials"}')

    monkeypatch.setattr(cli, "GitHubClient", lambda **kwargs: GitHubClient(**kwargs, transport=reject))
    config_path = tmp_path / "config.json"
    config_path.write_text(format_config({"organizations": ["con"], "repositories": []}))
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert run(monkeypatch, "scan", "--config", str(config_path), "--data-dir", str(tmp_path / "data")) == 1
    assert "::error::GraphQL query returned 401" in capsys.readouterr().out


def test_scan_warns_when_stopped_early(monkeypatch, tmp_path: pathlib.Path, capsys):
    github = FakeGitHub()
    github.add_repository("con/spectus")
    monkeypatch.setattr(cli, "GitHubClient", lambda **kwargs: GitHubClient(**kwargs, transport=github))
    config_path = tmp_path / "config.json"
    config_path.write_text(format_config({"organizations": [], "repositories": ["con/spectus"]}))
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)

    arguments = ["scan", "--config", str(config_path), "--data-dir", str(tmp_path / "data")]
    assert run(monkeypatch, *arguments, "--time-budget-minutes", "0") == 0
    assert "::warning::Stopped early: the time budget ran out" in capsys.readouterr().out


def test_bundle_writes_what_the_page_reads(monkeypatch, tmp_path: pathlib.Path, capsys):
    arguments = ["bundle", "--data-dir", str(tmp_path / "data"), "--output-dir", str(tmp_path / "viewer")]
    assert run(monkeypatch, *arguments) == 0
    assert "Bundled the records of 0 repositories" in capsys.readouterr().out
    assert (tmp_path / "viewer/manifest.json").exists()


def test_keepalive_needs_a_token(monkeypatch, tmp_path: pathlib.Path, capsys):
    monkeypatch.delenv("KEEPALIVE_TOKEN", raising=False)
    assert run(monkeypatch, "keepalive", "--data-dir", str(tmp_path)) == 1
    assert "KEEPALIVE_TOKEN" in capsys.readouterr().out


def test_keepalive_reports(monkeypatch, tmp_path: pathlib.Path, capsys):
    github = FakeGitHub()
    for name in ("con/a", "locked/b"):
        github.add_workflow(github.add_repository(name), "Nightly").text = "on: {schedule: [{cron: '0 3 * * *'}]}"
    github.refusing["locked"] = HttpResponse(status=403, headers={}, body=b"SAML")
    monkeypatch.setattr(cli, "GitHubClient", lambda **kwargs: GitHubClient(**kwargs, transport=github))
    monkeypatch.setattr("conspectus.keepalive.SECONDS_BETWEEN_PINGS", 0)
    summary_path = tmp_path / "summary.md"
    monkeypatch.setenv("KEEPALIVE_TOKEN", "token")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))
    arguments = ["keepalive", "--data-dir", str(tmp_path / "data"), "--cache-dir", str(tmp_path / "cache")]

    assert run(monkeypatch, *arguments, "--dry-run") == 0
    assert github.enabled == []
    summary_path.unlink()
    assert run(monkeypatch, *arguments) == 0
    assert github.enabled == ["con/a/nightly.yml"]
    assert "::warning::locked/b/nightly.yml: could not be pinged" in capsys.readouterr().out
    assert "pinged: 1" in summary_path.read_text()

    # The hourly scans until a week has passed say so only in their log
    summary_path.unlink()
    assert run(monkeypatch, *arguments) == 0
    assert "Nothing to do" in capsys.readouterr().out
    assert not summary_path.exists()

    github.failures = [HttpResponse(status=401, headers={}, body=b"")]
    assert run(monkeypatch, *arguments, "--now") == 1
    assert "::error::Schedules were not all kept alive" in capsys.readouterr().out
