"""Phase 3: check a built mock against its plan. Prints PASS/FAIL per screen and per node; exit 1 on any FAIL.

Usage:
  uv run --with playwright python -I validate_mock.py <mock-dir>/index.html --row <mock-row.json> [--shots <dir>]
  (first time on a machine: uv run --with playwright python -m playwright install chromium)

First the mock itself (scripts/tree.py validate: screens, nodes, vars) -- no browser. Then the page opens from disk
as built (feedback is off). Per SCREEN, once however many nodes show it:
  - it exists ([data-screen="<id>"]) and is not empty; its visible text is not another screen's (the "one base screen" bug);
  - no red tweak banner (a states.js selector that missed);
  - every button with `opens` is on it as data-button, and every data-button on it is one of its buttons;
  - every change (`changes`): a place change has its today element [data-change] on the screen (a removal may
    have an empty template; an addition a .mk-anchor), its <template data-change-after> when it is not a removal,
    and revealing it shows something;
  - EXISTING screens: in the default Diff view every change shows today (red) and the suggestion (green), each
    labelled, labels not on each other, nothing off the screen sideways (--shots also writes one crop per change
    with 120px of context: <screen>-<change>.png); NEW screens (tag new) carry no marks;
  - at the display's size, it reaches the frame's bottom (no dead space under a zoomed 100vh layout); a phone
    screen (`device`) is in its frame at its device size, 1:1.
Per NODE, with real clicks:
  - its screen shows, alone; exactly its highlighted button glows (none: the bar's Next glows);
  - the glow can be SEEN (the pixels change with it), and at the display's size the button is inside the window;
  - a click on the glowing button lands on the next node; the bar's Next and Back visit every node, one at a time;
  - every other button of the screen lands where the walk says, or says it is not part of the mock;
  - STILLNESS: a minute passes and nothing moves.
A test mock (test_md): every screen captured, the first has a url, some screen has an expect.
Whole page: no console errors, no missing file, nothing fetched from outside the file but /sdk/ and Google Fonts.
"""

import argparse
import pathlib
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))   # -I leaves the script's folder off the path
from build_mock import DEVICES  # noqa: E402
import tree as mock_tree  # noqa: E402
from tree import load_row  # noqa: E402

ALLOWED = ("file:", "data:", "blob:", "https://fonts.googleapis.com/", "https://fonts.gstatic.com/")
SHOWN = "(id) => { const s = document.querySelector(`[data-screen=\"${CSS.escape(id)}\"]`); return !!s && !s.hidden; }"
SCREEN = """(id) => {
  const s = document.querySelector(`[data-screen="${CSS.escape(id)}"]`);
  if (!s) return null;
  return { text: s.innerText.replace(/\\s+/g, ' ').trim(),
           picked: [...s.querySelectorAll('[aria-checked="true"], [aria-selected="true"], [aria-pressed="true"]')].map((e) => e.innerText.trim()).join('|'), els: s.getElementsByTagName('*').length,
           error: [...s.querySelectorAll('[data-mockify-error]')].map((e) => e.textContent),
           buttons: [...s.querySelectorAll('[data-button]')].map((e) => e.dataset.button),
           tbuttons: [...s.querySelectorAll('template')].flatMap((t) => [...t.content.querySelectorAll('[data-button]')].map((e) => e.dataset.button)) };
}"""


CHANGE = """({sid, cid}) => {
  const s = document.querySelector(`[data-screen="${CSS.escape(sid)}"]`), q = CSS.escape(cid);
  const t = s.querySelector(`template[data-change-after="${q}"]`);
  const els = [...s.querySelectorAll(`[data-change="${q}"]`)];
  return { els: els.length, tpl: !!t, removal: !!t && !t.innerHTML.trim(), onlyAnchor: els.length > 0 && els.every((e) => e.classList.contains('mk-anchor')) };
}"""


