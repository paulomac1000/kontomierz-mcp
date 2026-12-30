---
description: Assesses the repository against the pinned ai-skills standards without equating merge status with formal provider-backed approval.
doc_id: decision.ai-skills-gap-assessment
type: decision
status: evolving
rigor: operational
owners: [repository-maintainers]
verification: Compare the exact repository revision with the repository-side authority declaration, run hosted structural CI, then complete externally anchored provider-backed acceptance.
---
# AI Skills gap assessment

## Decision

The 2.0.0 migration has been merged to `main`. Repository-owned runtime, schema, security, packaging, exact-artifact, and structural standards gates are part of the merged implementation.

Technical alignment targets the immutable `ai-skills` revision declared in `trusted-executable-sources.lock.yaml` and the `mcp-server-architect` 1.3.0 contract. The lock is the repository-side executable-provenance declaration used by structural CI: it identifies the exact authority checkout and verifier bytes that repository-owned CI is expected to execute.

Merge status does **not** imply formal L2+ or `adopted` status. A repository can modify its own lock, workflows, tests, and evidence, so provider-backed acceptance must remain anchored outside the repository being evaluated.

Provider-backed approval starts in the authority repository from a protected authority ref through `.github/workflows/consumer-acceptance-dispatch.yml`. The authority-owned dispatcher supplies the exact repository and revision and calls the same-revision local `consumer-acceptance.yml`. That workflow verifies the authority workflow identity, protected authority ref, repository trust-lock equality, provider controls, exact-revision evidence, and independent review. A direct call initiated by this repository is useful diagnostic evidence but is not provider-backed approval.

A fresh provider check after the 2.0.0 merge still reports `main` as unprotected. Formal adoption therefore remains **`provider-preflight-blocked`** until the required provider/admin controls are observable and the external acceptance path succeeds.

## Repository-side gaps closed or materially reduced

- Startup configuration is validated before dependency construction and rejects unsafe transport, credential, URL, request-size, and real-backend body-mode values.
- `upstream-contract.yaml` records observed Kontomierz method, endpoint, encoding, date, pagination, success-body, credential-placement, and identity semantics without storing credential values.
- `live-backend-test-policy.yaml` and the external-test guard require explicit mutation opt-ins, a verified exclusive disposable account, pre-clean, captured identities/baselines, bounded reconciliation, deletion verification, and failure on unconfirmed cleanup.
- One invocation kernel owns policy, bounded admission/concurrency, deadlines, readiness, error mapping, response-size enforcement, target metadata, and audit emission.
- Public MCP input schemas are closed and scalar types are strict. Unknown fields and invalid cross-type coercions are rejected before operation I/O.
- Public strings, decimals, request bodies, upstream responses, final tool results, and audit events are bounded.
- Authentication and authorization are distinct. Every application-dispatched invocation binds principal, exact capability, immutable target, explicit resource identity, and normalized-argument digest, then revalidates immediately before I/O.
- Streamable HTTP is Bearer-authenticated, loopback-only, and read-only by default. HTTP writes require explicit capability policy plus the independent operator write gate.
- Destructive access on both transports requires exact server-owned capability and resource allowlists; the global write gate alone never authorizes deletion.
- Each application-dispatched invocation emits one bounded server-side audit event without credentials, raw arguments, or protected result bodies.
- Started mutation timeouts, transport loss, malformed/oversized successful mutation responses, and other completion-uncertain failures preserve non-retryable reconciliation semantics.
- Confirmed empty-body create success does not guess identity from non-unique fields; observed budget/schedule cases return a reconciliation-required success marker.
- Public dates are ISO `YYYY-MM-DD` and budget months are `YYYY-MM`; localized upstream date conversion remains inside the adapter.
- Production metadata pins the tested MCP SDK lane to `mcp==2.2.0` (2026-12-29 dependency consolidation; the 2.0.0 pin was revoked by published pip-audit advisories).
- Principal-scoped HTTP authorization, per-principal discovery projection, caller-scoped readiness, and the RuntimeIdentity contract are implemented and regression-tested (2.1.0).
- Ambiguous-write reconciliation is documented as a supported procedure: confirmed rejection, confirmed create without a stable returned identity (`reconciliation_required`), `AMBIGUOUS_OUTCOME` for completion-uncertain failures, bounded authorized readback for independent reconciliation, and outcomes that legitimately remain UNKNOWN are distinct states; historical R9 probe evidence limits are preserved rather than relabeled.
- Exact Linux x64 wheel locks cover runtime/development Python 3.11–3.13 plus build tooling.
- Exact-artifact CI installs and tests the built wheel outside the source tree, exercises official MCP clients over stdio and authenticated Streamable HTTP, and builds the non-root revision-bound image from verified inputs.
- The MCP public-contract snapshot is captured from the same exact installed wheel that is tested, smoke-tested, bundled, and released.
- Structural standards CI validates the repository trust lock against the immutable authority checkout before executing governed validation tools.
- Release privilege is structurally separated into read-only artifact verification, unprivileged verified-data quarantine transfer (`skopeo --preserve-digests`, no candidate execution), read-only quarantine verification, and protected tag-gated production promotion that does not execute repository content.
- Publication is explicit and tag-gated (`v*` tag push or `workflow_dispatch` of a main-reachable tag/SHA) and uses the fleet-proven `local-home-devices-mcp` mechanism, including the `ghcr.io/<owner>/kontomierz-mcp-quarantine` `*-quarantine` namespace with a short-lived job-scoped `GITHUB_TOKEN` (no broad PAT).

