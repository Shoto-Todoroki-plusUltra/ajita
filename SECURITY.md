# Security

## Intended deployment

Run Ajita on loopback (`127.0.0.1`) with one API worker. The development servers are not an authenticated public service. Do not expose them directly to the internet. Treat problem data as potentially sensitive and avoid including personal information in examples or diagnostic reports.

The API rejects executable inputs and arbitrary server filesystem paths. Solver work has size, time and sampled memory limits. These protections do not provide hard operating-system isolation or guaranteed cleanup after an abrupt parent-process failure.

## Reporting a vulnerability

Do not put credentials, private datasets, exploit payloads or sensitive logs in a public issue. For a non-sensitive problem, open an issue with the affected version, platform and minimal synthetic reproduction. Redact personal paths and secrets from diagnostics.

For sensitive reports, use **Report a vulnerability** on the [repository security advisories page](https://github.com/Shoto-Todoroki-plusUltra/ajita/security/advisories) when the private reporting form is available.

[GitHub private vulnerability reporting](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository) is available for public repositories. If the form is unavailable, keep sensitive details private: do not post them in an issue or send them to an unverified address. No alternative reporting contact or response-time commitment is specified here.

## Dependency and release safety

Use the pinned dependencies and the reviewed publication inventory. Do not commit tokens, local environments or private research files. If a credential may have been disclosed, its owner should assess revocation through the provider; deleting a file from the latest Git tree does not remove historical copies.
