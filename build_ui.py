#!/usr/bin/env python3
"""Build the Flow UI and copy to dist/ for production serving."""

import argparse
import hashlib
import os
import re
import platform
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).parent
UI_DIR = REPO_ROOT / "ui"
SDK_DIR = REPO_ROOT / "ts_sdk"
SYSTEM_PROJECTS_DIR = REPO_ROOT / "flow_sdk" / "system_projects"
_IS_WINDOWS = platform.system() == "Windows"


def get_dist_dir() -> Path:
    """Return flow_sdk/server/static — the production serving directory."""
    return REPO_ROOT / "flow_sdk" / "server" / "static"


def clean_dist():
    """Remove and recreate dist/."""
    dist = get_dist_dir()
    if dist.exists():
        shutil.rmtree(dist)
    dist.mkdir()
    print(f"Cleaned {dist}")


# ── Build cache ─────────────────────────────────────────────────────────────
#: Outside the checkout, so a fresh clone or worktree reuses it too. Entries are keyed by content.
CACHE_DIR = Path(os.environ.get("FLOWPAD_BUILD_CACHE") or Path.home() / ".cache" / "flowpad-build")
_CACHE_KEEP = 3
#: Everything the two vite builds read, and the directories under them that are only output.
_BUILD_INPUTS = (UI_DIR, SDK_DIR, REPO_ROOT / "flow_sdk" / "server" / "icons")
_BUILD_INPUT_FILES = (REPO_ROOT / "flow_sdk" / "_version.py", REPO_ROOT / "build_ui.py")
_OUTPUT_DIRS = {"node_modules", "dist", "sdk-dist", ".swc", ".vite", "_results", "test-results"}
_BUILD_ENV_PREFIXES = ("VITE_", "MICRO_APP_", "AUTH_PROVIDER", "NODE_ENV")


def build_key() -> str:
    """A hash of every input of the vite builds: sources, env files, env vars and the node version."""
    files = [*_BUILD_INPUT_FILES, *REPO_ROOT.glob(".env*")]
    for top in _BUILD_INPUTS:
        for root, dirs, names in os.walk(top):
            dirs[:] = [d for d in dirs if d not in _OUTPUT_DIRS]
            files += [p for p in (Path(root) / n for n in names if n not in _OUTPUT_DIRS) if p.is_file()]
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(f"{path.relative_to(REPO_ROOT).as_posix()}\0".encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    env = sorted((k, v) for k, v in os.environ.items() if k.startswith(_BUILD_ENV_PREFIXES))
    node = subprocess.run(["node", "-v"], capture_output=True, text=True, check=True).stdout.strip()
    digest.update(repr((env, node)).encode())
    return digest.hexdigest()


def cached_build(name: str, out_dir: Path, build_step, use_cache: bool) -> None:
    """Run *build_step* into *out_dir*, or restore the output of an identical earlier build."""
    if not use_cache:
        build_step()
        return
    key = build_key()
    entry = CACHE_DIR / name / key
    if entry.is_dir():
        print(f"{name}: inputs unchanged, restoring from {entry}")
        if out_dir.exists():
            shutil.rmtree(out_dir)
        shutil.copytree(entry, out_dir)
        os.utime(entry)
        return
    build_step()
    # `lingui extract` rewrites the catalogs during the build, so store under the tree as it is now too.
    for k in {key, build_key()}:
        target = CACHE_DIR / name / k
        partial = target.with_name(f"{k}.partial")
        shutil.rmtree(partial, ignore_errors=True)
        shutil.copytree(out_dir, partial)
        shutil.rmtree(target, ignore_errors=True)
        partial.rename(target)
    for old in sorted((CACHE_DIR / name).iterdir(), key=lambda d: d.stat().st_mtime)[:-_CACHE_KEEP]:
        shutil.rmtree(old, ignore_errors=True)


def install_ui_deps(use_cache: bool = True):
    """Run `npm install` in ui/, unless node_modules already matches package.json and the lockfile."""
    stamp = UI_DIR / "node_modules" / ".flowpad-install-stamp"

    def current() -> str:
        digest = hashlib.sha256()
        for name in ("package.json", "package-lock.json"):
            digest.update((UI_DIR / name).read_bytes())
        return digest.hexdigest()

    if use_cache and stamp.is_file() and stamp.read_text() == current():
        print("UI dependencies unchanged, skipping npm install")
        return
    print("Installing UI dependencies...")
    subprocess.run(["npm", "install"], cwd=UI_DIR, check=True, shell=_IS_WINDOWS)
    stamp.write_text(current())


def build_ui():
    """Run `npm run build` in ui/ for the backend-served bundle.

    We do NOT pin a backend port here. The bundle produced for ``server/static``
    is served by the backend itself, which injects ``globalThis.__FLOWPAD_API_URL__``
    = its own origin into ``index.html`` at serve time (see
    ``flow_sdk/server/routes/ui.py``); the SDK honours that runtime override above
    the compile-time ``__API_URL__``. So whatever ``__API_URL__`` bakes is only a
    standalone fallback — it must not pin every install to one port. Setting
    ``VITE_API_URL`` here (as this used to, to ``http://localhost:9007``) is what
    baked :9007 into a bundle later served by a :9008 dev backend, so we drop it
    and let the build default decide the fallback."""
    print("Building UI (backend injects API origin at serve time)")
    env = {**os.environ, "DEPLOY_ENV": "desktop", "IS_PACKAGE": "true"}
    env.pop("VITE_API_URL", None)
    # The main bundle is large enough to blow node's default old-space heap
    # (vite build dies with "Reached heap limit / JS heap out of memory").
    # Give it room unless the caller already tuned NODE_OPTIONS.
    if "max-old-space-size" not in env.get("NODE_OPTIONS", ""):
        env["NODE_OPTIONS"] = " ".join(filter(None, [env.get("NODE_OPTIONS", ""), "--max-old-space-size=8192"]))
    subprocess.run(["npm", "run", "build"], cwd=UI_DIR, check=True, env=env, shell=_IS_WINDOWS)


def copy_to_dist():
    """Copy ui/dist/* → server/static/."""
    src = UI_DIR / "dist"
    dest = get_dist_dir()
    if not src.exists():
        print(f"ERROR: UI build output not found at {src}", file=sys.stderr)
        sys.exit(1)
    # Copy contents of ui/dist into server static
    for item in src.iterdir():
        target = dest / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)
    print(f"Copied build output to {dest}")


