"""Cloud client package — all cloud HTTP + WebSocket communication lives here.

Two transports talk to the hub, sharing one credential/expiry/error path:

  transport/  — how bytes move to the hub
      HubProxy (hub_proxy)  every HTTP request to the hub: verbatim forwarding + typed calls
      HubWebSocketManager   persistent WebSocket proxy (ws_client)
  shared/     — protocol-neutral plumbing
      HubError, invalidate_hub_login, hub_error_reporter, EXPIRY_LEEWAY_SECONDS
  events      — inbound WS bridge
      HubWsBridge (hub_ws_bridge)

Import each name from its own module (``cloud_client.client``, ``.ws_client``,
``.hub_bridge``, ``.shared.errors`` …); only the two client names are re-exported here.
"""

from flow_sdk.cloud_client.client import ApiConfig, FlowpadClient

__all__ = ["ApiConfig", "FlowpadClient"]
