"""A web app on this machine: how it comes up, and how its pages may use Flowpad.

Its lifecycle (``docs/webapp-lifecycle.md``) — one record, one readiness rule, one coordinator:

* ``record`` — the per-app ``webapp.lifecycle`` value (instance-local), its writes and its push to screens.
* ``failure`` — a failure typed, normalized and fingerprinted by code.
* ``handling`` — the app's learned handlings (``setup/webapp_handlings.json``), matched before any agent.
* ``readiness`` — THE rule for "this app is up here".
* ``coordinator`` — THE way an app comes up and recovers, whoever asks.

Its pages (``docs/webapp-pages.md``):

* ``nano`` — an app that is one ``.html`` file: its manifest, what it opens on and what it keeps.
* ``serving`` — the bytes of an app's folder, and what is written into its pages.
* ``page_key`` — the key an open page presents on every call.
* ``page_access`` — a page that has none asks, and the person answers.
"""
