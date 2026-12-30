---
description: Defines production verification, release evidence, external provider controls, and operator handoff for the merged baseline and the 2.1.0 shared-deployment candidate.
doc_id: guide.kontomierz-production-readiness
type: guide
status: evolving
rigor: operational
owners: [repository-maintainers]
verification: Run repository-owned gates on the exact source revision, then complete authority-owned provider-backed ai-skills acceptance and independent review for that same revision.
---
# Production readiness handoff

## Current baseline

Version 2.0.0 is merged to `main`. The merged implementation includes the repository-owned runtime, schema, authorization, audit, bounded-I/O, dependency-lock, packaging, official MCP transport, exact-artifact, and structural standards controls described in this repository.

The runtime fails closed by default:

- stdio is the default transport;
- Streamable HTTP is Bearer-authenticated and loopback-only;
- HTTP authorization is read-only by default;
- writes require the independent `ENABLE_WRITE_OPERATIONS` operator gate;
- destructive calls require exact capability/resource allowlists;
- public schemas reject undeclared properties and invalid scalar coercions;
- model-controlled inputs, HTTP bodies, upstream bodies, final results, and audit events are bounded;
- authenticated readiness performs only bounded dependency work;
- completion-uncertain mutations are non-retryable and require reconciliation;
- application-dispatched invocations are audited without credentials, raw arguments, or protected result bodies;
- production metadata pins `mcp==2.2.0` and the exact-artifact path uses hash-locked dependency graphs rebuilt on 2026-12-29 after pip-audit advisories revoked the 2.0.0 lane.

Repository-owned green CI is necessary but is not equivalent to provider-backed adoption. The remaining external controls are described below.

## Normal repository gate

Use an isolated Linux x64 Python 3.11, 3.12, or 3.13 environment with the matching committed exact-wheel lock:

```bash
python3 -m venv .venv
. .venv/bin/activate

PYTAG="$(python -c 'import sys; print(f"py{sys.version_info.major}{sys.version_info.minor}")')"
python -m pip install --no-deps --only-binary=:all: --require-hashes -r "requirements/dev-linux-x64-${PYTAG}.lock"
python -m pip install --no-deps --only-binary=:all: --require-hashes -r requirements/build-linux-x64.lock
python -m pip install --no-deps --no-build-isolation -e .
python -m pip check

python -m ruff check .
python -m ruff format --check .
python -m mypy src/kontomierz_mcp
python -m bandit -q -r src/kontomierz_mcp
python -m pip_audit
python -m pytest --cov=kontomierz_mcp --cov-branch --cov-report=term-missing --cov-report=xml
python scripts/mock_smoke.py
```

Plain `pytest` excludes the `external` evidence suite. Hosted CI runs the locked graph across Python 3.11, 3.12, and 3.13.

## Exact artifact and Docker parity

The exact-artifact lane uses Python 3.12. It builds one application wheel with `SOURCE_DATE_EPOCH` bound to the source commit timestamp, materializes the locked runtime wheelhouse, and then treats that materialized artifact set as the release input.

The lane then:

1. installs the exact wheel outside the source tree;
2. runs the normal test suite against that installed artifact;
3. runs official MCP client smoke over stdio and authenticated Streamable HTTP;
4. captures the public MCP contract from the same installed wheel;
5. writes `SOURCE_REVISION` and checksum manifests;
6. builds the non-root Docker image from those verified `dist/` inputs;
7. verifies the OCI `org.opencontainers.image.revision` label;
8. smoke-tests the exact image;
9. closes the release bundle with checksum metadata.

The Dockerfile does not rebuild application source.

To reproduce the repository-owned exact lane locally from a clean checkout, use Python 3.12 and an `ai-skills` checkout whose repository/revision matches `trusted-executable-sources.lock.yaml`:

```bash
python scripts/local_exact_gate.py --ai-skills-root ../ai-skills
```

The helper intentionally does not claim provider-backed adoption evidence.

## Live Kontomierz evidence gate

Run destructive external tests only against an explicitly accepted **exclusive disposable account**. Never run them against an ordinary personal account.

The live suite requires all mutation safety controls, including the expected disposable wallet identity:

```bash
KONTOMIERZ_EXTERNAL_TESTS=1 \
KONTOMIERZ_ALLOW_REAL_MUTATIONS=1 \
KONTOMIERZ_EXCLUSIVE_DISPOSABLE_ACCOUNT=1 \
KONTOMIERZ_DISPOSABLE_WALLET_ID=123 \
python -m pytest -o addopts='' -m external -q tests/external/test_real_kontomierz_contract.py
```

