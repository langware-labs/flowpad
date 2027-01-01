#!/usr/bin/env python3
"""Authentication helpers for the flow CLI.

Credentials are stored per-instance in the encrypted sodot file. See
``flow_sdk/cli/auth/credentials.py`` for the storage layer. Per-instance
partitioning is automatic (each instance has its own sodot + Fernet key)
— two local instances logged in as different cloud users never overwrite
each other's token.
"""

import logging

from flow_sdk.cli.auth.credentials import (
    UserHubCredentials,
    clear_credentials,
    load_credentials,
    save_credentials,
)

logger = logging.getLogger(__name__)


def set_api_key(api_key: str) -> None:
    """Store the API key as this instance's sign-in, for the hub this instance points at."""
    from flow_sdk.cloud_client.transport.hub_http import hub_base_url  # noqa: PLC0415

    save_credentials(UserHubCredentials(api_key=api_key, hub=hub_base_url()))


def get_api_key() -> str | None:
    """Retrieve the API key from the system keyring."""
    creds = load_credentials()
    return creds.api_key if creds else None


def resolve_hub_api_key(*, require_live: bool = False) -> str | None:
    """The key a hub request would carry, or ``None`` when logged out.

    Same precedence as ``cloud_client.client_hooks._on_request``: the
    ``cloud_api_key`` instance setting (CI/headless) wins over the file-based
    login. This is the value a worker bound to the hub's LLMEndpoint spawns with.

    ``require_live`` is for callers that must decide *now* whether this machine
    can act on the hub (``flow connect``): an expired file login, or a secret
    store this process cannot open (locked keychain, foreign key), answers
    ``None`` — "logged out" — instead of handing back a key that will 401 or
    raising out of a command that has a perfectly good fallback.
    """
    from flow_sdk.instance_settings import get_instance_settings

    configured = get_instance_settings().cloud_api_key
    if configured:
        return configured
    if not require_live:
        return get_api_key()

    from flow_sdk.cloud_client.constants import EXPIRY_LEEWAY_SECONDS

    try:
        creds = load_credentials()
    except Exception as e:  # noqa: BLE001 — an unreadable store is a logged-out machine
        logger.warning("hub login unreadable (%s); treating this machine as logged out", type(e).__name__)
        return None
    if creds is None or not creds.api_key or creds.is_expired(EXPIRY_LEEWAY_SECONDS):
        return None
    return creds.api_key


def hub_key_issued_by(url: str) -> bool:
    """Whether the key ``resolve_hub_api_key`` answers belongs to the hub at ``url``, so may be sent there.

    A stored login names the hub that issued it. A ``cloud_api_key``, and a login stored before its hub was
    recorded, belong to the hub this instance points at.
    """
    from urllib.parse import urlsplit

    from flow_sdk.cloud_client.client import ApiConfig
    from flow_sdk.instance_settings import get_instance_settings

    own = ApiConfig.from_env()
    # ``FLOWPAD_HUB_WEB_URL`` gives this instance's hub a second origin: the same hub, under its browser address.
    target = own.api_base_url if urlsplit(url).netloc == urlsplit(own.app_base_url).netloc else url
    creds = None if get_instance_settings().cloud_api_key else load_credentials()
    issuer = (creds.hub if creds else None) or own.api_base_url
    return urlsplit(issuer).netloc == urlsplit(target).netloc


def delete_api_key() -> None:
    """Delete the API key from the system keyring (idempotent)."""
    clear_credentials()


def is_logged_in() -> bool:
    """
    Check if this instance is signed in to the hub (as a person or an agent's Identity).

    Uses the file-based principal record rather than reading the OS keyring, so this
    is safe to call at startup without triggering a keychain access prompt for
    the hub API key. The keyring is only consulted when the API key value is
    actually needed (``get_api_key``).

    Returns:
        bool: True if a principal record exists, False otherwise
    """
    from flow_sdk.cli.app_config import get_principal

    return bool(get_principal())


def hub_auth_available() -> bool:
    """True when a hub request would carry credentials — via the cloud_api_key
    instance setting (CI/headless) OR a file-based login.

    Mirrors the auth decision in ``cloud_client.client_hooks._on_request`` so
    callers can skip hub calls that would otherwise 401 while logged out. Both
    checks are cheap and keychain-safe (the api_key is a plain setting read and
    ``is_logged_in`` reads the file-based user record), so this is safe to call
    per request.
    """
    from flow_sdk.instance_settings import get_instance_settings

    if get_instance_settings().cloud_api_key:
        return True
    return is_logged_in()


async def validate_api_key_async(api_key: str) -> dict:
    """
    Async implementation of API key validation.

    Args:
        api_key: The API key to validate

    Returns:
        dict: The principal the key signs in as (``id`` and ``type``: ``user`` or ``identity``)

    Raises:
        Exception: If API key is invalid or validation fails
    """
    from flow_sdk.cloud_client import ApiConfig, FlowpadClient

    config = ApiConfig.from_env()
    async with FlowpadClient(config, api_key=api_key) as client:
        # get_principal() raises on non-200 or if the body names no principal.
        return await client.get_principal()


def validate_api_key(api_key: str) -> dict:
    """
    Validate an API key with the Flowpad backend.

    Args:
        api_key: The API key to validate

    Returns:
        dict: User information if valid (must contain "id" field)

    Raises:
        Exception: If API key is invalid or validation fails
    """
    import asyncio

    # Run the async validation
    try:
        # Check if there's already a running event loop
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # No running loop, safe to use asyncio.run()
            user_data = asyncio.run(validate_api_key_async(api_key))
        else:
            # We're in an async context, can't use asyncio.run() or run_until_complete()
            # Create a new thread to run the async code
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor() as executor:
                future = executor.submit(asyncio.run, validate_api_key_async(api_key))
                user_data = future.result()

        return user_data
    except Exception as e:
        raise Exception(f"API key validation failed: {str(e)}")