def discover_skill_ui_projects() -> list[Path]:
    """Find every `<system_project>/.claude/skills/<uname>/ui/` that has a package.json."""
    if not SYSTEM_PROJECTS_DIR.exists():
        return []
    return sorted(SYSTEM_PROJECTS_DIR.glob("*/.claude/skills/*/ui/package.json"))


def build_skill_uis():
    """Run `npm install` + `npm run build` in each skill's ui/ directory.

    The built `main.html` lands inside the skill folder and is picked up by the
    wheel via the `system_projects/**/*` package-data glob in pyproject.toml
    (which excludes node_modules/ and dist/ to keep the wheel slim).
    """
    pkg_files = discover_skill_ui_projects()
    if not pkg_files:
        print("No skill UI projects found.")
        return

    def build_one(pkg: Path) -> None:
        ui_dir = pkg.parent
        skill_name = ui_dir.parent.name
        print(f"Building skill UI: {skill_name} ({ui_dir.relative_to(REPO_ROOT)})")
        # Always install — skipping when node_modules exists hides dep drift
        # when a skill's package.json gains/loses a dependency between builds.
        subprocess.run(["npm", "install"], cwd=ui_dir, check=True, shell=_IS_WINDOWS)
        subprocess.run(["npm", "run", "build"], cwd=ui_dir, check=True, shell=_IS_WINDOWS)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(build_one, pkg_files))


#: Anything the ES bundle imports that is not a path. A served app loads this file
#: from a plain ``<script type="module">`` with no bundler and no import map, so a
#: bare name is unresolvable there and the page dies before it runs a line.
_BARE_SPECIFIER = re.compile(r"""(?:^|[;\s])(?:import|export)[^;'"]*?from\s*['"]([^'".][^'"]*)['"]""")


def assert_no_bare_specifiers(bundle: Path) -> None:
    """Fail the build if the served SDK imports anything it cannot resolve.

    ``vite.sdk.config.ts`` marks react (and friends) ``external``, which is right
    for the app -- it imports ts_sdk's SOURCE -- but means ANY react import reachable
    from ``ts_sdk/src/index.ts`` is emitted verbatim into this bundle as a bare
    specifier. That shipped once: ``stores/project-cleanup-store`` exported one hook,
    and every static app built from ``template-flowpad`` (whose README tells it to
    import this exact URL unbundled) failed with "Failed to resolve module specifier
    react" before running a line.

    ``src/index.ts`` states the rule in prose, but prose does not fail a build and
    the breakage only surfaces at RUNTIME in a served micro-app. This is the
    enforcement, and it is deliberately about the SHAPE rather than about react:
    the next thing someone externalizes breaks the same way.
    """
    text = bundle.read_text(encoding="utf-8")
    bare = sorted({m.group(1) for m in _BARE_SPECIFIER.finditer(text) if not m.group(1).startswith((".", "/"))})
    if not bare:
        return
    print(
        f"ERROR: {bundle.name} imports {', '.join(bare)} as bare specifier(s).\n"
        "       A served page has no bundler and no import map, so it cannot resolve them.\n"
        "       Keep ts_sdk/src/index.ts's graph free of these imports (see the note there);\n"
        "       React-only code belongs under ts_sdk/src/react/, which the barrel does not re-export.",
        file=sys.stderr,
    )
    sys.exit(1)