## Remaining external or intentionally unclaimed evidence

- `main` must be protected by observable provider policy with the intended required checks and merge restrictions before provider-backed acceptance can pass.
- The required `release` environment and its reviewer/deployment protections must exist and pass the authority-owned provider preflight; repository source cannot prove those settings by itself.
- The authority repository must run its protected acceptance dispatcher for the exact repository revision under evaluation.
- Independent review must be bound to that exact immutable revision rather than inferred from repository-owned CI or historical PR comments.
- Provider-verifiable evidence that the quarantine package cannot mutate the production package (distinct immutable manifest digests; environment-gated production write); optional fine-grained read-only quarantine PAT (`MCP_QUARANTINE_READ_*`) restores per-side credential isolation.
- Provider-verifiable provenance for the original build remains separate from repository-owned checksum and promotion attestations.
- Historical 1.x public-contract evidence is incomplete because no authoritative immutable 1.0.1 release wheel is available for exact comparison.
- Real Kontomierz evidence still does not prove `client_assigned_id` uniqueness/replay semantics, post-send interrupted-create reconciliation, real 429/`Retry-After`, wallet create response-body behavior, populated transaction pagination termination, or budget-copy semantics.
- Public non-loopback hosting and multi-tenant authorization remain unsupported and are not claimed.

## Post-merge adoption condition

The 2.0.0 merge closed the repository-owned implementation migration; it did not close the external adoption process.

To advance from `provider-preflight-blocked` to a formal `adopted` decision, all of the following must refer to one exact repository revision:

1. repository-owned quality, compatibility, structural standards, exact-artifact, official-client, and security gates pass;
2. claimed real-backend behavior is supported by the authorized disposable-account evidence suite;
3. provider branch/environment/credential controls are observable and pass the trusted external preflight;
4. the protected `ai-skills` authority dispatcher launches same-revision provider-backed acceptance for the exact repository revision;
5. independent review and provider-verifiable build provenance bind to that same revision/artifact;
6. the final decision is produced by the external acceptance path rather than inferred from merge status or repository-owned CI.

Until then, describe the implementation as technically aligned with the pinned standards and repository-owned gates, but do not claim formal L2+ adoption.

## Authority divergence assessment (2026-12-29)

The pinned authority is `ai-skills` `b83a3f7357efe223e4087860103e49704055025d`
(`mcp-server-architect` 1.3.0 contract). The observed authority `main` at
`4e13b0fa95a3511a14a991374769bca6e1b2a03a` (`mcp-server-architect` 3.38.0) has materially
diverged. This candidate ran the 4e13b0fa inspector, planner, AGENTS/actions/consumer-trust
auditors, and contract validators against itself:

- the inspector and planner pass with `unknowns: []` and an exact `mcp==2.2.0` SDK claim;
- the AGENTS/actions audits pass after making workflow shell steps statically attributable
  (no `case`/`for`/dynamic-checkout constructs) and naming the authority step `authority`;
- the enriched `upstream-contract.yaml` (per-mutation `mutation_outcome` completion/identity/
  representation/reconciliation fields) and `live-backend-test-policy.yaml`
  (`target_identity` proof, pre-clean ordering, cleanup strategies) satisfy the new schemas.

The upgrade is **not adoptable for this revision**: the 4e13b0fa canonical exact-candidate
probe (`tools/mcp_exact_candidate_probe.py`) emits a bare-hex `schema_snapshot_digest`, while
its own validator (`exact_candidate_acceptance.py`) requires the `sha256:` prefix, so no
artifact — including an unmodified baseline — can complete the canonical capture chain at
that revision. The defect is undetected upstream because the acceptance test only exercises
the validator with a prefixed fixture. Replacing the executable trust lock with a revision
whose canonical probe rejects every candidate would break the exact-artifact gate for this
and all future revisions, so the pinned authority is retained and this divergence is
recorded here as the blocking upstream evidence. Re-evaluation requires an upstream release
whose probe and validator agree.
