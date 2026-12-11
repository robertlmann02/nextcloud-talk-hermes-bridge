# Contributing

Preserve the MIT license, Robert Mann's existing authorship and MannIndustries
branding. Keep changes generic and avoid publishing private deployment details.

Use a dedicated branch/worktree and virtual environment. Run tests with disposable
HOME, HERMES_HOME and TMPDIR, fake Hermes executables and no provider credentials.
Never run a model/gateway or modify a real profile to make a unit test pass.

```sh
python -m compileall -q nextcloud_talk_hermes_bridge hermes_plugins
python -m unittest discover -s tests -q
python -m build
python scripts/build_appstore_package.py --allow-unsigned
```

CI covers Python 3.11–3.14, fatal lint, high-severity Bandit findings, dependency
and secret scans and build-only multi-architecture containers. A workflow file is
not evidence that its remote checks passed; report exact local commands/results
and all unavailable checks. Review findings instead of broadly suppressing scans.

Changes to boundaries need negative regressions (unauthorized actor/room, invalid
signature, queue crash recovery, interrupted tool work, output flooding, migration
failure and rollback). Preserve public entrypoints and existing feature tests.
Coordinate bridge version, pyproject, plugin manifest, Docker labels and AppAPI
metadata. Do not update historical release artifacts or forge signatures.

A PR should state scope, compatibility, backups/migration/rollback, exact executed
tests, unverified platform/live behavior and remaining risks. Source publication,
production deployment, merge, image publication and App Store release are separate
approval gates. Never force-push or restart a production service without authority.
