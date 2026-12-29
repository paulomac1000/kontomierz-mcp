"""Validated, immutable process configuration."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_DEFAULT_API_BASE_URL = "https://secure.kontomierz.pl/k4"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_MAX_HTTP_CREDENTIAL_BYTES = 512
_MAX_HTTP_REQUEST_BODY_BYTES = 4 * 1024 * 1024
_HTTP_CAPABILITY_CLASSES = frozenset({"read", "write", "destructive"})
_DESTRUCTIVE_RESOURCE_PREFIX = {
    "destroy_wallet": "wallet:",
    "delete_transaction": "transaction:",
    "delete_budget": "budget:",
    "delete_schedule": "schedule:",
}
_DESTRUCTIVE_CAPABILITIES = frozenset(_DESTRUCTIVE_RESOURCE_PREFIX)
_DESTRUCTIVE_RESOURCE = re.compile(r"^(?:wallet|transaction|budget|schedule):[1-9][0-9]*$")
_CAPABILITY_ID = re.compile(r"^[a-z][a-z0-9_]{0,127}$")
_FULL_SHA256 = re.compile(r"^sha256:[0-9a-f]{64}$")
_FULL_SHA1 = re.compile(r"^[0-9a-f]{40}$")
_MAX_HTTP_PRINCIPALS = 16
_MAX_HTTP_PRINCIPALS_ENV_BYTES = 64 * 1024


class ConfigurationError(ValueError):
    """Configuration is missing, malformed, or unsafe."""


def load_env_file(path: Path, environ: dict[str, str] | None = None) -> None:
    """Load a small dotenv file without overriding explicit environment values."""
    target = os.environ if environ is None else environ
    if not path.is_file():
        return
    for number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ConfigurationError(f"{path}:{number}: expected KEY=VALUE")
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or any(character.isspace() for character in key):
            raise ConfigurationError(f"{path}:{number}: invalid environment key")
        parsed_value = value.strip()
        if len(parsed_value) >= 2 and parsed_value[0] == parsed_value[-1] and parsed_value[0] in {'"', "'"}:
            parsed_value = parsed_value[1:-1]
        target.setdefault(key, parsed_value)


def _bool(env: Mapping[str, str], name: str, default: bool = False) -> bool:
    raw = env.get(name)
    return default if raw is None else raw.strip().lower() in _TRUE_VALUES


def _positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer") from exc
    if value <= 0:
        raise ConfigurationError(f"{name} must be positive")
    return value


def _http_capabilities(env: Mapping[str, str]) -> tuple[str, ...]:
    raw = env.get("MCP_HTTP_ALLOWED_CAPABILITIES", "read")
    values = tuple(dict.fromkeys(part.strip().lower() for part in raw.split(",") if part.strip()))
    if not values:
        raise ConfigurationError("MCP_HTTP_ALLOWED_CAPABILITIES must contain at least one capability class")
    invalid = sorted(set(values) - _HTTP_CAPABILITY_CLASSES)
    if invalid:
        raise ConfigurationError(
            "MCP_HTTP_ALLOWED_CAPABILITIES contains invalid capability classes: " + ", ".join(invalid)
        )
    return values


def _csv_values(env: Mapping[str, str], name: str) -> tuple[str, ...]:
    raw = env.get(name, "")
    return tuple(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))


def _destructive_capabilities(env: Mapping[str, str], name: str) -> tuple[str, ...]:
    values = _csv_values(env, name)
    invalid = [
        value for value in values if _CAPABILITY_ID.fullmatch(value) is None or value not in _DESTRUCTIVE_CAPABILITIES
    ]
    if invalid:
        raise ConfigurationError(f"{name} contains invalid capability IDs: " + ", ".join(sorted(invalid)))
    return values


def _destructive_resources(env: Mapping[str, str], name: str) -> tuple[str, ...]:
    values = _csv_values(env, name)
    invalid = [value for value in values if _DESTRUCTIVE_RESOURCE.fullmatch(value) is None]
    if invalid:
        raise ConfigurationError(f"{name} must contain exact resource IDs such as wallet:123")
    return values


def _validate_destructive_policy(
    capabilities: tuple[str, ...],
    resources: tuple[str, ...],
    *,
    capability_name: str,
    resource_name: str,
) -> None:
    invalid_capabilities = sorted(set(capabilities) - _DESTRUCTIVE_CAPABILITIES)
    invalid_resources = [resource for resource in resources if _DESTRUCTIVE_RESOURCE.fullmatch(resource) is None]
    if invalid_capabilities:
        raise ConfigurationError(f"{capability_name} contains invalid capability IDs")
    if invalid_resources:
        raise ConfigurationError(f"{resource_name} must use exact resource IDs")
    if bool(capabilities) != bool(resources):
        raise ConfigurationError("Destructive access requires both explicit capability and exact resource allowlists")
    if not capabilities:
        return
    for capability in capabilities:
        prefix = _DESTRUCTIVE_RESOURCE_PREFIX[capability]
        if not any(resource.startswith(prefix) for resource in resources):
            raise ConfigurationError("Each destructive capability must have at least one matching exact resource ID")
    allowed_prefixes = {_DESTRUCTIVE_RESOURCE_PREFIX[capability] for capability in capabilities}
    if any(not any(resource.startswith(prefix) for prefix in allowed_prefixes) for resource in resources):
        raise ConfigurationError("Each destructive resource must match an explicitly allowed destructive capability")


def _bounded_ascii_secret(value: str, name: str) -> str:
    if not value:
        raise ConfigurationError(f"{name} is required for Streamable HTTP")
    try:
        encoded = value.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ConfigurationError(f"{name} must contain ASCII characters only") from exc
    if len(encoded) < 32:
        raise ConfigurationError(f"{name} must contain at least 32 ASCII bytes (got {len(encoded)})")
    if len(encoded) > _MAX_HTTP_CREDENTIAL_BYTES:
        raise ConfigurationError(f"{name} must not exceed {_MAX_HTTP_CREDENTIAL_BYTES} ASCII bytes")
    if any(byte <= 0x20 or byte > 0x7E for byte in encoded):
        raise ConfigurationError(f"{name} must contain visible ASCII characters only")
    return value


def _bounded_ascii_principal(value: str) -> str:
    name = "MCP_HTTP_PRINCIPAL"
    if not value:
        raise ConfigurationError(f"{name} is required for Streamable HTTP")
    try:
        encoded = value.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ConfigurationError(f"{name} must contain ASCII characters only") from exc
    if len(encoded) > 128:
        raise ConfigurationError(f"{name} must not exceed 128 ASCII bytes")
    if any(byte <= 0x20 or byte > 0x7E for byte in encoded):
        raise ConfigurationError(f"{name} must contain visible ASCII characters only")
    return value


def _validate_api_base_url(value: str, *, mock_data: bool) -> None:
    if mock_data:
        return
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ConfigurationError(
            "KONTOMIERZ_API_BASE_URL must be an absolute HTTPS URL without credentials, query, or fragment"
        )


@dataclass(frozen=True, slots=True)
class HttpPrincipalPolicy:
    """Immutable server-owned policy bound to one HTTP Bearer credential."""

    principal: str
    token: str
    allowed_capabilities: tuple[str, ...] = ("read",)
    allowed_destructive_capabilities: tuple[str, ...] = ()
    allowed_destructive_resources: tuple[str, ...] = ()

    def public_document(self) -> dict[str, object]:
        """Return non-secret policy fields safe for server-side diagnostics."""
        return {
            "principal": self.principal,
            "allowed_capabilities": list(self.allowed_capabilities),
            "allowed_destructive_capabilities": list(self.allowed_destructive_capabilities),
            "allowed_destructive_resources": list(self.allowed_destructive_resources),
            "token_sha256": hashlib.sha256(self.token.encode("ascii")).hexdigest(),
        }


def _validated_principal_policy(principal: str, entry: Mapping[str, Any]) -> HttpPrincipalPolicy:
    """Validate one principal policy; used by both env parsing and programmatic construction."""
    if not isinstance(principal, str) or not principal:
        raise ConfigurationError("MCP_HTTP_PRINCIPALS keys must be non-empty principal names")
    _bounded_ascii_principal_name(principal, "MCP_HTTP_PRINCIPALS principal")
    if not isinstance(entry, Mapping):
        raise ConfigurationError(f"MCP_HTTP_PRINCIPALS[{principal!r}] must be an object")
    token = entry.get("token")
    if not isinstance(token, str):
        raise ConfigurationError(f"MCP_HTTP_PRINCIPALS[{principal!r}].token is required")
    _bounded_ascii_secret(token, f"MCP_HTTP_PRINCIPALS[{principal!r}].token")

    raw_capabilities = entry.get("allowed_capabilities", ["read"])
    if not isinstance(raw_capabilities, list) or not all(isinstance(item, str) for item in raw_capabilities):
        raise ConfigurationError(f"MCP_HTTP_PRINCIPALS[{principal!r}].allowed_capabilities must be a string list")
    capabilities = tuple(dict.fromkeys(part.strip().lower() for part in raw_capabilities if part.strip()))
    invalid = sorted(set(capabilities) - _HTTP_CAPABILITY_CLASSES)
    if not capabilities or invalid:
        raise ConfigurationError(
            f"MCP_HTTP_PRINCIPALS[{principal!r}].allowed_capabilities must contain only read, write, destructive"
        )

    raw_destructive_capabilities = entry.get("allowed_destructive_capabilities", [])
    raw_destructive_resources = entry.get("allowed_destructive_resources", [])
    if not isinstance(raw_destructive_capabilities, list) or not all(
        isinstance(item, str) for item in raw_destructive_capabilities
    ):
        raise ConfigurationError(
            f"MCP_HTTP_PRINCIPALS[{principal!r}].allowed_destructive_capabilities must be a string list"
        )
    if not isinstance(raw_destructive_resources, list) or not all(
        isinstance(item, str) for item in raw_destructive_resources
    ):
        raise ConfigurationError(
            f"MCP_HTTP_PRINCIPALS[{principal!r}].allowed_destructive_resources must be a string list"
        )
    destructive_capabilities = tuple(
        dict.fromkeys(part.strip() for part in raw_destructive_capabilities if part.strip())
    )
    destructive_resources = tuple(dict.fromkeys(part.strip() for part in raw_destructive_resources if part.strip()))
    _validate_destructive_policy(
        destructive_capabilities,
        destructive_resources,
        capability_name=f"MCP_HTTP_PRINCIPALS[{principal!r}].allowed_destructive_capabilities",
        resource_name=f"MCP_HTTP_PRINCIPALS[{principal!r}].allowed_destructive_resources",
    )
    if "destructive" in capabilities and not destructive_capabilities:
        raise ConfigurationError(
            f"MCP_HTTP_PRINCIPALS[{principal!r}] destructive access requires explicit "
            "capability and resource allowlists"
        )
    return HttpPrincipalPolicy(
        principal=principal,
        token=token,
        allowed_capabilities=capabilities,
        allowed_destructive_capabilities=destructive_capabilities,
        allowed_destructive_resources=destructive_resources,
    )


def _http_principal_policies(env: Mapping[str, str]) -> tuple[HttpPrincipalPolicy, ...]:
    raw = env.get("MCP_HTTP_PRINCIPALS")
    if raw is None or not raw.strip():
        return ()
    if len(raw.encode("utf-8")) > _MAX_HTTP_PRINCIPALS_ENV_BYTES:
        raise ConfigurationError("MCP_HTTP_PRINCIPALS exceeds its size bound")
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigurationError("MCP_HTTP_PRINCIPALS must be valid JSON") from exc
    if not isinstance(document, dict) or not document:
        raise ConfigurationError("MCP_HTTP_PRINCIPALS must be a non-empty JSON object")
    if len(document) > _MAX_HTTP_PRINCIPALS:
        raise ConfigurationError(f"MCP_HTTP_PRINCIPALS supports at most {_MAX_HTTP_PRINCIPALS} principals")

    legacy_keys = (
        "MCP_HTTP_AUTH_TOKEN",
        "MCP_HTTP_PRINCIPAL",
        "MCP_HTTP_ALLOWED_CAPABILITIES",
        "MCP_HTTP_ALLOWED_DESTRUCTIVE_CAPABILITIES",
        "MCP_HTTP_ALLOWED_DESTRUCTIVE_RESOURCES",
    )
    present_legacy = [key for key in legacy_keys if key in env]
    if present_legacy:
        raise ConfigurationError(
            "MCP_HTTP_PRINCIPALS cannot be combined with single-principal HTTP variables: " + ", ".join(present_legacy)
        )

    return tuple(_validated_principal_policy(principal, entry) for principal, entry in document.items())


def _bounded_ascii_principal_name(value: str, name: str) -> str:
    try:
        encoded = value.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ConfigurationError(f"{name} must contain ASCII characters only") from exc
    if not encoded or len(encoded) > 128 or any(byte <= 0x20 or byte > 0x7E for byte in encoded):
        raise ConfigurationError(f"{name} must be 1-128 visible ASCII bytes")
    return value


def _optional_sha256(env: Mapping[str, str], name: str) -> str:
    raw = env.get(name, "").strip()
    if not raw:
        return ""
    if _FULL_SHA256.fullmatch(raw) is None:
        raise ConfigurationError(f"{name} must be a lowercase sha256:<64-hex> digest")
    return raw


def _optional_source_revision(env: Mapping[str, str], name: str) -> str:
    raw = env.get(name, "").strip()
    if not raw:
        return ""
    if _FULL_SHA1.fullmatch(raw) is None:
        raise ConfigurationError(f"{name} must be a 40-character lowercase hex commit SHA")
    return raw


@dataclass(frozen=True, slots=True)
class Settings:
    """One validated settings snapshot owned by the composition root."""

    api_key: str
    api_base_url: str = _DEFAULT_API_BASE_URL
    api_timeout_seconds: int = 30
    body_mode: str = "form"
    transport: str = "stdio"
    host: str = "127.0.0.1"
    port: int = 9101
    log_level: str = "INFO"
    enable_write_operations: bool = False
    mock_data: bool = False
    max_concurrency: int = 8
    max_pending_invocations: int = 16
    readiness_timeout_seconds: int = 5
    readiness_cache_seconds: int = 10
    stdio_allowed_destructive_capabilities: tuple[str, ...] = ()
    stdio_allowed_destructive_resources: tuple[str, ...] = ()
    http_auth_token: str = ""
    http_principal: str = ""
    http_allowed_capabilities: tuple[str, ...] = ("read",)
    http_allowed_destructive_capabilities: tuple[str, ...] = ()
    http_allowed_destructive_resources: tuple[str, ...] = ()
    http_principals: tuple[HttpPrincipalPolicy, ...] = ()
    http_max_request_body_bytes: int = 1024 * 1024
    source_revision: str = ""
    oci_source_revision: str = ""
    artifact_digest: str = ""
    image_digest: str = ""

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
        *,
        env_file: Path | None = Path(".env"),
    ) -> Settings:
        if environ is None:
            if env_file is not None:
                load_env_file(env_file)
            env: Mapping[str, str] = os.environ
        else:
            copied = dict(environ)
            if env_file is not None:
                load_env_file(env_file, copied)
            env = copied

        settings = cls(
            api_key=env.get("KONTOMIERZ_API_KEY", "").strip(),
            api_base_url=env.get("KONTOMIERZ_API_BASE_URL", _DEFAULT_API_BASE_URL).rstrip("/"),
            api_timeout_seconds=_positive_int(env, "KONTOMIERZ_API_TIMEOUT", 30),
            body_mode=env.get("KONTOMIERZ_BODY_MODE", "form").strip().lower(),
            transport=env.get("MCP_TRANSPORT", "stdio").strip().lower(),
            host=env.get("MCP_HOST", "127.0.0.1").strip(),
            port=_positive_int(env, "MCP_PORT", 9101),
            log_level=env.get("LOG_LEVEL", "INFO").strip().upper(),
            enable_write_operations=_bool(env, "ENABLE_WRITE_OPERATIONS"),
            mock_data=_bool(env, "KONTOMIERZ_MOCK_DATA"),
            max_concurrency=_positive_int(env, "MCP_MAX_CONCURRENCY", 8),
            max_pending_invocations=_positive_int(env, "MCP_MAX_PENDING_INVOCATIONS", 16),
            readiness_timeout_seconds=_positive_int(env, "MCP_READINESS_TIMEOUT", 5),
            readiness_cache_seconds=_positive_int(env, "MCP_READINESS_CACHE_SECONDS", 10),
            stdio_allowed_destructive_capabilities=_destructive_capabilities(
                env, "MCP_STDIO_ALLOWED_DESTRUCTIVE_CAPABILITIES"
            ),
            stdio_allowed_destructive_resources=_destructive_resources(env, "MCP_STDIO_ALLOWED_DESTRUCTIVE_RESOURCES"),
            http_auth_token=env.get("MCP_HTTP_AUTH_TOKEN", ""),
            http_principal=env.get("MCP_HTTP_PRINCIPAL", ""),
            http_allowed_capabilities=_http_capabilities(env),
            http_allowed_destructive_capabilities=_destructive_capabilities(
                env, "MCP_HTTP_ALLOWED_DESTRUCTIVE_CAPABILITIES"
            ),
            http_allowed_destructive_resources=_destructive_resources(env, "MCP_HTTP_ALLOWED_DESTRUCTIVE_RESOURCES"),
            http_principals=_http_principal_policies(env),
            http_max_request_body_bytes=_positive_int(env, "MCP_HTTP_MAX_REQUEST_BODY_BYTES", 1024 * 1024),
            source_revision=_optional_source_revision(env, "KONTOMIERZ_SOURCE_REVISION"),
            oci_source_revision=_optional_source_revision(env, "KONTOMIERZ_OCI_SOURCE_REVISION"),
            artifact_digest=_optional_sha256(env, "KONTOMIERZ_ARTIFACT_DIGEST"),
            image_digest=_optional_sha256(env, "KONTOMIERZ_IMAGE_DIGEST"),
        )
        settings.validate()
        return settings

    @property
    def streamable_http(self) -> bool:
        return self.transport in {"http", "streamable-http"}

    def validate(self) -> None:
        if not self.api_key and not self.mock_data:
            raise ConfigurationError("KONTOMIERZ_API_KEY is required unless KONTOMIERZ_MOCK_DATA=1")
        _validate_api_base_url(self.api_base_url, mock_data=self.mock_data)
        if self.transport not in {"stdio", "http", "streamable-http"}:
            raise ConfigurationError("MCP_TRANSPORT must be stdio, http, or streamable-http")
        if not 1 <= self.port <= 65535:
            raise ConfigurationError("MCP_PORT must be between 1 and 65535")
        _validate_destructive_policy(
            self.stdio_allowed_destructive_capabilities,
            self.stdio_allowed_destructive_resources,
            capability_name="MCP_STDIO_ALLOWED_DESTRUCTIVE_CAPABILITIES",
            resource_name="MCP_STDIO_ALLOWED_DESTRUCTIVE_RESOURCES",
        )
        if self.streamable_http:
            if self.http_principals:
                principals = [policy.principal for policy in self.http_principals]
                tokens = [policy.token for policy in self.http_principals]
                if len(set(principals)) != len(principals) or len(set(tokens)) != len(tokens):
                    raise ConfigurationError("MCP_HTTP_PRINCIPALS principal names and tokens must be unique")
                for policy in self.http_principals:
                    _validated_principal_policy(
                        policy.principal,
                        {
                            "token": policy.token,
                            "allowed_capabilities": list(policy.allowed_capabilities),
                            "allowed_destructive_capabilities": list(policy.allowed_destructive_capabilities),
                            "allowed_destructive_resources": list(policy.allowed_destructive_resources),
                        },
                    )
            elif not self.http_auth_token or not self.http_principal:
                raise ConfigurationError("MCP_HTTP_AUTH_TOKEN and MCP_HTTP_PRINCIPAL are required for Streamable HTTP")
            if self.host not in _LOOPBACK_HOSTS:
                raise ConfigurationError("Remote HTTP is disabled; Streamable HTTP must use a loopback MCP_HOST")
            if not self.http_principals:
                _bounded_ascii_secret(self.http_auth_token, "MCP_HTTP_AUTH_TOKEN")
                _bounded_ascii_principal(self.http_principal)
                invalid_capabilities = sorted(set(self.http_allowed_capabilities) - _HTTP_CAPABILITY_CLASSES)
                if not self.http_allowed_capabilities or invalid_capabilities:
                    raise ConfigurationError("MCP_HTTP_ALLOWED_CAPABILITIES must contain only read, write, destructive")
                _validate_destructive_policy(
                    self.http_allowed_destructive_capabilities,
                    self.http_allowed_destructive_resources,
                    capability_name="MCP_HTTP_ALLOWED_DESTRUCTIVE_CAPABILITIES",
                    resource_name="MCP_HTTP_ALLOWED_DESTRUCTIVE_RESOURCES",
                )
                if "destructive" in self.http_allowed_capabilities and (
                    not self.http_allowed_destructive_capabilities or not self.http_allowed_destructive_resources
                ):
                    raise ConfigurationError(
                        "HTTP destructive access requires explicit capability and exact resource allowlists"
                    )
            if self.http_max_request_body_bytes > _MAX_HTTP_REQUEST_BODY_BYTES:
                raise ConfigurationError(
                    f"MCP_HTTP_MAX_REQUEST_BODY_BYTES must not exceed {_MAX_HTTP_REQUEST_BODY_BYTES}"
                )
        if self.max_pending_invocations < self.max_concurrency:
            raise ConfigurationError("MCP_MAX_PENDING_INVOCATIONS must be at least MCP_MAX_CONCURRENCY")
        if self.body_mode not in {"json", "form"}:
            raise ConfigurationError("KONTOMIERZ_BODY_MODE must be json or form")
        if self.body_mode == "json" and not self.mock_data:
            raise ConfigurationError("The real Kontomierz write contract requires KONTOMIERZ_BODY_MODE=form")
        if self.log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ConfigurationError("LOG_LEVEL is invalid")

    def http_policy_for(self, principal: str) -> HttpPrincipalPolicy | None:
        """Resolve the immutable policy bound to one authenticated HTTP principal."""
        if self.http_principals:
            for policy in self.http_principals:
                if hmac.compare_digest(policy.principal, principal):
                    return policy
            return None
        if not self.streamable_http or not hmac.compare_digest(principal, self.http_principal):
            return None
        return HttpPrincipalPolicy(
            principal=self.http_principal,
            token=self.http_auth_token,
            allowed_capabilities=self.http_allowed_capabilities,
            allowed_destructive_capabilities=self.http_allowed_destructive_capabilities,
            allowed_destructive_resources=self.http_allowed_destructive_resources,
        )

    @property
    def effective_settings_digest(self) -> str:
        """Digest of effective non-secret settings and principal policies; never permits credential recovery."""
        document = {
            "api_base_url": self.api_base_url,
            "api_timeout_seconds": self.api_timeout_seconds,
            "body_mode": self.body_mode,
            "transport": self.transport,
            "host": self.host,
            "port": self.port,
            "enable_write_operations": self.enable_write_operations,
            "mock_data": self.mock_data,
            "max_concurrency": self.max_concurrency,
            "max_pending_invocations": self.max_pending_invocations,
            "readiness_timeout_seconds": self.readiness_timeout_seconds,
            "readiness_cache_seconds": self.readiness_cache_seconds,
            "stdio_allowed_destructive_capabilities": list(self.stdio_allowed_destructive_capabilities),
            "stdio_allowed_destructive_resources": list(self.stdio_allowed_destructive_resources),
            "http_principals": [policy.public_document() for policy in self.http_principals]
            if self.http_principals
            else (
                [
                    HttpPrincipalPolicy(
                        principal=self.http_principal,
                        token=self.http_auth_token,
                        allowed_capabilities=self.http_allowed_capabilities,
                        allowed_destructive_capabilities=self.http_allowed_destructive_capabilities,
                        allowed_destructive_resources=self.http_allowed_destructive_resources,
                    ).public_document()
                ]
                if self.streamable_http
                else []
            ),
            "http_max_request_body_bytes": self.http_max_request_body_bytes,
            "source_revision": self.source_revision,
            "oci_source_revision": self.oci_source_revision,
            "artifact_digest": self.artifact_digest,
            "image_digest": self.image_digest,
        }
        encoded = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return f"sha256:{hashlib.sha256(encoded).hexdigest()}"
