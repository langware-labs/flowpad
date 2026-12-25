"""Flowpad's own browsers on this computer: which there are, where each keeps its files, making and deleting one.

A managed driver (``BrowserDriverSpec.managed``) comes with ONE browser, on the profile its config names,
and any number a person makes (:func:`create_browser`). Every one is named by its id and has a folder of
its own — its window's ``state.json``, start lock and log, and its profile:

    browser/                                  the internal driver's own
    browser/drivers/<driver>/                 another driver's own
    browser/drivers/<driver>/browsers/<name>/ one that was made: ``browser.json`` says what it is

    own = find("canary:chrome_debug-burner")   # None: this computer has no such browser

An id that names none of them is no browser: nothing here answers with another one.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import unicodedata
from pathlib import Path
from typing import NamedTuple, Optional

from flow_sdk.core import browser_drivers
from flow_sdk.schema.data_spec.browser_driver_spec import (
    BrowserDriverSpec,
    BrowserSpec,
    MadeBrowserSpec,
    parse_browser_id,
)

logger = logging.getLogger(__name__)

#: A profile is a folder name of Flowpad's own — never a path, never a real user profile.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
_RECORD = "browser.json"
_DEFAULT = "default"


class OwnBrowser(NamedTuple):
    """One of Flowpad's own browsers, and where it lives."""

    driver: str
    #: Its profile's name, unique in its driver.
    name: str
    #: The browser app it runs, by ``browser_profiles`` id.
    app: str
    folder: Path
    profile: Path
    #: The port the driver's config pins, or None when each start takes a free one.
    port: Optional[int] = None
    #: What it was made as; None for the one its driver comes with.
    made: Optional[MadeBrowserSpec] = None

    @property
    def profile_id(self) -> str:
        """The profile half of its id."""
        return f"{self.driver}-{self.name}"

    @property
    def id(self) -> str:
        return f"{self.app}:{self.profile_id}"


def base_dir() -> Path:
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    return get_instance_settings().instance_dir / "browser"


def _home(driver: str) -> Path:
    """The driver's own folder: the internal driver keeps the shared ``browser/`` one."""
    return base_dir() if driver == browser_drivers.INTERNAL else base_dir() / "drivers" / driver


def _made_dir(driver: str) -> Path:
    return _home(driver) / "browsers"


def _app_of(spec: BrowserDriverSpec, config: dict[str, str]) -> str:
    """The app the driver's config names, else the first of its ``apps`` installed here, else the first."""
    from flow_sdk.core.browser_profiles import app_binary  # noqa: PLC0415

    return config.get("app") or next((app for app in spec.apps if app_binary(app)), "") or next(iter(spec.apps), "")


def main_browser(driver: str) -> Optional[OwnBrowser]:
    """The browser a managed driver comes with; None for a driver that owns no window."""
    spec = browser_drivers.get(driver)
    if spec is None or not spec.managed:
        return None
    config = browser_drivers.read_config(driver)
    home, name, port = _home(driver), config.get("profile") or _DEFAULT, config.get("port") or ""
    # ``default`` is the folder the window always used.
    profile = home / "profile" if name == _DEFAULT else home / "profiles" / name
    return OwnBrowser(driver, name, _app_of(spec, config), home, profile, port=int(port) if port.isdigit() else None)


