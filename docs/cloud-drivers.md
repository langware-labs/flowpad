---
id: 4edf06b0-cfb7-4115-8cfc-d30c2dde7daa
---
# Cloud drivers

A **cloud driver** is the command line of one cloud provider, signed in on this computer. It is a
folder shipped with Flowpad, `agentic-assets/cloud_driver/<name>/`, holding one file,
`cloud_driver.json` (`CloudDriverSpec`, `flow_sdk/schema/data_spec/cloud_driver_spec.py`). The
folder's name is the provider a project links to (`CloudLinkSpec.provider`).

The loader and the verbs are `flow_sdk/core/cloud_drivers.py`; the indexed row and its actions
are `flow_sdk/builtin/cloud_driver.py`. Nothing outside the folder names a provider.

Shipped: `gcp` (Google Cloud, `gcloud`).

## The manifest

| Field | Meaning |
|---|---|
| `login` | signs the command line in, one command per OS; it may open the provider's page in a browser |
| `logout` | signs it out. Empty: it cannot be signed out from here |
| `status` | exits 0 while it is signed in. It must never prompt. Its output is never read: it may print a token |
| `account` | prints the signed-in account's name on its first line |

Commands are split into arguments and run without a shell.

## State

`cloud_drivers.access_of(name)` answers a `CloudAccessSpec` (kind `cloud.access`): `signed_in`,
`signed_out` or `not_installed`, the account, and whether a login or a logout can be run.
`change_access(name, login | logout)` runs the command and answers the state after it, with the
tool's last line when it did not work.

The row's actions: `GET /cloud_driver/<id>/access`, `POST /cloud_driver/<id>/login`,
`POST /cloud_driver/<id>/logout`.

## Where it shows

The footer's key menu has one row per cloud driver: its state, the account, **Login** or
**Logout**, and the project's cloud project with **Link** / **Change**.

## Limits

- The sign-in is the machine's. A logout signs out every terminal on this computer.
- A login answers when the provider's page is finished; a page left open keeps it waiting.
- For Google there are two sign-ins. This one is the command line's (`gcloud auth login`). A
  Google Cloud Secret Manager vault reads with the application default sign-in, opened and closed
  from the vault's own row ([secret_share](secret_share.md)).
- The list of cloud projects that **Link** offers still comes from the secret manager.