LAYERS = """(id) => {
  // dialogs open at once: overlays (backdrop / scrim / role=dialog) that are visible on this screen
  const s = document.querySelector(`[data-screen="${CSS.escape(id)}"]`);
  const vis = (e) => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden' && !e.closest('[hidden]');
  // a backdrop CLASS, not Tailwind's backdrop-blur / supports-[backdrop-filter] utilities (every Flowpad footer has them)
  const scrim = (e) => [...e.classList].some((t) => /backdrop|modal-bg/.test(t) && !/^backdrop-|backdrop-filter/.test(t));
  const tops = [...s.querySelectorAll('[role=dialog],[aria-modal=true],[class*="backdrop"],[class*="modal-bg"]')]
    .filter((e) => e.matches('[role=dialog],[aria-modal=true]') || scrim(e)).filter(vis);
  return tops.filter((e) => !tops.some((o) => o !== e && o.contains(e))).length;
}"""
DIFF = """([id, cid]) => {
  // the change as the reviewer sees it in the default Diff view: today (red) and the suggestion (green),
  // both on screen with room around them, each with its label, no label on another one
  const s = document.querySelector(`[data-screen="${CSS.escape(id)}"]`), q = CSS.escape(cid);
  const vis = (e) => e && e.getClientRects().length && e.getBoundingClientRect().width > 0;
  const was = [...s.querySelectorAll(`[data-change="${q}"]`)].find((e) => vis(e) && !e.classList.contains('mk-anchor'));
  const now = s.querySelector(`[data-mk-after="${q}"]`);
  const box = (e) => { if (!vis(e)) return null; const r = e.getBoundingClientRect(); return { x: r.left, y: r.top + scrollY, w: r.width, h: r.height }; };
  const labels = [...document.querySelectorAll(`.mk-dl[data-c="${q}"]`)].map((e) => e.getBoundingClientRect());
  const all = [...document.querySelectorAll('.mk-dl')].map((e) => e.getBoundingClientRect());
  const overlap = labels.some((a) => all.some((b) => b !== a && !(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top) && !(a.left === b.left && a.top === b.top)));
  return { was: box(was), now: box(now), labels: labels.length, overlap, vw: innerWidth, removal: !!was && was.classList.contains('mk-removed') };
}"""
MARKS = "(id) => document.querySelector(`[data-screen=\"${CSS.escape(id)}\"]`).querySelectorAll('[data-change],template[data-change-after]').length"
FILLS = """(id) => {
  // a full-height layout box left at the ZOOMED height (frame x zoom) ends above the frame: dead space under it
  const s = document.querySelector(`[data-screen="${CSS.escape(id)}"]`), z = +s.style.zoom || 1;
  if (z >= 1) return [];
  const top = s.getBoundingClientRect().top, shrunk = innerHeight * z;
  return [...s.querySelectorAll('*')].filter((e) => { const r = e.getBoundingClientRect(); return r.top - top <= 2 && Math.abs(r.height - shrunk) < 2; })
    .slice(0, 3).map((e) => (e.id ? '#' + e.id : e.tagName.toLowerCase() + (e.className ? '.' + String(e.className).trim().split(/\\s+/)[0] : '')));
}"""
REACH = """([id, cid]) => {
  // can the reviewer bring this change into view and see it on top? (a stretched dialog that cannot scroll fails)
  const s = document.querySelector(`[data-screen="${CSS.escape(id)}"]`), q = CSS.escape(cid);
  const el = [...s.querySelectorAll(`[data-change="${q}"]`)].find((e) => e.getClientRects().length);
  if (!el) return true;
  el.scrollIntoView({ block: 'center' });
  const r = el.getBoundingClientRect();
  if (r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth) return false;
  const x = Math.min(innerWidth - 1, Math.max(0, r.left + Math.min(r.width / 2, 20))), y = Math.min(innerHeight - 1, Math.max(0, r.top + Math.min(r.height / 2, 10)));
  const hit = document.elementFromPoint(x, y);
  return !!hit && (el.contains(hit) || hit.contains(el) || !!hit.closest('[data-mockify]'));
}"""
TOPMOST = """([id, button]) => {
  // the control a person would click for this button: the first one that is on top where it is drawn
  const els = [...document.querySelectorAll(`[data-screen="${CSS.escape(id)}"] [data-button="${CSS.escape(button)}"]`)];
  for (let i = 0; i < els.length; i++) {
    const e = els[i]; if (!e.getClientRects().length) continue;
    e.scrollIntoView({ block: 'center' });
    const r = e.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    if (hit && (e.contains(hit) || hit.contains(e))) return i;
  }
  return els.length ? 0 : -1;
}"""
WHERE = """() => {
  // everything that says where the reviewer is: the walk, the screen shown, the glow, the address
  const lit = [...document.querySelectorAll('.mk-next')], n = window.mock.current;
  return { node: n.id, hash: location.hash.slice(1), screens: [...document.querySelectorAll('[data-screen]')].filter((e) => !e.hidden).map((e) => e.dataset.screen),
           lit: lit.map((e) => e.dataset.button), inView: lit.every((e) => { const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2; return x > 0 && y > 0 && x < innerWidth && y < innerHeight; }),
           nextGlows: !!document.querySelector('[data-mockify=bar]').shadowRoot.querySelector('.next.hint') };
}"""


