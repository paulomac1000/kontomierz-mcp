from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _workflow() -> dict:
    return yaml.safe_load((ROOT / ".github/workflows/publish.yml").read_text(encoding="utf-8"))


def _triggers(workflow: dict) -> dict:
    # PyYAML parses the YAML 1.1 `on` key as boolean True.
    return workflow.get("on") or workflow.get(True) or {}


def _flatten(value: object) -> str:
    if isinstance(value, str):
        return value + "\n"
    if isinstance(value, dict):
        return "".join(_flatten(item) for item in value.values())
    if isinstance(value, list):
        return "".join(_flatten(item) for item in value)
    return ""


def _job_text(name: str) -> str:
    workflow = _workflow()
    return _flatten(workflow["jobs"][name])


def test_publication_is_explicitly_tag_gated_not_automatic_on_ci() -> None:
    workflow = _workflow()
    triggers = _triggers(workflow)
    # The retired workflow_run trigger auto-published on every main CI run.
    assert "workflow_run" not in triggers
    assert triggers["push"]["tags"] == ["v*"]
    assert "workflow_dispatch" in triggers
    assert "release_ref" in triggers["workflow_dispatch"]["inputs"]


def test_privileged_publisher_never_loads_or_executes_candidate_artifact() -> None:
    publish = _job_text("publish")
    assert "actions/checkout" not in publish
    assert "kontomierz-mcp-image" not in publish
    assert "docker load" not in publish
    assert "docker run" not in publish
    assert "docker buildx build" not in publish
    assert _workflow()["jobs"]["publish"].get("environment") == "release"
    assert "skopeo copy --all --preserve-digests" in publish
    assert "--src-authfile" in publish
    assert "--dest-authfile" in publish
    assert "REF_CONFLICT" in publish
    assert "REF_UNOBSERVABLE" in publish
    assert "docker/login-action" in publish
    assert "RELEASE_TAG_STALE" in _job_text("validate")
    assert _workflow().get("concurrency", {}).get("group") == "publish-release"


def test_quarantine_stage_transfers_verified_data_without_candidate_execution() -> None:
    workflow = _workflow()
    quarantine = workflow["jobs"]["quarantine"]
    text = _flatten(quarantine)
    assert quarantine["permissions"] == {"actions": "read", "contents": "read", "packages": "write"}
    assert quarantine.get("environment") == "quarantine"
    assert "docker load" not in text
    assert "docker run" not in text
    assert "docker build" not in text
    assert "skopeo copy --all --preserve-digests" in text
    assert "ARCHIVE_IDENTITY_AMBIGUOUS" in text
    assert "REF_UNOBSERVABLE" in text
    # Fleet-sanctioned quarantine isolation contract: ghcr.io only with a
    # distinct *-quarantine namespace; the production repository is refused.
    validate = _job_text("validate")
    assert "QUARANTINE_INVALID: ghcr.io quarantine must use a distinct" in validate
    assert 'test "${QUARANTINE_REPOSITORY,,}" != "${PRODUCTION_REPOSITORY,,}"' in validate
    assert "MCP_QUARANTINE_REGISTRY" in validate


def test_read_only_verification_job_smokes_exact_quarantined_digest() -> None:
    workflow = _workflow()
    verify = workflow["jobs"]["verify-quarantine"]
    text = _flatten(verify)
    assert set(verify["permissions"]) == {"actions", "contents", "packages"}
    assert verify["permissions"]["packages"] == "read"
    assert "docker pull" in text
    assert "docker run --rm --entrypoint python" in text
    assert "org.opencontainers.image.revision" in text
    assert verify.get("needs") == ["validate", "quarantine"]
    assert workflow["jobs"]["publish"]["needs"] == ["validate", "quarantine", "verify-quarantine"]


def test_release_gate_binds_tag_to_version_and_main_ancestry() -> None:
    validate = _job_text("validate")
    assert "git merge-base --is-ancestor" in validate
    assert 'test "$release_tag" = "v$version"' in validate
    assert "RELEASE_TAG_STALE" in validate
    assert 'test "$(git rev-parse HEAD)" = "$revision"' in validate
    # production promotion requires a release tag (job-level condition)
    publish_job = _workflow()["jobs"]["publish"]
    assert "needs.validate.outputs.release_tag != ''" in str(publish_job.get("if", ""))
    publish = _flatten(publish_job)
    assert "RELEASE_TAG_STALE" in publish
    assert "releases/latest" in publish
    step_names = [str(step.get("name", "")) for step in publish_job["steps"]]
    stale_index = step_names.index("Refuse a stale release before production promotion")
    promote_index = step_names.index("Promote exact tested digest without checkout, load, build, or execution")
    assert stale_index < promote_index


def test_exact_artifact_build_binds_image_to_full_source_revision() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "printf '%s\\n' \"$SOURCE_SHA\" > dist/SOURCE_REVISION" in ci
    assert '--build-arg "EXPECTED_SOURCE_REVISION=${SOURCE_SHA}"' in ci
    assert "AS verified-artifacts" in dockerfile
    assert dockerfile.count("ARG EXPECTED_SOURCE_REVISION") == 2
    assert 'SHELL ["/bin/sh", "-c"]' in dockerfile
    assert "read -r ACTUAL_SOURCE_REVISION < /tmp/dist/SOURCE_REVISION" in dockerfile
    assert 'test "$ACTUAL_SOURCE_REVISION" = "$EXPECTED_SOURCE_REVISION"' in dockerfile
    assert "COPY --from=verified-artifacts /tmp/dist/ /tmp/dist/" in dockerfile
    assert "org.opencontainers.image.revision=$EXPECTED_SOURCE_REVISION" in dockerfile
    assert "trusted-executable-sources.lock.yaml" in ci


def test_exact_artifact_runs_canonical_probe_with_pinned_client_before_contract_capture() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "mcp_exact_candidate_probe.py" in ci
    assert "--canonical-probe" in ci
    assert "--canonical-probe-python .probe-venv/bin/python" in ci
    assert "locks/runtime-linux-x64-py312.lock" in ci
    assert "importlib.metadata.version('mcp') == '2.0.0'" in ci
    probe = (ROOT / "scripts/mcp_contract_probe.py").read_text(encoding="utf-8")
    assert "_run_canonical_exact_candidate_probe(args)" in probe
    assert probe.index("_run_canonical_exact_candidate_probe(args)") < probe.index("await _capture(args)")
