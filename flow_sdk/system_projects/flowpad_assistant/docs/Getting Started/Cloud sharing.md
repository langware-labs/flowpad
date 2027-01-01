---
id: 986cf9cd-73e7-4c12-a5e3-6ef55e51e4ee
title: Cloud sharing
---

# Cloud sharing

**Link creates the project in Flowpad Cloud, using the same action as Link to cloud on Project Home.** It sends the project declaration, not the whole project folder, and requires a cloud login. It does not require a Git checkout or grant GitHub repository access.

Sharing selected assets can publish their content into the project's hub-hosted repository. **Send files to cloud** is a separate action that publishes the project folder. Linking, sharing assets, and sending the whole folder are different operations.

**Sharing a thing shares that thing only.** Nobody is added to the project it lives in, and the dialog does not offer it. To give someone the project, share the project itself or add them in its Members list, with one of the [[Project roles]]. An agent is the exception:

**Sharing an agent shares its project.** An agent is files of its project, so there is no having one without the other. The Share dialog on an agent says so, and asks one thing: **Can view** (the project role Member) or **Can edit** (Editor). It publishes the project as it is on this computer, the people join the project, and their message names the agent and opens it there, once the project is set up on their computer. Members clone the copy on Flowpad Cloud, so they need no access to the owner's Git repository. An agent in no project, and Flowpad's own agents, are shared on their own like any other thing.

**Several people can change one project.** What another member publishes comes into your folder by itself, together with what you changed. Where you both changed the same lines, nothing of yours is written over: the agent's page says **Someone else changed the same lines · Choose**, and what you choose is published to everyone in the project.

**An editor's version runs on the owner's machine.** An editor of the project may bring the owner's shared deployments to the version they published: it runs on that machine with the owner's keys, and the owner is not asked. That is the only thing on a deployment an editor may do that a viewer may not. It holds for deployments whose owner also owns the project; a private deployment has no one machine to update.

**Don't ask again** skips the link reminder on this instance; it neither links projects automatically nor changes permissions. Reset it in Preferences → Notifications → Cloud link prompt when sharing.
