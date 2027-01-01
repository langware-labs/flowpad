---
id: 28273c7c-a4d2-4010-901f-dc07ea86c8cc
title: Project roles
---

# Project roles

A project role controls access inside Flowpad Cloud. It does not grant access to a GitHub repository.

Reader and Runner are independent. Select both when someone needs to inspect and run a project. Editor includes both capabilities plus editing.

| Role | Access |
| --- | --- |
| Reader | Inspect and read the project. Does not authorize running work or changing it. |
| Runner | Run authorized project operations. Does not authorize inspecting or editing the project. |
| Editor | Reader and Runner capabilities plus editing. |
| Admin | Editor capabilities plus administration and membership management. |
| Owner | Full ownership, including ownership transfer. |

`owner_by_api` is an internal credential role and cannot be granted through membership controls.

Sharing an asset does not add anyone to its project, except an agent: sharing one shares its project, as Reader (Can view) or Editor (Can edit). Otherwise a role is given by sharing the project itself, or in its Members list.

An Editor may also bring the project owner's shared deployments to the version they published. It runs there with the owner's keys.

Only owners and admins manage project membership. Owners may grant Admin, Editor, Reader, and Runner; admins may grant Editor, Reader, and Runner. The server validates every requested role.
