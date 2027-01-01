# Verification and reproducibility

Tests and fixtures are self-contained technical material. The accounting baseline is
explicitly synthetic and regenerated without processes,SDKs or sampling by
tests/helpers/make_accounting_fixture.py. It is not a historical execution record.

The protected selection uses three denial plugins and preserves six deferred
sampler/default-worker test identities. Run it only in a compatible existing
optional-dependency environment:

```sh
PYTHONPATH=src:tests python -m pytest -q -p mapping_only_policy -p b1_no_shots_policy -p genuine_dispatch_policy
python -m ruff check src tests scripts
python -m ruff format --check src tests scripts
python scripts/export_openapi.py --check
npm --prefix frontend run types:check
npm --prefix frontend test
npm --prefix frontend run build
```

The plugins block actual sampler/optimizer-default-worker paths; tests that inject
deterministic nonquantum boundaries are labelled accordingly. Mathematical/Ising
tests may use SDK representation types but do not execute a sampler. Do not run
deferred real-execution tests without deliberate local authorization and reviewed limits.

Coverage includes original TSP/timetable validators,exact finite QUBO/Ising mappings,
classical APIs,Origin/Host/body/schema/admission/default-denial,receipt ordering,
malformed/contradictory/partial evidence,one-use controls,projection and finalization,
component behavior and classical/network-intercepted synthetic browser scenarios.
No synthetic result is a genuine simulator measurement. Do not pool seeded smoke
observations as independent statistical trials.

SOURCE_MANIFEST.json hashes the reviewed source tree, excluding itself to avoid a
self-reference. Its candidate_id hashes the versioned canonical manifest without
that field. It includes the publication allowlist; the runtime separately binds built
frontend assets and installed dependency/lock metadata. It does not use ancestor Git
discovery. Added unapproved source files or changed bytes fail closed.

The public exporter uses exact publication-files.json membership, validates safe paths
and confidential markers, and adds only its generated ARCHIVE_MANIFEST.json. Test archive
CRC,member inventory and SHA-256. The general review archive utility is not a privacy
filter for public releases. Installation verification and local test results do not
constitute remote CI success or production security acceptance.

## Browser regressions

The default Playwright configuration uses a dedicated classical-only test server,
with quantum import/dispatch denial and explicitly intercepted synthetic responses.
It excludes the four genuine/default-worker browser flows; they are not passed tests.
From the source root set `PYTHONPATH=src:tests`, `QWS_PYTHON` to the pinned Python
executable and `QWS_EVIDENCE_DIR` to an existing private output directory; export
those values before running `npm run e2e` in frontend. Set `QWS_BROWSER_EXECUTABLE`
when using an already installed supported Chromium. No browser download is implied.
Build frontend assets before running backend and browser checks. Do not build into
the same tree concurrently with tests that own temporary synthetic static assets.
Backend-only connected tests use clearly labelled synthetic static HTML if no build
exists; those tests do not establish a rendered-UI observation.