def build_sdk():
    """Build the ts_sdk library into ``ui/sdk-dist``.

    ``app.py`` has always mounted ``/sdk`` from that directory, but nothing ever
    populated it, so the mount was dead and apps had no way to import the SDK
    from the host. ts_sdk's own vite config already emits the lib bundle
    (``flowpad-sdk.*`` plus rolled-up types) — this just runs it and puts the
    output where the mount looks.

    Serving the SDK rather than having each app bundle its own copy is what
    keeps a served app in step with the backend that serves it.
    """
    print("Building ts_sdk library...")
    # Built with ui's toolchain (see ui/vite.sdk.config.ts): ts_sdk declares no
    # build script and no devDependencies of its own.
    subprocess.run(
        ["npx", "vite", "build", "--config", "vite.sdk.config.ts"],
        cwd=UI_DIR,
        check=True,
        env={**os.environ, "DEPLOY_ENV": "desktop", "IS_PACKAGE": "true"},
        shell=_IS_WINDOWS,
    )

    src = UI_DIR / "sdk-dist"
    if not src.exists():
        print(f"ERROR: SDK build output not found at {src}", file=sys.stderr)
        sys.exit(1)
    assert_no_bare_specifiers(src / "flowpad-sdk.js")


def copy_sdk_to_dist():
    """Place ``ui/sdk-dist`` and the token stylesheet at ``server/static/sdk/``."""
    src = UI_DIR / "sdk-dist"
    dest = get_dist_dir() / "sdk"
    dest.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        target = dest / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)
    build_tokens_css(dest)
    print(f"Copied SDK bundle to {dest}")


# ── The served token stylesheet (/sdk/flowpad.css) ──────────────────────────
#: Tokens a served page cannot get any other way. The palette lives in
#: ``ui/src/styles/index.css`` and is extracted from it, so there is ONE source of
#: truth; everything below is what that file does NOT carry, because Tailwind
#: supplies it in the app: the body font (preflight), the radius scale
#: (``tailwind.config.ts`` derives lg/md/sm from ``--radius``), and a reset.
TOKENS_CSS = REPO_ROOT / "ui" / "src" / "styles" / "index.css"

_FLOWPAD_CSS_PREAMBLE = """/* Flowpad design tokens for statically served pages. GENERATED by build_ui.py
   from ui/src/styles/index.css — do not edit; edit that file.

   A page served out of a folder cannot use the app's Tailwind build, so this
   sheet carries the same tokens as plain CSS. Colours are bare HSL triplets,
   used as hsl(var(--token)) exactly as the app uses them.

   The theme is TWO axes, because the app's is: the colour scheme (:root / .dark,
   the class next-themes writes on <html>) and the view mode ([data-view='vibe'],
   which is not a tint — it changes the primary colour, the corner radius and the
   ring). A page shown inside Flowpad receives ?theme=light|dark and ?view=<mode>;
   apply both to <html> before first paint so there is no flash and no skin
   mismatch with the window around it. */
"""

