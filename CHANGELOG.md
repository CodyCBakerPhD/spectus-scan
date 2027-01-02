# Changelog

## v0.2.0

### 🚀 Enhancement

- Data repositories with a `KEEPALIVE_TOKEN` now keep scheduled workflows from being turned off, once a week, and record when each was last pinged; this replaces the workflow that did so here. ([#5](https://github.com/CodyCBakerPhD/spectus-scan/pull/5))

## v0.1.0

### 🚀 Enhancement

- Added the `con-spectus` package, whose `conspectus` command records the GitHub Actions workflow runs of many repositories, and the two workflows through which data repositories run it. ([#1](https://github.com/CodyCBakerPhD/spectus-scan/pull/1))
