# Agent instructions

- Always run `pre-commit` before committing and pushing changes
- Always bump the version in `pyproject.toml` appropriately when anything that data repositories run is changed: `src/`, `pyproject.toml` itself, or the `scan.yml` and `validate-config.yml` workflows (except for the versions of the actions in them). Merging the new version releases it, here and on PyPI as `con-spectus`, and only released changes reach them
- The changelog follows the version: a pull request that raises it also adds a short entry to `CHANGELOG.md`, and one that does not needs none. The entry goes under the heading of the new version (`## v{version}`), since merging releases it, and in the appropriate subsection (`### 🚀 Enhancement`, `### 🐛 Bug Fix`, `### 📝 Documentation`, `### 🔩 Dependency Updates`, `### 🏠 Internal`)
- Keep changelog entries concise: one sentence each, two at the very most, with the pull request at the end in the format `([#N](https://github.com/CodyCBakerPhD/spectus-scan/pull/N))`
- What a change lets people see on the page also goes into the `CHANGELOG.md` of [spectus](https://github.com/CodyCBakerPhD/spectus), with the pull request there that shows it
- PR titles should be human-readable and in the past tense; they should NOT use conventional commit style
- Use American English spelling everywhere (code, comments, and PR descriptions): "normalize" not "normalise", "color" not "colour", "behavior" not "behaviour"
- `README.md` is shown on PyPI, too, so its links have to be full addresses
- After changing a LinkML schema under `src/conspectus/schemas/`, regenerate its JSON Schema export with `python scripts/generate_json_schemas.py`
- Data repositories call the workflows with the inputs, secrets, and permissions that [spectus-template](https://github.com/CodyCBakerPhD/spectus-template) gives them. Renaming one, or needing another permission, breaks them all: release a new major version for that, and change the template with it
- The `data` branch is append-only, and the web page reads the `viewer` branch: raise `FORMAT` in `src/conspectus/bundle.py` when a change would break a page that is already deployed