def _read(driver: str, name: str) -> Optional[OwnBrowser]:
    folder = _made_dir(driver) / name
    if not _NAME.fullmatch(name):
        return None
    try:
        made = MadeBrowserSpec.model_validate_json((folder / _RECORD).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("[browser] %s could not be read: %s", folder / _RECORD, exc)
        return None
    return OwnBrowser(driver, name, made.app, folder, folder / "profile", made=made)


def of_driver(driver: str) -> list[OwnBrowser]:
    """The driver's browsers: the one it comes with, then those made here, oldest first."""
    main = main_browser(driver)
    if main is None:
        return []
    made = (_read(driver, path.name) for path in _made_dir(driver).glob("*/"))
    return [main, *sorted((own for own in made if own), key=lambda own: (own.made.created, own.name))]  # type: ignore[union-attr]


def find(browser: object) -> Optional[OwnBrowser]:
    """The browser an id names, when it is one of Flowpad's own and is on this computer; else None."""
    main = main_browser(browser_drivers.driver_of(browser))
    if main is None:
        return None
    name = parse_browser_id(browser)[1].removeprefix(f"{main.driver}-")
    return main if name == main.name else _read(main.driver, name)


# ── making and deleting one ────────────────────────────────────────────────


def _folder_name(name: str, taken: set[str]) -> str:
    """The profile name for a browser called ``name``: its Latin letters and digits, numbered when taken."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    stem = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:32].strip("-") or "browser"
    return next(one for one in (stem, *(f"{stem}-{n}" for n in range(2, len(taken) + 3))) if one not in taken)


def create_browser(name: str, app: str = "") -> BrowserSpec:
    """Make a browser of Flowpad's own called ``name``, with an empty profile of its own, and answer it as the
    list shows it. It is not opened and not selected. ``app``: the browser app it runs (``chrome``, ``edge``…);
    none: the one Flowpad's own browser runs, else the first the driver can run that is installed here.
    Raises ``ValueError`` for a name one of Flowpad's own has and an app that cannot be used."""
    from flow_sdk.capsules.atomic import atomic_write  # noqa: PLC0415
    from flow_sdk.core.browser_profiles import app_binary  # noqa: PLC0415
    from flow_sdk.instances.atomic import locked  # noqa: PLC0415
    from flow_sdk.instances.model import utc_now_iso  # noqa: PLC0415

    name = " ".join(name.split())
    if not name:
        raise ValueError("a browser needs a name")
    spec = next((one for one in browser_drivers.list_drivers() if one.managed and one.listed), None)
    main = main_browser(spec.name) if spec is not None else None
    if spec is None or main is None:
        raise ValueError("no browser of Flowpad's own can be made on this computer")
    browser_drivers.check_config(spec.name, {"app": app})
    wanted = (app,) if app else tuple(dict.fromkeys((main.app, *spec.apps)))
    runs = next((one for one in wanted if app_binary(one)), "")
    if not runs:
        raise ValueError(f"none of these is installed: {', '.join(wanted)}")
    home = _made_dir(spec.name)
    # The name is checked and the folder taken in one go: of two made at once with one name, one is refused.
    with locked(home / "create.lock"):
        # Among Flowpad's own: a profile of the person's own is a browser of theirs, whatever it is called.
        same = next((row for row in browser_drivers.list_browsers() if row.name.casefold() == name.casefold()), None)
        if same is not None:
            raise ValueError(f"there is already a browser called {same.name!r} ({same.id})")
        folder = _folder_name(name, {_DEFAULT, main.name, *(path.name for path in home.iterdir())})
        made = MadeBrowserSpec(name=name, app=runs, created=utc_now_iso())
        atomic_write(home / folder / _RECORD, made.model_dump_json(indent=2).encode())
    browser_drivers.changed()
    return next(row for row in browser_drivers.list_browsers() if row.id == f"{runs}:{spec.name}-{folder}")


async def delete_browser(browser: str) -> str:
    """Delete a browser made here: its window is closed, its tabs are let go, and its profile — the sign-ins made
    in it — is gone for good, with everything this machine kept about it. Selected, it leaves nothing selected.
    Answers its id. Raises ``ValueError`` for any other browser and ``AgentBrowserError`` for a window that
    does not close; then nothing is deleted."""
    from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415
    from flow_sdk.core import agent_browser, browser_tabs  # noqa: PLC0415

    own = await asyncio.to_thread(find, browser)
    if own is None:
        raise ValueError(f"{browser!r} is not one of Flowpad's own browsers on this computer")
    if own.made is None:
        raise ValueError(f"{own.id} comes with Flowpad and cannot be deleted")
    await asyncio.to_thread(agent_browser.stop, own.id)
    for row in await BrowserTab.get_all({"browser": own.id}) or []:
        await browser_tabs.let_go(row)
    await asyncio.to_thread(_forget, own)
    return own.id


def _forget(own: OwnBrowser) -> None:
    from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415

    # The record goes last: a profile that could not be removed is still a browser that can be deleted again.
    if own.profile.exists():
        shutil.rmtree(own.profile)
    shutil.rmtree(own.folder)
    said = browser_drivers.save({
        **browser_drivers.kept_about(own.id, dict.fromkeys(browser_drivers.BROWSER_PREFS)),
        **({browser_choice.PREF_SELECTED: ""} if browser_choice.selected_browser() == own.id else {}),
    })
    if not said:
        browser_drivers.changed()
