"""The ``gcp`` secret manager's store — a vault is one GCP project's secrets under a name prefix.

A name ``N`` lives in the secret ``<prefix>N`` of ``project``; a load reads its latest version,
a save adds a version (creating the secret, with automatic replication, when it is missing). The
store acts as an account: it declares the ``google`` connection with the ``cloud-platform`` scope,
and its bearer token comes from the bound connection — never from config.

Secret ids allow only ``[A-Za-z0-9_-]``: an environment variable name always fits, a prefix is
checked on config, and any other name is refused with a ``ValueError`` rather than rewritten —
two names must never map to one secret.

Speaks the Secret Manager REST v1 API over httpx. No retry or backoff: a refusal or an outage is
reported as it is. A ref saved before this store moved here (type ``gcp_secret_manager``, config
``gcp_project``) still resolves.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import shutil
from typing import TYPE_CHECKING, Any, Awaitable, Callable, ClassVar, Iterable, Mapping, Optional, TypeVar

import httpx
from pydantic import AliasChoices, ConfigDict, Field, SecretStr

from flow_sdk.schema.data_spec.permission_spec import PermissionMappingSpec
from flow_sdk.schema.data_spec.secret_manager_spec import DiscoveryCheckSpec as Check
from flow_sdk.schema.data_spec.secret_manager_spec import DiscoveryChoiceSpec as Choice
from flow_sdk.schema.data_spec.secret_manager_spec import ManagerDiscoverySpec
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.secrets.errors import SecretStoreError, StoreAccessDenied, StoreNeedsConnection
from flow_sdk.secrets.store import SecretStore, plain_values, register_store

if TYPE_CHECKING:
    from flow_sdk.connections import Connection

logger = logging.getLogger(__name__)

#: The API root. Tests point it at a loopback server; it is not configuration a user sets.
API_ROOT = "https://secretmanager.googleapis.com/v1"
SERVICE_USAGE_ROOT = "https://serviceusage.googleapis.com/v1"
CLOUD_PLATFORM = "https://www.googleapis.com/auth/cloud-platform"
_SECRET_ID = re.compile(r"^[A-Za-z0-9_-]{1,255}$")
_PAGE_SIZE = 250
#: How many per-name requests one verb runs at once on its client.
_CONCURRENCY = 8

async def gcloud_token() -> Optional[str]:
    """An access token for this machine's Google application default credentials (``gcloud auth
    application-default login``), or None (no CLI, or not signed in). Those and not the person's own
    ``gcloud`` login: closing the vault revokes them and leaves every other terminal signed in. Never logged."""
    if shutil.which("gcloud") is None:
        return None
    proc = await asyncio.create_subprocess_exec(
        "gcloud", "auth", "application-default", "print-access-token",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    out, _ = await proc.communicate()
    token = out.decode().strip()
    return token if proc.returncode == 0 and token else None


async def _run_gcloud(args: list[str]) -> tuple[int, str, str]:
    """Run ``gcloud`` with ``args``: ``(exit code, stdout, stderr)``. Used for discovery only — never a value."""
    proc = await asyncio.create_subprocess_exec(
        "gcloud", *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


def gcloud_not_signed_in(store: str, providers: list[str]) -> StoreNeedsConnection:
    """No bound connection and nobody signed in to ``gcloud`` here: what the person does next."""
    error = StoreNeedsConnection(store, providers)
    SecretStoreError.__init__(error, "GCP needs a sign-in: run `gcloud auth application-default login` (or bind a google connection)")
    return error


_T = TypeVar("_T")
_R = TypeVar("_R")


class GcpVaultConfig(DataSpec):
    model_config = ConfigDict(frozen=True)

    #: The project id (or number) that holds the secrets (``gcp_project`` in a ref saved earlier).
    project: str = Field(
        min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*$",
        validation_alias=AliasChoices("project", "gcp_project"),
    )
    #: The secret namespace: a name ``N`` lives in the secret ``<prefix>N``.
    prefix: str = Field(default="", pattern=r"^[A-Za-z0-9_-]*$")


@register_store
class GcpVaultStore(SecretStore):
    type_name: ClassVar[str] = "gcp"
    config_spec: ClassVar[type[DataSpec]] = GcpVaultConfig
    connection_scopes: ClassVar[Mapping[str, tuple[str, ...]]] = {"google": (CLOUD_PLATFORM,)}
    permissions: ClassVar[Mapping[str, PermissionMappingSpec]] = {
        "permission.google.secret_manager.access": PermissionMappingSpec(
            mechanism="oauth", connector="google", oauth_scopes=[CLOUD_PLATFORM],
            why="Read and write the secrets under this store's prefix.",
        ),
    }
    config: GcpVaultConfig

    #: Discovery's command runner and token reader — tests replace them.
    run = staticmethod(_run_gcloud)
    token = staticmethod(gcloud_token)

    # ── setting itself up ───────────────────────────────────────────────────
    @classmethod
    async def discover(cls, *, project_name: str, cloud: Any = None) -> ManagerDiscoverySpec:
        """``gcloud`` installed, signed in (application default — what the store reads with), and the GCP
        project: the one the Flowpad project is linked to (or this machine's default). With none, the
        projects are listed and the pick links the Flowpad project. Prefix: the Flowpad project's name."""
        if shutil.which("gcloud") is None:
            return ManagerDiscoverySpec(needs="install", checks=[
                Check(id="cli", label="Google Cloud CLI", state="missing", detail="not installed"),
                Check(id="signin", label="Signed in", state="pending"), Check(id="project", label="Project", state="pending")])
        # Three independent CLI starts: run together, decide after.
        (_, out, _), token, (_, account, _) = await asyncio.gather(
            cls.run(["version", "--format=json"]), cls.token(), cls.run(["config", "get", "account"]))
        version = str(_json(out, {}).get("Google Cloud SDK") or "")
        checks = [Check(id="cli", label="Google Cloud CLI", detail=version)]
        if not token:
            return ManagerDiscoverySpec(needs="sign_in", checks=[
                *checks, Check(id="signin", label="Not signed in", state="signed_out"),
                Check(id="project", label="Project", state="pending", detail="continues after sign-in")])
        checks.append(Check(id="signin", label="Signed in", detail=account.strip()))
        if cloud is not None and getattr(cloud, "provider", "") == "gcp":
            project = cloud.project_id
            prefix = re.sub(r"[^A-Za-z0-9_-]", "_", project_name) + "_" if project_name else ""
            checks.append(Check(id="project", label="Project", detail=f"{project} · linked to this project"))
            return ManagerDiscoverySpec(checks=checks, name=project, config={"project": project, **({"prefix": prefix} if prefix else {})})
        _, choices = await cls.cloud_projects()
        label = f"Cloud project for {project_name}" if project_name else "Cloud project"
        return ManagerDiscoverySpec(checks=checks, needs="pick", choices=choices, links_cloud="gcp", pick_label=label)

    @classmethod
    async def cloud_projects(cls) -> tuple[str, list[Choice]]:
        """The signed-in account and its projects, the ones with Secret Manager on first. One ``gcloud`` call
        lists them; whether the API is on is asked over REST with the account's token, all at once —
        a ``gcloud services list`` per project costs the CLI's start-up each time (41 projects: 14.5 s → ~2 s)."""
        (_, account, _), (code, out, _), (_, token, _) = await asyncio.gather(
            cls.run(["config", "get", "account"]), cls.run(["projects", "list", "--format=json(projectId)"]),
            cls.run(["auth", "print-access-token"]),
        )
        ids = [str(p.get("projectId")) for p in _json(out, []) if isinstance(p, dict) and p.get("projectId")] if code == 0 else []
        on: list[bool] = [False] * len(ids)
        if ids and token.strip():
            async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token.strip()}"}) as client:
                async def enabled(project: str) -> bool:
                    r = await client.get(f"{SERVICE_USAGE_ROOT}/projects/{project}/services/secretmanager.googleapis.com")
                    return r.status_code == 200 and r.json().get("state") == "ENABLED"

                # One request per project, all at once on one client: the pool bounds the connections.
                on = list(await asyncio.gather(*(enabled(p) for p in ids)))
        choices = [Choice(value=p, label=p, detail="Secret Manager on" if o else "") for p, o in zip(ids, on)]
        return account.strip(), sorted(choices, key=lambda c: not c.detail)

    # ── addressing ──────────────────────────────────────────────────────────
    def secret_id(self, name: str) -> str:
        secret = f"{self.config.prefix}{name}"
        if not name or not _SECRET_ID.match(secret):
            raise ValueError(f"{name!r} cannot be a Secret Manager secret id (letters, digits, _ and - only)")
        return secret

    def _secret_ids(self, names: Iterable[str]) -> dict[str, str]:
        """``{name: secret id}`` for each distinct name, in order; refuses a name that cannot be one."""
        return {name: self.secret_id(name) for name in dict.fromkeys(names)}

    def _secrets_url(self) -> str:
        return f"{API_ROOT}/projects/{self.config.project}/secrets"

    # ── the verbs ───────────────────────────────────────────────────────────
    @property
    def where(self) -> str:
        return f"GCP project {self.config.project}" + (f" · {self.config.prefix}*" if self.config.prefix else "")

    async def open_url(self) -> str:
        return f"https://console.cloud.google.com/security/secret-manager?project={self.config.project}"

    async def load(self, names: Iterable[str]) -> dict[str, SecretStr]:
        wanted = self._secret_ids(names)
        out: dict[str, SecretStr] = {}
        if not wanted:
            return out
        async with await self._client() as client:

            async def access(secret: str) -> Optional[SecretStr]:
                response = await client.get(f"{self._secrets_url()}/{secret}/versions/latest:access")
                if response.status_code == 404:
                    return None
                self._raise_for(response)
                data = ((response.json().get("payload") or {}).get("data")) or ""
                return SecretStr(base64.b64decode(data).decode("utf-8"))

            found = await _each(list(wanted.values()), access)
        for name, value in zip(wanted, found):
            if value is not None:
                out[name] = value
        return out

    async def save(self, values: Mapping[str, Any], *, description: str = "") -> None:
        pending = {self.secret_id(name): value for name, value in plain_values(values).items()}
        if not pending:
            return
        async with await self._client() as client:

            async def add_version(item: tuple[str, str]) -> None:
                secret, value = item
                body = {"payload": {"data": base64.b64encode(value.encode("utf-8")).decode("ascii")}}
                for missing_ok in (True, False):  # the secret first; created, when it is missing, then again
                    response = await client.post(f"{self._secrets_url()}/{secret}:addVersion", json=body)
                    if not (missing_ok and response.status_code == 404):
                        break
                    created = await client.post(
                        self._secrets_url(), params={"secretId": secret}, json={"replication": {"automatic": {}}}
                    )
                    if created.status_code != 409:  # 409: created meanwhile — add the version all the same
                        self._raise_for(created)
                self._raise_for(response)

            await _each(list(pending.items()), add_version)

    async def names(self) -> list[str]:
        prefix = self.config.prefix
        out: list[str] = []
        params: dict[str, Any] = {"pageSize": _PAGE_SIZE}
        if prefix:
            params["filter"] = f"name:{prefix}"  # a substring match: the prefix is checked below
        async with await self._client() as client:
            while True:
                response = await client.get(self._secrets_url(), params=params)
                self._raise_for(response)
                page = response.json()
                for secret in page.get("secrets") or []:
                    secret_id = str(secret.get("name") or "").rsplit("/", 1)[-1]
                    if secret_id.startswith(prefix) and secret_id[len(prefix):]:
                        out.append(secret_id[len(prefix):])
                token = page.get("nextPageToken")
                if not token:
                    return out
                params = {**params, "pageToken": token}

    async def forget(self, names: Iterable[str]) -> tuple[list[str], list[str]]:
        """Delete the secret (every version) for each name. A name with no secret is neither."""
        deleted: list[str] = []
        kept: list[str] = []
        wanted = self._secret_ids(names)
        if not wanted:
            return deleted, kept
        async with await self._client() as client:

            async def delete(secret: str) -> int:
                return (await client.delete(f"{self._secrets_url()}/{secret}")).status_code

            statuses = await _each(list(wanted.values()), delete)
        for name, status in zip(wanted, statuses):
            if status == 404:
                continue
            if 200 <= status < 300:
                deleted.append(name)
            else:
                logger.warning("[secrets] could not delete the %s secret for %s: HTTP %s",
                               self.type_name, name, status)
                kept.append(name)
        return deleted, kept

    # ── the account ─────────────────────────────────────────────────────────
    #: The bound connection's row, looked up once per binding. Its token is not: that is resolved
    #: on every client, so a revoked or refreshed grant is seen by the next verb.
    _held: Optional["Connection"] = None
    #: The ``gcloud`` token, fetched once per store object: one verb sequence starts ``gcloud`` once.
    _gcloud_token: Optional[str] = None

    async def _client(self) -> httpx.AsyncClient:
        if not self.connection:
            # A vault with no bound connection reads as whoever is signed in to ``gcloud`` here —
            # the sign-in this manager's setup steps make (as ``op`` is for 1Password).
            if self._gcloud_token is None:
                self._gcloud_token = await gcloud_token()
            token = self._gcloud_token
            if token is None:
                raise gcloud_not_signed_in(self.type_name, list(self.connection_scopes))
            return httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"})
        from flow_sdk.connections import Connection  # noqa: PLC0415

        # NotConnected / TokenUnavailable come from the SDK's own token path, as they are.
        if self._held is None or self._held.provider != self.connection:
            self._held = await Connection.get(self.connection)
        token = await self._held.token()
        return httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"})

    def _raise_for(self, response: httpx.Response) -> None:
        if response.is_success:
            return
        detail = _error_status(response)
        if response.status_code in (401, 403):
            raise StoreAccessDenied(
                self.type_name, self.connection, self.connection_scopes.get(self.connection, ()), detail
            )
        raise SecretStoreError(
            f"the {self.type_name} store answered HTTP {response.status_code}" + (f": {detail}" if detail else "")
        )


