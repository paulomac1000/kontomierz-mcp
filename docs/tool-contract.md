---
description: Defines public tool inputs, outputs, safety metadata, errors, retries, dates, money, and pagination.
doc_id: contract.kontomierz-tools
type: contract
status: evolving
rigor: normative
owners: [repository-maintainers]
verification: Run the manifest, operation, kernel, client, security, and MCP SDK contract tests.
---
# Kontomierz tool contract

## Inputs

Stable positive numeric IDs returned by list tools are accepted by detail and mutation tools. Optional IDs are either omitted/`None` or strictly positive integers; explicit `0` is invalid unless a parameter documents its own zero sentinel (`per_page=0` is the current exception). Money is a finite decimal string plus a three-letter currency. Before normalization, decimal inputs are bounded to 64 UTF-8 bytes; after parsing, they are limited to at most 20 coefficient/integer digits and 8 decimal places so exponent notation cannot expand into an unbounded string. Wallet balances may be zero or negative because the upstream contract has not established a positive-only restriction. Public dates accept only `YYYY-MM-DD`; months accept only `YYYY-MM`. Legacy `DD-MM-YYYY` values are rejected at the public operation boundary and are produced only internally for the localized upstream contract.

Public scalar types are strict at the official MCP boundary. Numeric strings are not accepted for integer parameters, integers/strings are not accepted for booleans, and non-strings are not accepted for string parameters. Tool input schemas advertise `additionalProperties: false`; undeclared arguments are rejected before SDK argument normalization can silently drop them. The same domain validators remain defensive when operations are invoked directly in tests or embedded code.

Every public text or decimal-string input is bounded by a UTF-8 byte budget before it is copied into an upstream request. Current operation-level budgets include 64 bytes for decimal strings, 128 bytes for `client_assigned_id` and tag-name filters, 256 bytes for free-text search and wallet labels, and 512 bytes for schedule descriptions, transaction names, and tag strings. Dates, months, directions, chart kinds, and schedule-group values have narrower fixed-format bounds. These are application-enforced bounds; a client cannot bypass them by sending multibyte Unicode values whose character count is small but encoded byte size is large.

For update tools, `None` means not provided. An empty string is an explicit request to clear a text field where the upstream accepts it. Optional create fields use the same distinction: only the documented empty-string sentinel means “omit”; falsey values of another JSON type are validation errors rather than silently omitted fields.

## Outputs

Successful tools return structured content with `data` and `_meta`. Metadata contains a request ID, duration, tool version, target scope, opaque `target_ref`, and authenticated transport class. `target_ref` is stable for the configured authorization target without exposing the internal credential-derived target identity. Empty lists are successful results. Principal identifiers, exact resource authorization, and authorization-policy internals are intentionally not echoed in tool output; the detailed decision is retained only in the server audit event.

Each governed manifest declares `max_response_bytes`; the current default is 1 MiB and the kernel measures the final UTF-8 JSON document, including `_meta`, before returning it. Oversized read results fail closed with a bounded error and a narrowing/pagination suggestion. If a write has already completed but its returned representation is oversized, the kernel does not convert that completed mutation into a retry-provoking failure; it replaces the data with a small `completed`/`response_omitted`/`reconciliation_required` marker.

When Kontomierz confirms a create with an empty body and therefore supplies no stable identity, the adapter does **not** guess a resource ID from non-unique descriptions, categories, or other attributes. Budget and schedule creates return a success marker with `reconciliation_required: true`; a money-transaction create with an empty success body is treated as completion-uncertain and raises the non-retryable ambiguous write outcome, which the invocation kernel exposes as `AMBIGUOUS_OUTCOME`. In both cases callers must reconcile state with the corresponding list tool before any dependent mutation or retry.

The upstream adapter separately caps any decoded Kontomierz response body at 4 MiB while streaming it. It rejects an oversized declared `Content-Length` or a streamed body that crosses the limit before JSON decoding. If this happens after a successful mutation response begins, the write remains classified as potentially completed and is normalized to the normal ambiguous-outcome path.

## Errors

Application-dispatched tool failures return an explicit MCP `CallToolResult` with `is_error=true`, controlled text JSON, and `structured_content.error`. The error contains `code`, `message`, `retryable`, and optional `suggestion` or bounded details. Raw MCP schema/type failures may be rejected by the pinned SDK before application dispatch; undeclared arguments are rejected by the server's pre-dispatch governed-input middleware with the same application-owned structured error shape. SDK-added exception prefixes are not part of the application error contract.

