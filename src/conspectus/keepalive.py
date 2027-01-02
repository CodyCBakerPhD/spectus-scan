"""
Keeping schedules alive, and a record of it.

GitHub turns a scheduled workflow off once its public repository has had no activity for 60 days, without telling
anyone. Enabling a workflow through the API, even one that is enabled, starts that time over. This is done once a week
for every scheduled workflow in the public repositories that a token can push to, and is called a ping here.

It takes a token that may change workflows, unlike a scan, which only reads. Nothing here may name a private
repository: what is printed and recorded is public.

On the `data` branch, each record is one line of `keepalive/{YYYYMM}.jsonl`, in the same form as that of a run: what was
done for one repository at one time. The newest one of each says all there is to know.
"""

import dataclasses
import datetime
import functools
import http
import json
import pathlib
import time
import typing

import jsonschema

from . import queries, records
from .cache import Cache
from .github import GitHubClient, GitHubError, RateLimitError
from .schedules import parse_schedules

JSON = typing.Any

KEEPALIVE_SCHEMA_PATH = records.SCHEMAS_DIRECTORY / "keepalive.schema.json"
WORKFLOWS_DIRECTORY = ".github/workflows/"
# Left alone: a workflow that somebody turned off, or that GitHub did because its repository is a fork
PINGED_STATES = ("active", "disabled_inactivity")
INTERVAL = datetime.timedelta(days=7)
# After one that did not get through, so that an expired token is not reported every hour
RETRY_INTERVAL = datetime.timedelta(days=1)
# GitHub turns a schedule off after this long, so what was last checked before that is of no more use
LIFETIME = datetime.timedelta(days=60)
# What GitHub asks for between requests that change something
SECONDS_BETWEEN_PINGS = 1


@functools.cache
def _validator() -> jsonschema.Draft201909Validator:
    schema = json.loads(KEEPALIVE_SCHEMA_PATH.read_text())
    return jsonschema.Draft201909Validator(schema, format_checker=jsonschema.Draft201909Validator.FORMAT_CHECKER)


def to_line(record: records.Record, /) -> str:
    """Render a record as its line of a `.jsonl` file, without the newline."""
    minute = records.parse_datetime(record["checked_at"]).astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M")
    return json.dumps({minute: record}, separators=(",", ":"), ensure_ascii=False)


class KeepaliveStore:
    """The `keepalive/` directory of a checkout of the `data` branch."""

    def __init__(self, root: pathlib.Path, /) -> None:
        self.directory = root / "keepalive"

    def append(self, record: records.Record, /) -> None:
        """Append a record to the file of its month."""
        _validator().validate(record)
        month = records.parse_datetime(record["checked_at"]).astimezone(datetime.UTC).strftime("%Y%m")
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / f"{month}.jsonl").open("a") as file:
            file.write(to_line(record) + "\n")

    def newest(self) -> dict[str, records.Record]:
        """Return the newest record of each repository, by its node ID, of those checked lately."""
        newest: dict[str, records.Record] = {}
        for path in sorted(self.directory.glob("*.jsonl")):
            with path.open() as file:
                for line in file:
                    if line.strip():
                        record = records.from_line(line)
                        newest[record["id"]] = record
        last = max((record["checked_at"] for record in newest.values()), default=None)
        if last is None:
            return {}
        earliest = records.parse_datetime(last) - LIFETIME
        return {
            key: record for key, record in newest.items() if records.parse_datetime(record["checked_at"]) > earliest
        }


@dataclasses.dataclass
class KeepaliveResult:
    """What was done to keep schedules alive, for the summary."""

    # Why nothing was done, where nothing had to be
    skipped: str | None = None
    repositories: int = 0
    pinged: int = 0
    # Each as `owner/name/file.yml`
    turned_on: list[str] = dataclasses.field(default_factory=list)
    warnings: list[str] = dataclasses.field(default_factory=list)
    # Why it stopped before all was done
    failed: str | None = None