async def _each(items: list[_T], work: Callable[[_T], Awaitable[_R]]) -> list[_R]:
    """``work`` over ``items``, at most :data:`_CONCURRENCY` at once, results in ``items`` order.

    The first failure propagates; every other task is cancelled and awaited first, so none
    outlives the client it shares.
    """
    gate = asyncio.Semaphore(_CONCURRENCY)

    async def gated(item: _T) -> _R:
        async with gate:
            return await work(item)

    tasks = [asyncio.ensure_future(gated(item)) for item in items]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


def _error_status(response: httpx.Response) -> str:
    """Google's error ``status`` (``PERMISSION_DENIED``) — the code, never a message that could echo input."""
    try:
        error: Optional[dict] = response.json().get("error")
    except ValueError:
        return ""
    return str((error or {}).get("status") or "")




@register_store
class LegacyGcpSecretManagerStore(GcpVaultStore):
    """A ref saved under the old SDK type name keeps resolving to the same store."""

    type_name: ClassVar[str] = "gcp_secret_manager"


def _json(text: str, empty: Any) -> Any:
    try:
        return json.loads(text) if text.strip() else empty
    except ValueError:
        return empty


__all__ = ["API_ROOT", "GcpVaultConfig", "GcpVaultStore", "LegacyGcpSecretManagerStore"]