DISPLAY_WIDTH = 760
# A fitted screen keeps its captured width (wider than the frame) and is zoomed down to it; a phone screen
# (data-device) is its device's width, framed, at 1:1 whenever the frame fits.
FIT = """(id) => {
  const s = document.querySelector(`[data-screen="${CSS.escape(id)}"]`), scr = s.querySelector(':scope > .mk-device > .mk-screen');
  return { reflowed: parseFloat(getComputedStyle(s).width) <= innerWidth + 1, device: s.dataset.device || null,
           framed: !!scr, w: scr ? scr.offsetWidth : 0, h: scr ? scr.offsetHeight : 0, zoom: +s.style.zoom || 1,
           fits: s.getBoundingClientRect().width <= innerWidth + 1 };
}"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("page")
    ap.add_argument("--row", required=True)
    ap.add_argument("--shots", help="write one screenshot per node here (<number>-<node>.png), and one per screen at the display's size")
    ap.add_argument("--screens", help="comma-separated screen ids: check only these and their nodes (a feedback round); whole-page "
                                      "checks still run. Run the full check before the first show.")
    a = ap.parse_args()

    row = load_row(a.row)
    compiled, tree_problems = mock_tree.check(row)   # the mock first (no browser needed)
    if tree_problems:
        sys.exit("validate_mock: the mock tree has problems (scripts/tree.py validate):\n  - " + "\n  - ".join(tree_problems))
    screens, nodes = compiled["screens"], compiled["nodes"]
    if not pathlib.Path(a.page).is_file():
        sys.exit(f"validate_mock: no page at {a.page}")
    ids = [s["id"] for s in screens]
    only = set(a.screens.split(",")) if a.screens else set(ids)
    if only - set(ids):
        sys.exit(f"validate_mock: --screens names no screen: {sorted(only - set(ids))}")
    shots = pathlib.Path(a.shots) if a.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)

    problems: dict[str, list[str]] = {i: [] for i in ids}
    node_problems: dict[str, list[str]] = {n["id"]: [] for n in nodes if n["screen"] in only}
    if row.get("test_md"):   # mockify test: the current UI only, and something to check
        for s in screens:
            if str(s.get("source", "")).startswith("built"):
                problems[s["id"]].append("test mock: drawn, not captured -- the current UI does not have it")
        first = nodes[0]["screen"]
        if not next(s for s in screens if s["id"] == first).get("url"):
            problems[first].append("test mock: the first screen has no url")
        if not any(s.get("expect") for s in screens):
            problems[first].append("test mock: no screen has an expect")
    walk_problems: list[str] = []
    errors: list[str] = []
    broken: set[str] = set()    # a file the page names that is not there
    outside: set[str] = set()   # anything fetched from beyond the file

    def own(url: str) -> bool:  # off Flowpad the SDK import fails by design (feedback off)
        return "/sdk/" in url

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("console", lambda m: m.type == "error" and not own((m.location or {}).get("url", "") + m.text)
                and not m.text.startswith("Failed to load resource") and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("requestfailed", lambda r: own(r.url) or broken.add(r.url))
        page.on("response", lambda r: r.status >= 400 and not own(r.url) and broken.add(r.url))
        page.on("request", lambda r: r.url.startswith(ALLOWED) or own(r.url) or outside.add(r.url))
        page.goto(pathlib.Path(a.page).resolve().as_uri())
        try:
            page.wait_for_function("typeof window.mockifyGo === 'function' && !!window.mock", timeout=5000)
        except Exception:  # noqa: BLE001
            sys.exit("validate_mock: the journey bar did not start (is journey-bar.js the last script?)")

        def go(node_id: str) -> None:
            page.evaluate("(id) => window.mockifyGo(id)", node_id)

        def show(screen_id: str) -> bool:   # through the first node that shows it
            page.evaluate("(id) => window.mockifyGo(window.mock.firstOf(id).id)", screen_id)
            return page.evaluate(SHOWN, screen_id)

        def press(screen_id: str, button_id: str) -> str:
            """A real click on a button of the shown screen; what went wrong, or ''."""
            try:
                k = page.evaluate(TOPMOST, [screen_id, button_id])
                page.locator(f'[data-screen="{screen_id}"] [data-button="{button_id}"]').nth(max(k, 0)).click(timeout=2000)
            except Exception as e:  # noqa: BLE001 — a click that fails is the mock's problem
                return str(e).splitlines()[0]
            return ""

        seen: dict[tuple, str] = {}   # screen text and what is picked on it → the first screen with them
        for screen in screens:
            if screen["id"] not in only:
                continue
            sid, bad = screen["id"], problems[screen["id"]]
            if not show(sid):
                bad.append("no screen: no [data-screen] section for it, or it does not show")
                continue
            info = page.evaluate(SCREEN, sid)
            if info["els"] < 3 and not info["text"]:
                bad.append("the screen is empty")
            look = (info["text"], info["picked"])
            if look in seen:
                bad.append(f'same screen as "{seen[look]}" — nothing on it changed')
            seen.setdefault(look, sid)
            bad += info["error"]
            named = {b["id"] for b in screen.get("buttons") or []}
            bad += [f'data-button="{b}" is on the screen but is not one of its buttons' for b in sorted(set(info["buttons"] + info["tbuttons"]) - named)]
            for c in screen.get("changes") or []:
                cid = c.get("id")
                chk = page.evaluate(CHANGE, {"sid": sid, "cid": cid})
                if (c.get("mode") or "place") == "screen":
                    if not chk["els"]:
                        bad.append(f'change {cid} "{c.get("title")}": no [data-change="{cid}"] — mark the element that leads to the new screen, or its pin floats at the edge')
                    continue
                if not chk["els"]:
                    bad.append(f'change {cid} "{c.get("title")}": no [data-change="{cid}"] on the screen')
                elif chk["onlyAnchor"] and chk["removal"]:
                    bad.append(f'change {cid} "{c.get("title")}": nothing visible changes (an anchor with an empty template) — a behaviour with no screen goes on the summary, not here')
                elif not chk["tpl"] and not chk["removal"] and not c.get("options"):
                    bad.append(f'change {cid}: no <template data-change-after="{cid}"> (an empty one marks a removal)')
            if page.evaluate(LAYERS, sid) > 1:
                bad.append("a dialog opens over another dialog — the product closes the first one; build it over the page")
            for c in screen.get("changes") or []:
                if (c.get("mode") or "place") != "screen" and not page.evaluate(REACH, [sid, c.get("id")]):
                    bad.append(f'change {c.get("id")} "{c.get("title")}": cannot be scrolled into view or is covered — keep the dialog\'s own scrolling')
            # EXISTING vs NEW: a new screen is all new and carries no annotation; an existing screen shows
            # every change as a diff — today and the suggestion, each visible, labelled and with room around it
            if screen.get("tag") == "new":
                if page.evaluate(MARKS, sid):
                    bad.append("a NEW screen has [data-change] / <template data-change-after> marks — draw it as it would be, no annotation")
            else:
                for k, c in enumerate(screen.get("changes") or []):
                    cid = c.get("id")
                    d = page.evaluate(DIFF, [sid, cid])
                    tag = f'change {cid} "{c.get("title")}"'
                    if (c.get("mode") or "place") == "screen":
                        if not d["labels"]:
                            bad.append(f"{tag}: no diff label on the control that opens the new screen")
                        continue
                    if not d["was"] and not d["now"]:
                        bad.append(f"{tag}: neither today nor the suggestion is visible in the Diff view")
                    if d["was"] and not d["now"] and not d["removal"]:
                        bad.append(f"{tag}: today is shown but the suggestion is not — fill its <template data-change-after>")
                    if d["labels"] < (1 if d["removal"] or not d["was"] else 2):
                        bad.append(f"{tag}: its diff labels are missing (− today / + suggestion)")
                    if d["overlap"]:
                        bad.append(f"{tag}: its label sits on another change's label — leave room between changes")
                    for name, b in (("today", d["was"]), ("suggestion", d["now"])):
                        if b and (b["x"] < 0 or b["x"] + b["w"] > d["vw"] + 1):
                            bad.append(f"{tag}: the {name} version runs off the screen sideways — it needs room around it")
                    if shots and (d["was"] or d["now"]):
                        boxes = [b for b in (d["was"], d["now"]) if b]
                        x0 = min(b["x"] for b in boxes) - 120
                        y0 = min(b["y"] for b in boxes) - 120
                        x1 = max(b["x"] + b["w"] for b in boxes) + 120
                        y1 = max(b["y"] + b["h"] for b in boxes) + 120
                        page.evaluate("(y) => window.scrollTo(0, Math.max(0, y))", y0)
                        page.wait_for_timeout(150)
                        sy = page.evaluate("() => scrollY")
                        clip = {"x": max(0, x0), "y": max(0, y0 - sy), "width": min(d["vw"], x1) - max(0, x0), "height": y1 - y0}
                        try:
                            page.screenshot(path=str(shots / f"{sid}-{cid}.png"), clip=clip)
                        except Exception:  # noqa: BLE001 — a clip past the page edge: the whole screen instead
                            page.screenshot(path=str(shots / f"{sid}-{cid}.png"))
            # every button that opens something is there, and each one lands where the walk says (the glowing one: per node, below)
            for b in screen.get("buttons") or []:
                show(sid)
                want = page.evaluate("(b) => window.mock.target(b)?.id || window.mock.current.id", b["id"])
                if b["id"] not in info["buttons"] + info["tbuttons"]:
                    if b.get("opens"):
                        bad.append(f'button "{b.get("label")}": no data-button="{b["id"]}" on the screen')
                    continue
                failed = press(sid, b["id"])
                at = page.evaluate(WHERE)["node"]
                if failed:
                    bad.append(f'button "{b.get("label")}" could not be clicked: {failed}')
                elif at != want:
                    bad.append(f'button "{b.get("label")}" lands on {at}, not {want}')

        # The walk, as the reviewer does it: the glow on each node, a click on it, the bar's Next and Back.
        bar_next, bar_back = page.locator("[data-mockify=bar] .next"), page.locator("[data-mockify=bar] .back")

        def check_at(k: int, how: str) -> None:
            n, at = nodes[k], page.evaluate(WHERE)
            if n["screen"] not in only:
                return
            bad = node_problems[n["id"]]
            if (at["node"], at["hash"], at["screens"]) != (n["id"], n["id"], [n["screen"]]):
                bad.append(f"{how}: the walk is on {at['node']}, the address on {at['hash']}, the screen shown is {at['screens']} (expected {n['id']}, {n['screen']})")
            if at["lit"] != ([n["highlight"]] if n["highlight"] else []):
                bad.append(f"{how}: what glows is {at['lit'] or 'nothing'}, not {n['highlight'] or 'nothing'}")
            if at["nextGlows"] != (not n["highlight"] and k + 1 < len(nodes)):
                bad.append(f"{how}: the bar's Next {'glows' if at['nextGlows'] else 'does not glow'}")

        def glow_shows() -> bool:
            # the pixels around the control, with the glow and without it: the same picture means nobody sees it
            clip = page.evaluate('''() => { const r = document.querySelector('.mk-next')?.getBoundingClientRect(); if (!r) return null;
              const x = Math.max(0, r.left - 6), y = Math.max(0, r.top - 6), w = Math.min(innerWidth, r.right + 6) - x, h = Math.min(innerHeight, r.bottom + 6) - y;
              return w > 0 && h > 0 ? { x, y, width: w, height: h } : null; }''')
            if not clip:
                return False
            with_glow = page.screenshot(clip=clip, animations="disabled")
            page.evaluate("() => { window.__lit = document.querySelector('.mk-next'); window.__lit.classList.remove('mk-next'); }")
            without = page.screenshot(clip=clip, animations="disabled")
            page.evaluate("() => window.__lit.classList.add('mk-next')")
            return with_glow != without

        page.evaluate("() => window.mock.reset()")
        for k, n in enumerate(nodes):
            check_at(k, "Next")
            if n["screen"] in only:
                if shots:
                    page.evaluate("() => window.scrollTo(0, 0)")
                    page.screenshot(path=str(shots / f"{n['num']}-{n['id']}.png"))
                if n["highlight"]:
                    if not glow_shows():
                        node_problems[n["id"]].append(f"the glow on {n['highlight']} cannot be seen (cut off or covered)")
                    failed = press(n["screen"], n["highlight"])
                    at = page.evaluate(WHERE)["node"]
                    if failed or at != nodes[k + 1]["id"]:
                        node_problems[n["id"]].append(failed or f"the glowing button lands on {at}, not {nodes[k + 1]['id']}")
                    go(n["id"])
            if k + 1 < len(nodes):
                bar_next.click()
        for k in range(len(nodes) - 1, -1, -1):
            check_at(k, "Back")
            if k:
                bar_back.click()
        if not bar_back.is_disabled():
            walk_problems.append("Back is on at the first node")

        # Stillness: on a clock of our own, a minute passes on every node and nothing may move.
        still = browser.new_page(viewport={"width": 1440, "height": 900})
        still.clock.install()
        still.goto(pathlib.Path(a.page).resolve().as_uri())
        for n in nodes:
            still.evaluate("(id) => window.mockifyGo(id)", n["id"])
            still.clock.fast_forward(60_000)
            at = still.evaluate(WHERE)
            if (at["node"], at["screens"]) != (n["id"], [n["screen"]]):
                walk_problems.append(f"{n['id']} moved by itself, to {at['node']} ({at['screens']}) -- nothing moves without a click or a key")
        still.close()

        # The Flowpad display is about half a screen. A screen that reflows into it (laid out at the frame's
        # width instead of the captured one) loses its layout — the reviewer sees a near-empty page.
        page.set_viewport_size({"width": DISPLAY_WIDTH, "height": 700})
        for screen in screens:
            sid = screen["id"]
            if sid not in only:
                continue
            if not show(sid):
                continue
            fit = page.evaluate(FIT, sid)
            device = screen["device"]
            if device in DEVICES:
                w, h = DEVICES[device]
                if not fit["framed"] or fit["device"] != device:
                    problems[sid].append(f"device {device}: the screen is not in its device frame — rebuild with build_mock.py")
                elif (fit["w"], fit["h"]) != (w, h):
                    problems[sid].append(f"device {device}: the screen is {fit['w']}x{fit['h']}, not {w}x{h}")
                elif fit["zoom"] != 1 or not fit["fits"]:
                    problems[sid].append(f"device {device}: shown at zoom {fit['zoom']:.2f}, not 1:1, in a {DISPLAY_WIDTH}px display")
            elif fit["reflowed"]:
                problems[sid].append(f"at the display's width ({DISPLAY_WIDTH}px) the screen reflows instead of "
                                     "scaling — build with --width <capture width>")
            # dead space: the zoomed screen's own 100vh layout must still reach the frame's bottom
            short = page.evaluate(FILLS, sid)
            if short:
                problems[sid].append(f"dead space under the screen: {', '.join(short)} keep the zoomed 100vh height and end "
                                     "above the frame — rebuild with build_mock.py (its fit stretches them; window.mockifyFit)")
            if shots:
                page.screenshot(path=str(shots / f"display-{sid}.png"))
        for n in nodes:   # and in that window the reviewer still sees what to press
            if n["screen"] in only and n["highlight"]:
                go(n["id"])
                at = page.evaluate(WHERE)
                if at["lit"] and not at["inView"]:
                    node_problems[n["id"]].append(f"at the display's width ({DISPLAY_WIDTH}px) the glowing button is outside the window")
                elif not at["lit"] and not at["nextGlows"]:
                    node_problems[n["id"]].append(f"at the display's width ({DISPLAY_WIDTH}px) nothing glows: the button is hidden and so is the hint on Next")
        browser.close()

    page_problems = ([f"walk: {m}" for m in walk_problems] + [f"console: {m}" for m in errors[:10]] + [f"missing file: {u}" for u in sorted(broken)[:10]]
                     + [f"fetched from outside the file: {u}" for u in sorted(outside)[:10]])
    for name, bad in [*((i, problems[i]) for i in ids if i in only), *((f"{n['num']} {n['id']}", node_problems[n["id"]]) for n in nodes if n["screen"] in only)]:
        print(("FAIL " if bad else "PASS ") + name)
        for p in bad:
            print("     - " + p)
    for p in page_problems:
        print("PAGE - " + p)
    failed = bool(page_problems) or any(problems.values()) or any(node_problems.values())
    print("FAIL" if failed else "PASS")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