## Safety, authorization, and retry

Each tool has one complete governed manifest containing risk, side effects, confidentiality, idempotency mechanism, retry conditions, concurrency scope, confirmation requirement, determinism, latency, cost, impact, reversibility, target binding, active state, and maximum response bytes. Authentication alone never grants tool access. The application policy binds a principal to the exact capability ID, capability class, immutable configured target, resolved resource identity, and normalized-argument digest, then revalidates that binding immediately before I/O.

Existing resource mutations bind stable identities such as `wallet:123`, `transaction:456`, `budget:789`, and `schedule:321`. Create operations use bounded `*:new` identities; `create_transaction` additionally binds a SHA-256-derived correlation identity when `client_assigned_id` is present. List and aggregate tools authorize explicit collection/namespace resources rather than relying on the argument digest as a substitute for resource identity.

Stdio destructive operations require both `MCP_STDIO_ALLOWED_DESTRUCTIVE_CAPABILITIES` and `MCP_STDIO_ALLOWED_DESTRUCTIVE_RESOURCES`; the global write gate alone is insufficient. HTTP principals are authorized for `read` by default. `write` and `destructive` are separate opt-in capability classes controlled by `MCP_HTTP_ALLOWED_CAPABILITIES`. HTTP destructive operations require an additional narrow capability ID allowlist and exact resource allowlist; enabling the broad `destructive` class without both lists is invalid configuration. Mutations on either transport additionally require the independent operator gate. `concurrent_safe=false` is enforced per target. `automatic_retry=false` for every tool because the runtime has no retry loop.

`requires_confirmation` is currently false for every mutation because no independent approval authority exists. This is intentional: the server does not claim a control it cannot verify. The kernel fails closed if a future manifest sets it true before a trusted approval-record verifier is installed.

A transient read error may be marked retryable for a caller-controlled retry. A write rejected before admission has not started. A started write with an ambiguous dependency outcome returns `AMBIGUOUS_OUTCOME`, `retryable=false`, and a reconciliation suggestion. If the invocation itself is cancelled after a mutation operation has started, cancellation still propagates, but the server-side audit event marks the outcome ambiguous so operators do not mistake cancellation for proof that the mutation did not happen.

## Transport identity and HTTP policy

Stdio uses a process-derived local principal. Streamable HTTP requires server-owned Bearer credentials: either the single-principal mapping (`MCP_HTTP_AUTH_TOKEN` + `MCP_HTTP_PRINCIPAL` + one capability policy) or the shared multi-principal mapping (`MCP_HTTP_PRINCIPALS`), which binds each principal to an immutable token, capability-class policy, and exact destructive allowlists. The modes cannot be mixed. Credentials are bounded visible ASCII and are validated without silently trimming process-environment credentials. Authentication occurs before MCP handling and before any readiness request that may trigger dependency network I/O. `/health/live` is the only public HTTP route and performs no dependency call. Neither the write gate, principal, capability allowlist, destructive resource allowlist, target identity, nor any future approval record may be supplied as a tool argument.

`tools/list` over Streamable HTTP is projected per authenticated principal: a caller discovers only the capabilities its policy can invoke, matching `describe_kontomierz_capabilities`. This is defense in depth; invocation authorization is independently enforced before every backend I/O, and denial responses are unchanged. Readiness (`/health/ready`) returns a caller-scoped document — status, per-dimension readiness, granted capabilities, dependency state, and the RuntimeIdentity — never another principal's policy; its caches are isolated per effective policy. Readiness performs no mutations.

Every authenticated boundary reports a RuntimeIdentity: stable runtime id, OCI source revision, artifact digest, application/core version, effective settings digest, instance generation, and start time. `KONTOMIERZ_SOURCE_REVISION`, `KONTOMIERZ_OCI_SOURCE_REVISION`, `KONTOMIERZ_ARTIFACT_DIGEST`, and `KONTOMIERZ_IMAGE_DIGEST` are fail-closed operator-declared deployment inputs; `image_digest` is `not-observed` unless the deployment supplies it, because a running image cannot know its own external registry digest without a qualified provenance mechanism. Consumers pin and verify the delivered artifact through the exact-artifact release bundle, not through server self-reporting.

