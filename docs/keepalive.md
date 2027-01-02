# Keeping schedules alive

GitHub turns scheduled workflows off in public repositories after 60 days without activity.
Daily tests and checks then stop running, and little says so.
Enabling a workflow through the API starts that time over, even if it is enabled.
That is called a ping here.

A data repository with a `KEEPALIVE_TOKEN` does this as a part of its hourly scan, once a week.
It covers every public repository that belongs to the token's user, or to an organization that user is a member of, and that the user can push to.
Which repositories the `config` branch lists does not matter.

- Only workflows with a schedule are pinged, as their file is on the default branch.
- Workflows that somebody turned off are left alone, and so are those turned off because their repository is a fork.
- Private and archived repositories are left out.
  GitHub does not turn schedules off in private ones, and everything here is public, the log included.

## The token

1. [Generate a new **classic** token](https://github.com/settings/tokens/new?scopes=repo&description=spectus%20keepalive) with the `repo` scope, which is [what GitHub asks for](https://docs.github.com/en/rest/actions/workflows#enable-a-workflow) to enable a workflow.
   It can change all of your repositories, so give it an expiration, and store it nowhere else.
2. For any organization that enforces SAML single sign-on, click **Configure SSO** next to the token and authorize it.
3. Add it to the data repository [as a repository secret](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets) named `KEEPALIVE_TOKEN`.

The next scan does the first round.
A workflow or repository that refuses is reported as a warning, and recorded with the reason.
If the token is rejected, or nothing can be pinged at all, the scan is published as usual but ends in failure, and it is tried again a day later.

## Records

On the `data` branch, `keepalive/{YYYYMM}.jsonl` holds a line for every repository at every round, such as:

```json
{"2027-01-04T12:23":{"id":"R_kgDO…","repository":"con/spectus","checked_at":"2027-01-04T12:23:41Z","workflows":[{"name":"Tests","path":".github/workflows/tests.yml","schedules":["17 12 * * 1"],"pinged_at":"2027-01-04T12:23:41Z","was_disabled":false,"error":null}]}}
```

The schema is [`keepalive.yaml`](../src/conspectus/schemas/keepalive.yaml), with its JSON Schema export beside it.
On the `viewer` branch, `keepalive.jsonl` holds the newest line of each repository, without those not checked for 60 days.
A repository that is archived, or that the token can no longer push to, is dropped at the next round.
One that GitHub no longer lists at all may only be out of the token's reach, so it stays, with a last ping that grows old.

## By hand

This lists what would be pinged, and changes nothing:

```bash
KEEPALIVE_TOKEN=... conspectus keepalive --data-dir data-branch --dry-run
```

With `--now` instead, it does not wait for a week to pass.
