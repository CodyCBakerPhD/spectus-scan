# Agent instructions

- Always run `pre-commit` before committing and pushing changes
- Always bump the version in `pyproject.toml` appropriately when anything that data repositories run is changed: `src/`, the dependencies, or the `scan.yml` and `validate-config.yml` workflows. Merging the new version releases it, here and on PyPI as `con-spectus`, and only released changes reach them
- There is no changelog here: what a change enables goes into the `CHANGELOG.md` of [spectus](https://github.com/CodyCBakerPhD/spectus), with the pull request there that shows it
- PR titles should be human-readable and in the past tense; they should NOT use conventional commit style
- Use American English spelling everywhere (code, comments, and PR descriptions): "normalize" not "normalise", "color" not "colour", "behavior" not "behaviour"
- `README.md` is shown on PyPI, too, so its links have to be full addresses
- After changing a LinkML schema under `src/con_spectus/schemas/`, regenerate its JSON Schema export with `python scripts/generate_json_schemas.py`
- Data repositories call the workflows with the inputs, secrets, and permissions that [spectus-template](https://github.com/CodyCBakerPhD/spectus-template) gives them. Renaming one, or needing another permission, breaks them all: release a new major version for that, and change the template with it
- The `data` branch is append-only, and the web page reads the `viewer` branch: raise `FORMAT` in `src/con_spectus/bundle.py` when a change would break a page that is already deployed