Streamable HTTP is stateless and loopback-only. The application intentionally supplies Host and Origin allowlists to the official SDK and bounds the request body with `MCP_HTTP_MAX_REQUEST_BODY_BYTES`. Missing, duplicate, malformed, oversized, or incorrect Bearer credentials fail before tool dispatch. Invalid Host, cross-origin Origin, oversized bodies, and unauthenticated `/health/ready` requests are also rejected before operation/dependency I/O.

Because the legacy Kontomierz API requires `api_key` in the query string, application logging explicitly keeps `httpx` and `httpcore` below request-level INFO/DEBUG diagnostics even when `LOG_LEVEL=DEBUG`. This prevents dependency request logs from exposing the credential-bearing URL.

## Audit contract

Each application-dispatched invocation creates exactly one bounded structured server-side audit event. It contains request ID, principal, transport, exact capability, target identity, resource identity, argument digest, authorization decision, operator-gate decision, dependency state, result category, duration, and cancellation/saturation/ambiguous flags. Credentials, raw arguments, protected result bodies, and raw upstream bodies are excluded. Protocol/schema failures that the official SDK or governed-input middleware rejects before application dispatch do not enter the invocation kernel and therefore do not claim this application audit record. Free-form string fields are capped to 256 UTF-8 bytes (oversized values are replaced by a SHA-256 digest), categorical fields are validated against closed sets, and the serialized event has a hard 8 KiB ceiling.

The audit logger owns an INFO-capable handler and does not inherit the ordinary application `LOG_LEVEL`, so `LOG_LEVEL=WARNING` or stricter does not suppress invocation audit records. Audit emission is result-preserving fail-open: a logger failure after operation I/O must not transform a completed mutation into an application error that could trigger a dangerous retry. A bounded stderr failure signal is attempted when audit emission itself raises.

## Ambiguous-write reconciliation

The server never repeats a mutation whose completion is unknown. Callers and operators reconcile the exact target and resource state with bounded authorized reads before any dependent mutation or retry. The supported outcome classes are distinct:

1. **Confirmed rejection** — the upstream refused the mutation before any effect (for example a fictitious account or schema-invalid resource). The error carries its deterministic code; no reconciliation is required beyond reading the error.
2. **Confirmed successful create without a stable returned identity** — upstream confirmed `201` with an empty body (budget and schedule creates). The result is a success marker with `reconciliation_required: true`; the caller must locate the created resource with the corresponding list tool (using the submitted unique `client_assigned_id` or the submitted description/month as a bounded search hint) before any dependent mutation. This is not an ambiguous outcome.
3. **`AMBIGUOUS_OUTCOME`** — a started write whose completion could not be established: deadline expiry after operation start, transport loss, malformed or oversized successful mutation response, or ambiguous upstream failure. The result is non-retryable with a reconciliation suggestion; the audit event marks the outcome ambiguous.
4. **Independently reconciled success** — a bounded authorized readback (detail/list of the exact resource identity or correlation marker) proves the intended effect exists. Dependent work may proceed.
5. **Independently reconciled absence** — the readback proves the effect did not occur; the original operation may then be deliberately retried as a new, explicitly authorized attempt.
6. **UNKNOWN** — when the reconciliation readback itself cannot establish state (for example repeated upstream unavailability or the resource identity is not resolvable), the outcome remains UNKNOWN: the operator must resolve it through bounded authorized means; no automatic or model-initiated retry is permitted.

The historical R9 integration probe (a `create_schedule` attempt against a fictitious account during issue #15 investigation) remains classified as UNKNOWN-outcome evidence with containment applied; it is not retroactively relabeled successful.

## Pagination

The upstream has not provided a reliable total or continuation token. Results expose `items_in_page`, `may_have_more`, and `next_page_hint`. A full page is only a hint and never a claim that a next page exists.

## Versioning and compatibility

These breaking changes were released as `2.0.0` because that revision removes legacy SSE and the REST bridge, changes public date, response metadata, pagination, and update semantics, switches the HTTP adapter to native async I/O, and strengthens destructive authorization. The 1.x contract is not claimed to remain compatible.

Version `2.1.0` keeps every tool input schema, the stdio catalog, and the invocation error contract unchanged. It adds principal-scoped HTTP authorization, per-principal discovery projection, the caller-scoped readiness document, and the RuntimeIdentity document, and pins the tested SDK lane to `mcp==2.2.0`. The observable HTTP changes are intentional hardening for shared deployments and are documented above.
