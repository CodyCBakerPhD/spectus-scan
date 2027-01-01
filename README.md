# con/spectus (Scan)

Python library used by the `con/spectus` ecosystem.

It finds the GitHub Actions workflow runs of many repositories that finished since it last looked, and records a summary of each.
How, and what it records, is described in [docs/workflow_runs.md](docs/workflow_runs.md).

| Repository | What it is |
| --- | --- |
| [spectus](https://github.com/CodyCBakerPhD/spectus) | the web page that shows the records |
| **spectus-scan** | what records them |
| [spectus-template](https://github.com/CodyCBakerPhD/spectus-template) | what a repository that holds records is made from |
| [spectus-data](https://github.com/CodyCBakerPhD/spectus-data) | one such repository |

## In a data repository

To have records of your own, start from [spectus-template](https://github.com/CodyCBakerPhD/spectus-template), which has it all set up.
Its workflows do no more than call the two here:

- [`scan.yml`](.github/workflows/scan.yml) scans the repositories that the `config` branch lists, and writes the `data` and `viewer` branches.
- [`validate-config.yml`](.github/workflows/validate-config.yml) checks the `config` branch, and pull requests into it.

```yaml
jobs:
  scan:
    permissions:
      contents: write
      actions: read
      checks: read
    uses: CodyCBakerPhD/spectus-scan/.github/workflows/scan.yml@v0.1.0
    secrets:
      SPECTUS_TOKEN: ${{ secrets.SPECTUS_TOKEN }}
```

## On the command line

```bash
pip install git+https://github.com/CodyCBakerPhD/spectus-scan
GITHUB_TOKEN=... spectus-scan scan --config config.json --data-dir data-branch --cache-dir .spectus-cache
```

## Releases

A new `version` in `pyproject.toml` is released once it is on `main`.
Dependabot then opens a pull request in each data repository that changes the version it calls.
