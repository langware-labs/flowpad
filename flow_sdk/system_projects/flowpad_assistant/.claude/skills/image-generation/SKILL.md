---
id: 947e93eb-9688-45da-b246-b43d4c3986c2
name: image-generation
description: Makes a picture from a description, or changes an existing picture, through
  the person's Flowpad media endpoint (Google Nano Banana 3) and opens it in Flowpad. Use for
  "generate / draw / make an image (picture, illustration, logo, icon) of …" and for "edit /
  change / remove … in this image", "remove the background", "make it 2K", or "open the image
  editor". NOT for an icon shown in Flowpad, on a tab, agent, app, tag or prompt (icon-maker), charts or diagrams
  (chartit), or slides (decker).
---

# Image generation

One script makes the picture; `flow show` opens it.

```bash
python3 "<this skill>/scripts/generate.py" "<the description>" [--aspect 16:9] [--ref <image>]...
```

- Pass the person's description as they said it; add detail only when they asked for it.
  `--aspect`: `1:1`, `16:9`, `9:16`, `4:3`, `3:4` (left out, the model picks). `--ref`: an image to follow
  (a logo, a character, a style); repeat for several.
- It prints one JSON line. On `"ok": true`, open the picture: `flow show file <path>`. Done; do not re-run.
- The endpoint is found by Flowpad itself (`flow_sdk.endpoint_call`); never look for, read or print a key.

## Changing an image

```bash
python3 "<this skill>/scripts/generate.py" "<the change, in their words>" --edit <image> \
  [--operation erase|remove_background|restyle|upscale] [--size 1K|2K|4K]
```

- Words only, the whole image: "make the sky a sunset", "add a boat". `remove_background` and `erase` need no words.
- It keeps the change in the image's history and writes `<name>-v<n>.<ext>` next to it; open THAT `path` with
  `flow show file <path>`.
- To change only part of the picture, the person paints it themselves: open the original with
  `flow show file <image>` and tell them to press **Edit**, then **Brush** — the smart image editor draws three
  options and changes only what they painted. Do the same when they ask for "the image editor".

## When it fails

Report the `reason` in plain words, don't retry in a loop:

| reason | tell the person |
|---|---|
| `no_endpoint` | no image endpoint is set up for them yet |
| `not_allowed` | none of their image endpoints allows this image model; whoever set the endpoint up has to allow it |
| `auth` | they are not allowed to use the image endpoint, or their Flowpad sign-in ended; sign in again |
| `budget_used` | their image budget is used up |
| `rate_limited` | too many pictures right now, try again in a minute |
| `refused` | Google would not make this; read `error` and follow "When Google refuses" below |
| `invalid_request` / `bad_response` | the model declined that description; suggest rewording |
| `unavailable` / `timed_out` | the service could not be reached; try again later |

## When Google refuses

`error` says why, e.g. `Google refused this edit (image prohibited content)`. Work out the likely cause from
the person's words, tell them in one or two plain sentences, then offer one fix. Never retry the same prompt.

- **Someone else's character, brand or real person** (the prompt names a franchise character, a mascot, a
  logo, a celebrity): say Google does not draw other people's characters, brands or real people. Offer an
  **original** character that fills the same role, with its own name, look, colours and outfit, e.g.
  "a cheerful cartoon mouse mascot in a yellow raincoat" for a famous cartoon mouse. Write the new prompt
  from the role the person wants (cheerful mascot, superhero, pop group on stage), not from the original's
  description.
  - Do not look the character up and rebuild it from its description, and do not keep its signature traits
    (costume, colours, logo, catchphrase) to get past the refusal. A lookalike is still that character.
  - For a real person: offer a fictional person of the same kind ("a K-pop band of five on stage"),
    never a lookalike.
  - Show the new prompt and ask before you generate it.
- **Violence, nudity, minors or other safety rules**: say Google's safety rules block it. Suggest a toned-down
  version only when one clearly serves the same purpose; otherwise stop.
- **No clear cause**: say Google declined it and suggest the person reword the request.

