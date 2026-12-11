# Security

## Intended deployment

Run Ajita on loopback (`127.0.0.1`) with one API worker. The development servers are not an authenticated public service. Do not expose them directly to the internet. Treat problem data as potentially sensitive and avoid including personal information in examples or diagnostic reports.

The API rejects executable inputs and arbitrary server filesystem paths. Solver work has size, time and sampled memory limits. These protections do not provide hard operating-system isolation or guaranteed cleanup after an abrupt parent-process failure.

## Reporting a vulnerability

Do not put credentials, private datasets, exploit payloads or sensitive logs in a public issue. For a non-sensitive problem, open an issue with the affected version, platform and minimal synthetic reproduction. Redact personal paths and secrets from diagnostics.

GitHub private vulnerability reporting is the intended channel for sensitive reports. It is not currently verified as enabled for this repository. Before public release, the maintainer must enable it and verify that **Security → Report a vulnerability** is available. Once verified, use that private form rather than a public issue.

While the repository is private or the form is unavailable, do not submit sensitive details through a public issue or an unverified address. No alternative private contact or response-time commitment is specified. Enabling and verifying this channel is a mandatory action before public release.

## Dependency and release safety

Use the pinned dependencies and the reviewed publication inventory. Do not commit tokens, local environments or private research files. If a credential may have been disclosed, its owner should assess revocation through the provider; deleting a file from the latest Git tree does not remove historical copies.
