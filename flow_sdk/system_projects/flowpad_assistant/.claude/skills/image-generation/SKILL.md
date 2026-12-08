---
id: 947e93eb-9688-45da-b246-b43d4c3986c2
name: image-generation
description: Makes a picture from a description through the person's Flowpad media
  endpoint (Google Nano Banana 3) and opens it in Flowpad. Use for "generate / draw
  / make an image (picture, illustration, logo, icon) of …". NOT for charts or diagrams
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

## When it fails

Report the `reason` in plain words, don't retry in a loop:

| reason | tell the person |
|---|---|
| `no_endpoint` | no image endpoint is set up for them yet |
| `budget_used` | their image budget is used up |
| `rate_limited` | too many pictures right now, try again in a minute |
| `invalid_request` / `bad_response` | the model declined that description; suggest rewording |
| `unavailable` / `timed_out` | the service could not be reached; try again later |