Before mutation or cleanup, the guard verifies the expected wallet against the authenticated `user_accounts.json` response. The suite pre-cleans only the controlled namespace, captures relevant baselines, uses bounded reconciliation, and verifies post-test cleanup. A cleanup result that cannot be confirmed fails the run rather than being ignored.

Implemented live evidence covers the currently recorded read shapes, form-encoded transaction/budget/schedule writes, schedule paid/unpaid transitions, schedule pagination behavior, withdrawal normalization, credential rejection/success, upstream `DD-MM-YYYY` behavior, and rejection of the obsolete JSON write mode.

Unclaimed real-system behavior includes `client_assigned_id` uniqueness/replay semantics, interrupted-create reconciliation after a post-send failure, real 429/`Retry-After`, wallet create response-body behavior, populated transaction pagination termination, and budget-copy semantics.

## Structural standards versus provider-backed adoption

`trusted-executable-sources.lock.yaml` is the repository-side executable-provenance declaration. Repository-owned CI can resolve its immutable `ai-skills` revision, verify recorded hashes, and run structural standards checks from that authority checkout. This proves which verifier bytes were used; it does not prove that the repository independently approved itself.

Provider-backed adoption must begin in the authority repository from a protected authority ref through `.github/workflows/consumer-acceptance-dispatch.yml`. The authority-owned dispatcher supplies the exact repository and source revision and calls the same-revision local `consumer-acceptance.yml`.

The external acceptance path is responsible for verifying:

- authority workflow repository/ref/SHA identity;
- protected authority ref;
- equality between externally supplied authority coordinates and this repository's trust declaration;
- provider controls on this repository;
- exact-source evidence;
- independent review;
- provider-backed build/release provenance required by the selected adoption level.

A reusable-workflow call initiated by this repository remains diagnostic rather than authoritative.

A fresh provider check after the 2.0.0 merge still reports `main` as unprotected. Formal adoption therefore remains **`provider-preflight-blocked`** until the required provider settings are established and the authority-owned preflight succeeds.

## Release trust boundary

Publication is explicit and tag-gated: pushing a `v*` tag (or dispatching `release_ref` = the tag or a full main-reachable SHA for rehearsal) starts `Publish tested image`. The retired automatic `workflow_run` trigger no longer publishes on every main CI run. The design follows the fleet-sanctioned mechanism proven in `local-home-devices-mcp` (short-lived job `GITHUB_TOKEN` for the transfer stage, separate read-only verification, protected registry-to-registry promotion that never executes candidate bytes).

1. **validate** is read-only. It resolves the immutable release identity from the `v*` tag or full SHA, proves `main` ancestry (`git merge-base --is-ancestor`), requires the tag to equal `v<pyproject version>`, refuses a stale re-publication that would regress the `latest` alias (`RELEASE_TAG_STALE`), renders `CHANGELOG.md` release notes as integrity-checked data, locates the successful CI `push` run for that exact revision, downloads the closed `release-bundle-<revision>` artifact, verifies `SHA256SUMS`, `RELEASE_SHA256SUMS`, `SOURCE_REVISION`, `IMAGE_METADATA.json` (source + wheel digest), computes the image archive content digest, and validates the quarantine coordinates.
2. **quarantine** (`environment: quarantine`, short-lived job `GITHUB_TOKEN` with `packages: write`) transfers the exact tested OCI archive as verified DATA with `skopeo copy --all --preserve-digests` into the isolated `ghcr.io/<owner>/kontomierz-mcp-quarantine` namespace (`*-quarantine`, never the production repository). It refuses non-single-image or ambiguous archives, classifies the remote reference with a strict reference-bound three-state check (present / confirmed absent / unobservable), and verifies the pushed manifest and config fingerprints. No candidate checkout, build, `docker load`, or execution occurs in this job.
3. **verify-quarantine** (`packages: read` only) pulls the exact quarantined digest, verifies the `org.opencontainers.image.revision` label, and smoke-tests the pulled image (non-root, `kontomierz_mcp.__version__`) under read-only authority.
4. **publish** (`environment: release`, gated on a `v*` release tag) uses per-side authfiles, promotes the exact digest to immutable `sha-<revision>` and `<version>` tags with conflict/absence classification, moves the governed `latest` alias only after the immutable tags are verified, verifies registry readback, emits a registry-pushed promotion attestation, creates/verifies the GitHub Release bound to source revision + image digest + notes digest, and uploads promotion evidence. It never checks out repository code or executes candidate bytes.

### Identity layers (do not conflate)