class Keeper:
    """Pings the scheduled workflows of the repositories that a token can push to, and records it."""

    def __init__(  # noqa: PLR0913 (all keyword-only)
        self,
        *,
        client: GitHubClient,
        cache: Cache,
        store: KeepaliveStore,
        dry_run: bool = False,
        now: typing.Callable[[], datetime.datetime] = lambda: datetime.datetime.now(tz=datetime.UTC),
        sleep: typing.Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._cache = cache
        self._store = store
        self._dry_run = dry_run
        self._now = now
        self._sleep = sleep
        # Why each owner whose organization does not let the token in refuses it
        self._refused: dict[str, str] = {}

    def _moment(self, name: str, /) -> datetime.datetime | None:
        value = self._cache.keepalive.get(name)
        return records.parse_datetime(value) if value else None

    def _not_due(self, newest: dict[str, records.Record], /) -> str | None:
        """Return why nothing has to be done yet, or None if it is time."""
        attempted, completed = self._moment("attempted_at"), self._moment("completed_at")
        if completed is None and attempted is None and newest:
            # The cache was lost
            completed = max(records.parse_datetime(record["checked_at"]) for record in newest.values())
        if completed is not None and self._now() - completed < INTERVAL:
            return f"schedules were kept alive on {records.format_datetime(completed)}, less than a week ago"
        if attempted is not None and self._now() - attempted < RETRY_INTERVAL:
            return f"it was tried on {records.format_datetime(attempted)}, less than a day ago"
        return None

    def run(self, *, regardless: bool = False) -> KeepaliveResult:
        """Ping every scheduled workflow if it is time to, or regardless of that."""
        result = KeepaliveResult()
        newest = self._store.newest()
        if not regardless:
            result.skipped = self._not_due(newest)
            if result.skipped is not None:
                return result

        started = self._now()
        if not self._dry_run:
            # Before anything else, in case this is stopped on the way
            self._cache.keepalive["attempted_at"] = records.format_datetime(started)
            self._cache.save()
        done: set[str] = set()
        try:
            repositories = self._repositories(newest)
            if not regardless:
                # What an attempt that stopped halfway already did, but not what it was refused
                recent = started - INTERVAL + RETRY_INTERVAL
                done = {
                    key
                    for key, record in newest.items()
                    if records.parse_datetime(record["checked_at"]) > recent
                    and all(workflow["error"] is None for workflow in record["workflows"])
                }
                repositories = [repository for repository in repositories if repository["node_id"] not in done]
            for start in range(0, len(repositories), queries.REPOSITORIES_PER_FILES_QUERY):
                batch = repositories[start : start + queries.REPOSITORIES_PER_FILES_QUERY]
                for repository, schedules in self._schedules(batch, newest=newest, result=result):
                    self._keep(repository, schedules, before=newest.get(repository["node_id"]), result=result)
        except GitHubError as exception:
            result.failed = str(exception)[:500]
        if result.failed is None and result.warnings and not result.pinged and not done and not self._dry_run:
            result.failed = f"nothing could be pinged: {result.warnings[0]}"

        if not self._dry_run and result.failed is None:
            self._cache.keepalive["completed_at"] = records.format_datetime(started)
            self._cache.save()
        return result

    def _all_pages(self, path: str, /, *, key: str | None = None) -> list[JSON]:
        """Collect every page of a list, or of the one under `key`. What was cached with another token is no help."""
        items: list[JSON] = []
        next_url: str | None = path
        while next_url is not None:
            page = self._client.rest(next_url)
            items += page.data if key is None else page.data[key]
            next_url = page.next_url
        return items

    def _repositories(self, newest: dict[str, records.Record], /) -> list[JSON]:
        """List the public repositories that the token can push to."""
        found = self._all_pages("/user/repos?visibility=public&affiliation=owner,organization_member&per_page=100")
        # Whatever was asked for, since these names are published
        public = [
            repository for repository in found if repository["visibility"] == "public" and not repository["private"]
        ]
        kept = []
        for repository in public:
            if not repository["archived"] and (repository.get("permissions") or {}).get("push"):
                kept.append(repository)
            elif newest.get(repository["node_id"], {}).get("workflows"):
                # It is not kept alive any more, on purpose. One that is not listed at all may only be out of reach,
                # for which its last ping is left to grow old
                self._record(repository, [])
        return kept

    def _record(self, repository: JSON, workflows: list[JSON], /) -> None:
        """Record the scheduled workflows of a repository as they are now."""
        if not self._dry_run:
            self._store.append(
                {
                    "id": repository["node_id"],
                    "repository": repository["full_name"],
                    "checked_at": records.format_datetime(self._now()),
                    "workflows": workflows,
                },
            )

    def _record_failure(self, repository: JSON, reason: str, /, *, before: records.Record | None) -> None:
        """Record that nothing could be done for a repository, whose workflows are only known from before."""
        workflows = (before or {}).get("workflows")
        if workflows:
            self._record(
                repository,
                [
                    workflow
                    | {"error": reason, "was_disabled": workflow["was_disabled"] and workflow["error"] is not None}
                    for workflow in workflows
                ],
            )

    def _schedules(
        self,
        repositories: list[JSON],
        /,
        *,
        newest: dict[str, records.Record],
        result: KeepaliveResult,
    ) -> list[tuple[JSON, dict[str, list[str]]]]:
        """Read the schedules in the workflow files of each repository, by the path of the file."""
        try:
            nodes = self._client.graphql(
                queries.WORKFLOW_FILES,
                {"ids": [repository["node_id"] for repository in repositories]},
                retries=1,
            )["nodes"]
        except GitHubError as error:
            if isinstance(error, RateLimitError) or error.status == http.HTTPStatus.UNAUTHORIZED:
                raise
            if len(repositories) == 1:
                if error.is_outage:
                    raise
                result.warnings.append(
                    f"{repositories[0]['full_name']}: its workflows could not be read ({error})"[:400],
                )
                before = newest.get(repositories[0]["node_id"])
                self._record_failure(repositories[0], "Its workflow files could not be read", before=before)
                return []
            # One that cannot be answered about fails the whole query it is in
            middle = len(repositories) // 2
            halves = (repositories[:middle], repositories[middle:])
            return [found for half in halves for found in self._schedules(half, newest=newest, result=result)]

        found: list[tuple[JSON, dict[str, list[str]]]] = []
        for repository, node in zip(repositories, nodes, strict=True):
            entries = ((node or {}).get("object") or {}).get("entries") or []
            schedules = {
                f"{WORKFLOWS_DIRECTORY}{entry['name']}": [
                    str(schedule) for schedule in parse_schedules((entry.get("object") or {}).get("text") or "")
                ]
                for entry in entries
                if entry["name"].endswith((".yml", ".yaml"))
            }
            found.append((repository, {path: crons for path, crons in schedules.items() if crons}))
        return found

    def _keep(
        self,
        repository: JSON,
        schedules: dict[str, list[str]],
        /,
        *,
        before: records.Record | None,
        result: KeepaliveResult,
    ) -> None:
        """Ping the scheduled workflows of a repository, and record it."""
        full_name = repository["full_name"]
        workflows: list[JSON] = []
        if schedules:
            try:
                listed = self._all_pages(f"/repos/{full_name}/actions/workflows?per_page=100", key="workflows")
            except GitHubError as error:
                if isinstance(error, RateLimitError) or error.status == http.HTTPStatus.UNAUTHORIZED or error.is_outage:
                    raise
                result.warnings.append(f"{full_name}: its workflows could not be listed ({error})"[:400])
                self._record_failure(repository, "Its workflows could not be listed", before=before)
                return
            pinged_before = {
                workflow["path"]: workflow["pinged_at"] for workflow in (before or {}).get("workflows", [])
            }
            for workflow in listed:
                if workflow["path"] in schedules and workflow["state"] in PINGED_STATES:
                    error_message = self._ping(full_name, workflow, result=result)
                    workflows.append(
                        {
                            "name": workflow["name"],
                            "path": workflow["path"],
                            "schedules": schedules[workflow["path"]],
                            "pinged_at": (
                                pinged_before.get(workflow["path"])
                                if error_message
                                else records.format_datetime(self._now())
                            ),
                            "was_disabled": workflow["state"] == "disabled_inactivity",
                            "error": error_message,
                        },
                    )
        # One that has none needs no record, unless an earlier one says that it does
        if not workflows and not (before or {}).get("workflows"):
            return
        result.repositories += bool(workflows)
        self._record(repository, workflows)

    def _ping(self, full_name: str, workflow: JSON, /, *, result: KeepaliveResult) -> str | None:
        """Ping a workflow, and return why it could not be."""
        label = f"{full_name}/{workflow['path'].removeprefix(WORKFLOWS_DIRECTORY)}"
        owner = full_name.partition("/")[0]
        if not self._dry_run and owner not in self._refused:
            self._sleep(SECONDS_BETWEEN_PINGS)
            try:
                self._client.put(f"/repos/{full_name}/actions/workflows/{workflow['id']}/enable")
            except GitHubError as error:
                if isinstance(error, RateLimitError) or error.status == http.HTTPStatus.UNAUTHORIZED or error.is_outage:
                    raise
                message = f"{(error.reason or 'GitHub gave no reason')[:200]} ({error.status})"
                result.warnings.append(f"{label}: could not be pinged ({message})")
                if "SAML" not in message:
                    return message
                # The same for all of its workflows
                self._refused[owner] = message
        if owner in self._refused:
            return self._refused[owner]
        result.pinged += 1
        if workflow["state"] == "disabled_inactivity":
            result.turned_on.append(label)
        return None


def render_summary(result: KeepaliveResult, /, *, dry_run: bool) -> str:
    """Render what was done as Markdown."""
    lines = ["## Keeping schedules alive", ""]
    if result.skipped:
        return "\n".join([*lines, f"Nothing to do: {result.skipped}.", ""])
    verb = "would be pinged" if dry_run else "pinged"
    lines.append(f"- Workflows {verb}: {result.pinged}, in {result.repositories} repositories")
    lines.append(f"- Of those, turned off by GitHub for lack of activity: {len(result.turned_on)}")
    lines += [f"  - `{label}`" for label in result.turned_on]
    if result.warnings:
        lines.append(f"- Problems: {len(result.warnings)}")
    return "\n".join([*lines, ""])
