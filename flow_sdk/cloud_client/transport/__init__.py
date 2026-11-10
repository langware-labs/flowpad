"""Cloud transport layer — how the local server reaches the hub.

  - HTTP: every request goes through ``flow_sdk.cloud_client.hub_proxy.HubProxy``
    (verbatim forwarding + typed graph calls); ``hub_http`` holds its client and URLs.
  - ``HubWebSocketManager``  : persistent WebSocket proxy (``ws_client``).
"""