_FLOWPAD_CSS_EXTRAS = """
:root {
  /* Not tokens in the app: Tailwind's preflight supplies the body font, and the
     radius scale is derived in tailwind.config.ts. A served page has neither.
     The stacks below are Tailwind's stock `font-sans` / `font-mono` verbatim,
     which is what the app uses — it declares no fontFamily override. */
  --font-sans: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto,
    "Helvetica Neue", Arial, "Noto Sans", sans-serif, "Apple Color Emoji",
    "Segoe UI Emoji", "Segoe UI Symbol", "Noto Color Emoji";
  --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas,
    "Liberation Mono", "Courier New", monospace;
  --radius-lg: var(--radius);
  --radius-md: calc(var(--radius) - 2px);
  --radius-sm: calc(var(--radius) - 4px);
  color-scheme: light dark;
}

*, *::before, *::after { box-sizing: border-box; }

body {
  margin: 0;
  font-family: var(--font-sans);
  background: hsl(var(--background));
  color: hsl(var(--foreground));
}

/* Controls, styled by ELEMENT so a page gets Flowpad's inputs and buttons
   without naming a class. This is the difference between a served app that
   merely uses the palette and one that looks like it belongs: every app was
   otherwise re-deriving the same four rules from the tokens by hand. Override
   freely — these are defaults, declared at element level so any class wins. */
button {
  font: inherit;
  font-weight: 500;
  padding: 0.4rem 0.8rem;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: hsl(var(--primary));
  color: hsl(var(--primary-foreground));
  cursor: pointer;
}
button:hover { background: hsl(var(--primary) / 0.9); }
button:disabled { opacity: 0.5; cursor: default; }

input, select, textarea {
  font: inherit;
  padding: 0.4rem 0.55rem;
  color: hsl(var(--foreground));
  background: hsl(var(--background));
  border: 1px solid hsl(var(--input));
  border-radius: var(--radius-sm);
}
input::placeholder, textarea::placeholder { color: hsl(var(--muted-foreground)); }

:focus-visible {
  outline: 2px solid hsl(var(--ring));
  outline-offset: 2px;
}

img, svg, video { max-width: 100%; height: auto; }

@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
    scroll-behavior: auto !important;
  }
}
"""


def extract_token_block(css: str, selector: str) -> str:
    """The `--x: y;` declarations of the FIRST `selector { … }` block in *css*.

    A deliberately small reader rather than a CSS parser: the two blocks it reads
    are hand-maintained, flat, and contain only custom properties. It raises
    rather than returning nothing, because a silently empty extraction ships a
    colourless app that looks broken in a way nobody attributes to the build.
    """
    marker = selector + " {"
    start = css.find(marker)
    if start < 0:
        raise ValueError(f"no `{selector} {{` block")
    body = css[start + len(marker) : css.index("}", start)]
    tokens = [line.strip() for line in body.splitlines() if line.strip().startswith("--")]
    if not tokens:
        raise ValueError(f"`{selector}` block declares no tokens")
    return "\n".join("  " + t for t in tokens)


def render_flowpad_css(css: str) -> str:
    """The full served stylesheet, from the app's own token source."""
    # The four blocks the app declares, in its own selector spelling so the two
    # files diff against each other. Order matters: the vibe pair must follow the
    # base pair to win, exactly as it does in the app.
    blocks = "\n\n".join(
        f"{selector} {{\n{extract_token_block(css, selector)}\n}}"
        for selector in (":root", ".dark", "[data-view='vibe']", ".dark[data-view='vibe']")
    )
    return f"{_FLOWPAD_CSS_PREAMBLE}\n{blocks}\n{_FLOWPAD_CSS_EXTRAS}"


def build_tokens_css(dest: Path | None = None) -> Path:
    """Write ``flowpad.css`` beside the SDK bundle.

    Standalone on purpose: it transforms a checked-in text file and needs no
    npm, so `python build_ui.py --tokens-only` refreshes every served page after
    a token edit without a full UI build. Served pages carry no colours of their
    own, so a checkout where this never ran renders them unstyled rather than
    merely stale.
    """
    dest = dest or (get_dist_dir() / "sdk")
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / "flowpad.css"
    out.write_text(render_flowpad_css(TOKENS_CSS.read_text(encoding="utf-8")), encoding="utf-8")
    print(f"Wrote {out}")
    return out


def build(use_cache: bool = True):
    """Full pipeline: clean → install → build the skill UIs, main UI and SDK in parallel → copy."""
    clean_dist()
    install_ui_deps(use_cache)
    has_sdk = (SDK_DIR / "src" / "index.ts").exists()
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [
            pool.submit(build_skill_uis),
            pool.submit(cached_build, "ui", UI_DIR / "dist", build_ui, use_cache),
        ]
        if has_sdk:
            jobs.append(pool.submit(cached_build, "sdk", UI_DIR / "sdk-dist", build_sdk, use_cache))
        for job in jobs:
            job.result()
    copy_to_dist()
    if has_sdk:
        copy_sdk_to_dist()
    else:
        print(f"No ts_sdk at {SDK_DIR}; skipping SDK build.")
    print("Build complete.")


if __name__ == "__main__":
    # No --port: the backend-served bundle is origin-relative (see build_ui()).
    parser = argparse.ArgumentParser(description="Build the Flow UI")
    parser.add_argument(
        "--tokens-only",
        action="store_true",
        help="Regenerate /sdk/flowpad.css from the app's tokens and stop. Needs no npm.",
    )
    parser.add_argument("--no-cache", action="store_true", help="Reinstall and rebuild everything.")
    args = parser.parse_args()
    build_tokens_css() if args.tokens_only else build(use_cache=not args.no_cache)