Pre-release evidence for the `5af33e3` candidate bundle (the `v2.1.0` tag targets the integrated main tip, which carries this release-tooling change; record the published release digests after publication):

| Layer | Value for the `5af33e3` candidate |
|---|---|
| CI archive digest (`kontomierz-mcp-image.tar.gz`) | `sha256:ea20b7b7…` |
| OCI image manifest digest (index entry) | `sha256:28d5f573…` |
| OCI image config blob digest (CI `IMAGE_METADATA.image_id`) | `sha256:542ed888…` |
| Wheel digest | `sha256:a1be69ae…` |
| Registry manifest digest after promotion | equals the OCI manifest digest preserved by `--preserve-digests` |

`docker load` on Docker 29 re-encodes the config (observed image ID equals the OCI manifest digest on both independent hosts); the published identity is the registry manifest digest of the exact archive, not the local load ID.

### Policy amendment scope (operator-authorized, 2026-12-30)

The previous Kontomierz release policy required a `release` environment with required reviewers + self-review prevention and `protected_branches: true`, plus a non-GHCR quarantine registry. Provider state showed `main` unprotected (no rulesets), no `release` environment, and no external quarantine registry/credentials available; the workflow therefore failed closed before any transfer. The operator explicitly requested recovery of the publication blockers and reuse of the fleet-proven `local-home-devices-mcp` mechanism. The adopted equivalent trust boundaries are:

- environments `quarantine` and `release` exist with a GitHub `branch_policy` protection rule restricted by explicit custom deployment-branch policies to `main` and `v*` tags;
- the release gate is the immutable `v*` tag bound to the pyproject version + `main` ancestry + stale-tag refusal (the same gate proven by the fleet reference);
- quarantine identity is the distinct `ghcr.io/<owner>/kontomierz-mcp-quarantine` namespace; the transfer uses only the short-lived job-scoped `GITHUB_TOKEN` (no broad PAT is introduced); optional secrets `MCP_QUARANTINE_READ_USERNAME`/`MCP_QUARANTINE_READ_TOKEN` restore fully separate per-side read credentials when an operator provisions a fine-grained read-only PAT, without workflow change.

No existing immutable release may be replaced with different content: `sha-*` and `<version>` refs are created only when absent, and any conflicting existing digest fails closed.

## Administrator handoff

Before provider-backed acceptance can move beyond `provider-preflight-blocked`, administrators must make the required provider state observable and acceptable:

- protect the default branch `main` with the intended required checks and merge policy (still open; `main` is currently unprotected);
- the `quarantine` and `release` environments are provisioned with `branch_policy` deployment rules limited to `main` and `v*` tags, and repository variables `MCP_QUARANTINE_REGISTRY=ghcr.io`, `MCP_QUARANTINE_REPOSITORY=paulomac1000/kontomierz-mcp-quarantine`;
- optional: provision fine-grained read-only quarantine credentials (`MCP_QUARANTINE_READ_USERNAME`/`MCP_QUARANTINE_READ_TOKEN`) to restore per-side credential isolation;
- execute the protected publication from an exact integrated-main CI artifact (see the release handoff);
- provide provider-verifiable evidence that the quarantine package cannot mutate the production package: production writes are gated by the `release` environment and branch policy, and promotion preserves the exact manifest digest (production `sha-<revision>` digest equals the verified quarantined digest — equality proves no substitution; distinct package identities plus environment gating prove separate write authority);
- launch `paulomac1000/ai-skills/.github/workflows/consumer-acceptance-dispatch.yml` from the intended protected authority revision for the exact repository revision being evaluated;
- obtain independent review and provider-backed build provenance bound to that same immutable source/artifact identity.

Repository source cannot manufacture these administrative facts.

## Definition of done

Repository implementation readiness and formal adoption are separate states.

The repository may claim formal L2+/`adopted` completion only when all of the following are true for one exact immutable source revision:

1. hash-locked quality and compatibility gates pass;
2. structural standards and exact-artifact gates pass;
3. all claimed live Kontomierz behavior is backed by authorized disposable-account evidence;
4. branch/environment/credential provider controls are observable and pass the external preflight;
5. the protected authority dispatcher runs same-revision acceptance for the intended immutable `ai-skills` authority SHA and repository source revision;
6. independent review is bound to that exact revision;
7. provider-backed build provenance matches the same artifact identity;
8. documentation and manifests claim no stronger guarantee than the evidence supports.

Until those conditions are met, describe the merged 2.0.0 implementation as repository-tested and structurally aligned with the pinned standards, not as formally adopted.
