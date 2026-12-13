# Contributing

MannIndustries develops and maintains Nextcloud Talk Hermes Bridge, an independent
self-hosted AI integration between Nextcloud Talk and Hermes Agent. Preserve the MIT license, Robert Mann's copyright and authorship,
and legitimate contributor credits. No affiliation with or endorsement by
Nextcloud or Nous Research is implied. Participation follows our
[Code of Conduct](CODE_OF_CONDUCT.md).

## Documentation and presentation

Follow the permanent [documentation and branding standards](docs/documentation-style-guide.md).
Preserve the approved product introduction, MannIndustries branding, slogans, and
user-focused tone. Update the relevant existing documentation when adding features;
do not append repetitive engineering commentary to the README. Claims must identify
the verified execution path and distinguish isolated tests from live acceptance.
Run `python scripts/check_documentation.py` before submitting changes.

## Discuss a change

Use [GitHub Issues](https://github.com/robertlmann02/nextcloud-talk-hermes-bridge/issues)
for bugs, feature proposals, and configuration questions. Search existing issues
first and describe the user problem, expected behavior, and compatibility impact.
For vulnerabilities, follow [SECURITY.md](SECURITY.md), not a public bug report.

Never include credentials, signing keys, private URLs, room tokens, conversations,
state databases, or unredacted logs in issues, pull requests, fixtures, or commits.
Use synthetic examples such as `example-user`, `nextcloud.example.com`, and
`example-room-token`. Review screenshots and attachments as carefully as text.

## Develop and test safely

Use an isolated development checkout or worktree and virtual environment. Tests must
use disposable `HOME`, `HERMES_HOME`, and `TMPDIR`, fake Hermes executables, and no
provider credentials. Do not run a real model/gateway, access production data, or
modify an operator profile to make a unit test pass. Install development tools in
the isolated environment, not a production runtime.

```sh
python -m compileall -q nextcloud_talk_hermes_bridge hermes_plugins
python -m unittest discover -s tests -q
python -m build
python scripts/build_appstore_package.py --allow-unsigned
```

The unsigned App Store build omits `appinfo/signature.json`. It is for local
verification and cannot stand in for a signed distribution. See
[App Store packaging](EXAPP_SUBMISSION.md) for release gates.

CI defines Python 3.11–3.14, fatal lint, high-severity Bandit findings, dependency
and secret scans, and build-only multi-architecture containers. Workflow files
are not proof of a passing remote run. State exactly which checks ran and which
were unavailable; review findings rather than broadly suppressing scans.

See the [developer guide](docs/developer-guide.md) for implementation details and
integration boundaries.

## Scope and review

Keep changes focused, document behavior changes, and add regressions for affected
boundaries. Admission, signatures, approvals, queue recovery, interrupted work,
output limits, migration failure, and rollback need negative tests. Preserve
public entrypoints and feature coverage. Never present the separate SDK callback
modules or artifact helpers as wired into the public CLI execution path unless
that integration is implemented and tested.

A pull request should explain user impact, compatibility, migration and rollback,
exact tests/results, and unverified platform or live behavior. Keep version fields
coordinated only when a version change is intended. Do not forge signatures or
replace historical published artifacts. Source publication, production deployment,
image publication, and App Store submission are separate authorization gates.
Never force-push or restart production services without explicit authorization.
