"""The browsers installed on THIS machine, their profiles, and opening a URL in one.

Backs the terminal link menu's "Open in ▸" submenu. Both halves have to run on
the backend: a web page (Electron included) can neither enumerate browser
profiles nor pick one to open a link in.

Cross-platform by data, not by branches: ``CATALOG`` says where each browser
keeps its profile list and how it is launched on macOS / Windows / Linux; the
code only knows the two profile-list formats (Chromium's ``Local State`` JSON,
Firefox's ``profiles.ini``) and the three launch shapes.

A browser is listed only when BOTH its profile list and its executable are
found — a ``Local State`` left behind by an uninstalled browser offers nothing.
Nothing is cached: the files are a few KB and a profile added a minute ago
should show up on the next right-click.
"""

from __future__ import annotations

import configparser
import json
import logging
import os
import plistlib
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlsplit

from pydantic import ConfigDict

from flow_sdk.config import PLATFORM_DARWIN, PLATFORM_WIN32
from flow_sdk.schema.data_spec.spec import DataSpec

logger = logging.getLogger(__name__)

OsName = Literal["mac", "windows", "linux"]
# The system-wide app folder; ~/Applications is tried after it.
MAC_APPLICATIONS = Path("/Applications")
BrowserKind = Literal["chromium", "firefox"]


class BrowserDef(DataSpec):
    """One catalog row. Paths are relative to the per-OS base named in the field."""

    id: str
    name: str
    kind: BrowserKind
    # macOS: the .app name (looked up in /Applications and ~/Applications) and
    # the profile root under ~/Library/Application Support.
    mac_app: str
    mac_roots: tuple[str, ...]
    # Windows: the App Paths registry key, then install paths tried under
    # %PROGRAMFILES%, %PROGRAMFILES(X86)% and %LOCALAPPDATA%; profile roots under
    # %LOCALAPPDATA% (Chromium) or %APPDATA% (Firefox).
    win_app_path_key: Optional[str]
    win_exes: tuple[str, ...]
    win_roots: tuple[str, ...]
    # Linux: executables looked up on PATH; profile roots under $HOME (distro
    # packages, then snap and flatpak, which keep their profiles elsewhere).
    linux_bins: tuple[str, ...]
    linux_roots: tuple[str, ...]


CATALOG: tuple[BrowserDef, ...] = (
    BrowserDef(
        id="chrome",
        name="Google Chrome",
        kind="chromium",
        mac_app="Google Chrome",
        mac_roots=("Google/Chrome",),
        win_app_path_key="chrome.exe",
        win_exes=("Google/Chrome/Application/chrome.exe",),
        win_roots=("Google/Chrome/User Data",),
        linux_bins=("google-chrome", "google-chrome-stable"),
        linux_roots=(".config/google-chrome", ".var/app/com.google.Chrome/config/google-chrome"),
    ),
    BrowserDef(
        id="edge",
        name="Microsoft Edge",
        kind="chromium",
        mac_app="Microsoft Edge",
        mac_roots=("Microsoft Edge",),
        win_app_path_key="msedge.exe",
        win_exes=("Microsoft/Edge/Application/msedge.exe",),
        win_roots=("Microsoft/Edge/User Data",),
        linux_bins=("microsoft-edge", "microsoft-edge-stable"),
        linux_roots=(".config/microsoft-edge", ".var/app/com.microsoft.Edge/config/microsoft-edge"),
    ),
    BrowserDef(
        id="brave",
        name="Brave",
        kind="chromium",
        mac_app="Brave Browser",
        mac_roots=("BraveSoftware/Brave-Browser",),
        win_app_path_key="brave.exe",
        win_exes=("BraveSoftware/Brave-Browser/Application/brave.exe",),
        win_roots=("BraveSoftware/Brave-Browser/User Data",),
        linux_bins=("brave-browser", "brave"),
        linux_roots=(
            ".config/BraveSoftware/Brave-Browser",
            ".var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser",
            "snap/brave/current/.config/BraveSoftware/Brave-Browser",
        ),
    ),
    BrowserDef(
        id="chromium",
        name="Chromium",
        kind="chromium",
        mac_app="Chromium",
        mac_roots=("Chromium",),
        # Chromium's exe is also chrome.exe, so the App Paths key would name
        # Google Chrome — only the install path identifies it.
        win_app_path_key=None,
        win_exes=("Chromium/Application/chrome.exe",),
        win_roots=("Chromium/User Data",),
        linux_bins=("chromium", "chromium-browser"),
        linux_roots=(
            ".config/chromium",
            "snap/chromium/common/chromium",
            ".var/app/org.chromium.Chromium/config/chromium",
        ),
    ),
    BrowserDef(
        id="firefox",
        name="Firefox",
        kind="firefox",
        mac_app="Firefox",
        mac_roots=("Firefox",),
        win_app_path_key="firefox.exe",
        win_exes=("Mozilla Firefox/firefox.exe",),
        win_roots=("Mozilla/Firefox",),
        linux_bins=("firefox",),
        linux_roots=(
            ".mozilla/firefox",
            "snap/firefox/common/.mozilla/firefox",
            ".var/app/org.mozilla.firefox/.mozilla/firefox",
        ),
    ),
)


class BrowserProfile(DataSpec):
    """``id`` is what the launch names: the profile DIRECTORY for Chromium
    (``Profile 1``), the profile NAME for Firefox (``-P`` takes the name)."""

    id: str
    name: str
    email: Optional[str] = None
    #: ISO times read off the profile's folder; None where the OS keeps none (Linux has no
    #: creation time) or the profile never browsed.
    created: Optional[str] = None
    last_used: Optional[str] = None


class Browser(DataSpec):
    id: str
    name: str
    profiles: list[BrowserProfile]


class BrowserProfiles(DataSpec):
    """``GET /api/v1/browser-profiles``."""

    browsers: list[Browser]


class ProfileChoice(DataSpec):
    """One profile of one browser — where a page the backend opens (e.g. cloud sign-in) should land."""

    model_config = ConfigDict(frozen=True)

    browser: str
    profile: str


class OpenInProfileRequest(DataSpec):
    """``POST /api/v1/browser-profiles/open``."""

    browser: str
    profile: str
    url: str


class BrowserProfileError(Exception):
    """A refused open. ``code`` goes into the failure envelope."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def current_os() -> OsName:
    if sys.platform == PLATFORM_DARWIN:
        return "mac"
    if sys.platform == PLATFORM_WIN32:
        return "windows"
    return "linux"


# ---------------------------------------------------------------------------
# Profile lists
# ---------------------------------------------------------------------------


def _profile_roots(browser: BrowserDef, os_name: OsName) -> list[Path]:
    home = Path.home()
    if os_name == "mac":
        return [home / "Library/Application Support" / r for r in browser.mac_roots]
    if os_name == "windows":
        env = "APPDATA" if browser.kind == "firefox" else "LOCALAPPDATA"
        base = os.environ.get(env)
        return [Path(base) / r for r in browser.win_roots] if base else []
    return [home / r for r in browser.linux_roots]


def _profile_sort_key(profile: BrowserProfile) -> tuple[int, int, str]:
    # Chromium's own order: Default, then Profile 1, 2, … 10 numerically.
    if profile.id == "Default":
        return (0, 0, "")
    head, _, num = profile.id.rpartition(" ")
    return (1, int(num), head) if num.isdigit() else (2, 0, profile.id)


#: How far :func:`probe_chromium_profiles` looks: Chromium numbers its folders and leaves gaps.
_PROBED_PROFILES = 64


def _stamp(path: Path, field: str) -> Optional[str]:
    """One time of ``path`` as ISO UTC; None when the path or the field is not there."""
    try:
        stamp = getattr(path.stat(), field, None)
    except OSError:
        return None
    return datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat(timespec="seconds") if stamp else None


def folder_times(folder: Path, history: Path) -> dict[str, Optional[str]]:
    """``created`` (the folder's birth time; Linux keeps none) and ``last_used`` (``history``'s
    modified time — a Chromium profile rewrites its ``History`` whenever it browses)."""
    return {"created": _stamp(folder, "st_birthtime"), "last_used": _stamp(history, "st_mtime")}


def _chromium_profile(root: Path, folder: str, name: str = "", email: Optional[str] = None) -> BrowserProfile:
    return BrowserProfile(id=folder, name=name or folder, email=email, **folder_times(root / folder, root / folder / "History"))


def probe_chromium_profiles(root: Path) -> list[BrowserProfile]:
    """The profiles under ``root`` found by their folders alone, named by folder id. For a root
    whose ``Local State`` this process may not read (macOS privacy): asking about one named
    folder is still answered there, listing the root is not."""
    folders = ["Default", *(f"Profile {n}" for n in range(1, _PROBED_PROFILES + 1))]
    return [_chromium_profile(root, folder) for folder in folders if (root / folder).is_dir()]


def last_used_profile(root: Path) -> str:
    """``<root>/Local State`` → ``profile.last_used``, the folder of the profile the browser used last;
    ``Default`` when it names none (a folder not started yet)."""
    try:
        state = json.loads((root / "Local State").read_text(encoding="utf-8"))
        return str(state["profile"]["last_used"] or "Default")
    except (OSError, ValueError, KeyError, TypeError):
        return "Default"


def read_chromium_profiles(root: Path) -> list[BrowserProfile]:
    """``<root>/Local State`` → ``profile.info_cache``; ``[]`` when absent or unreadable."""
    try:
        state = json.loads((root / "Local State").read_text(encoding="utf-8"))
        cache = state["profile"]["info_cache"]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("browser_profiles: unreadable %s: %s", root / "Local State", exc)
        return []
    if not isinstance(cache, dict):
        return []
    profiles = [
        _chromium_profile(root, d, str(info.get("name") or d), info.get("user_name") or None)
        for d, info in cache.items()
        if isinstance(info, dict)
    ]
    return sorted(profiles, key=_profile_sort_key)


def read_firefox_profiles(root: Path) -> list[BrowserProfile]:
    """``<root>/profiles.ini`` → one profile per ``[ProfileN]`` section."""
    ini = root / "profiles.ini"
    if not ini.is_file():
        return []
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(ini, encoding="utf-8")
    except (OSError, configparser.Error) as exc:
        logger.warning("browser_profiles: unreadable %s: %s", ini, exc)
        return []
    return [
        BrowserProfile(id=parser[s]["Name"], name=parser[s]["Name"])
        for s in parser.sections()
        if s.startswith("Profile") and parser[s].get("Name")
    ]


def _read_profiles(browser: BrowserDef, os_name: OsName) -> list[BrowserProfile]:
    read = read_firefox_profiles if browser.kind == "firefox" else read_chromium_profiles
    for root in _profile_roots(browser, os_name):
        if profiles := read(root):
            return profiles
    return []


# ---------------------------------------------------------------------------
# Executables
# ---------------------------------------------------------------------------


def _windows_app_path(key: str) -> Optional[str]:
    """The registry's ``App Paths\\<exe>`` default value (HKCU, then HKLM)."""
    import winreg  # noqa: PLC0415 — Windows-only module

    sub = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{key}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, sub) as k:
                value, _ = winreg.QueryValueEx(k, "")
        except OSError:
            continue
        if value:
            return str(value).strip('"')
    return None


#: Chrome's nightly channel. Not in ``CATALOG``: it is a browser a driver may RUN on a profile of
#: Flowpad's own, never one whose profiles are offered for opening a link.
CANARY = BrowserDef(
    id="canary",
    name="Google Chrome Canary",
    kind="chromium",
    mac_app="Google Chrome Canary",
    mac_roots=("Google/Chrome Canary",),
    win_app_path_key=None,
    win_exes=("Google/Chrome SxS/Application/chrome.exe",),
    win_roots=("Google/Chrome SxS/User Data",),
    linux_bins=("google-chrome-canary", "google-chrome-unstable"),
    linux_roots=(".config/google-chrome-canary", ".config/google-chrome-unstable"),
)


def app_def(app_id: str) -> Optional[BrowserDef]:
    """The browser app ``app_id`` names — a catalog row, or :data:`CANARY`."""
    return next((b for b in (*CATALOG, CANARY) if b.id == app_id), None)


def app_binary(app_id: str, os_name: Optional[OsName] = None) -> Optional[str]:
    """The program to run for ``app_id`` (on macOS the binary INSIDE the ``.app``), or None when it
    is not installed here."""
    browser = app_def(app_id)
    if browser is None:
        return None
    os_name = os_name or current_os()
    found = find_executable(browser, os_name)
    if found and os_name == "mac":
        binary = Path(found) / "Contents" / "MacOS" / browser.mac_app
        return str(binary) if binary.is_file() else None
    return found


def find_executable(browser: BrowserDef, os_name: OsName) -> Optional[str]:
    """What the launch runs: the ``.app`` path on macOS, the executable elsewhere."""
    if os_name == "mac":
        for apps in (MAC_APPLICATIONS, Path.home() / "Applications"):
            app = apps / f"{browser.mac_app}.app"
            if app.is_dir():
                return str(app)
        return None
    if os_name == "windows":
        if browser.win_app_path_key:
            found = _windows_app_path(browser.win_app_path_key)
            if found and Path(found).is_file():
                return found
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if not base:
                continue
            for rel in browser.win_exes:
                exe = Path(base) / rel
                if exe.is_file():
                    return str(exe)
        return None
    for name in browser.linux_bins:
        if found := shutil.which(name):
            return found
    return None


# ---------------------------------------------------------------------------
# The two verbs
# ---------------------------------------------------------------------------


def default_browser_name() -> str:
    """What the browser this computer opens links in is called; "" when it cannot be told. Starts nothing."""
    try:
        return {"mac": _mac_default_browser, "windows": _windows_default_browser, "linux": _linux_default_browser}[current_os()]()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        logger.debug("the default browser could not be told: %s", type(e).__name__)
        return ""


def _mac_default_browser() -> str:
    """The app that handles ``https`` for this person; Safari until they choose another."""
    kept = Path.home() / "Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist"
    handlers = plistlib.loads(kept.read_bytes()).get("LSHandlers", []) if kept.is_file() else []
    wanted = next((str(h.get("LSHandlerRoleAll") or "") for h in handlers if h.get("LSHandlerURLScheme") == "https"), "")
    if wanted.lower() in ("", "com.apple.safari"):
        return "Safari"
    for info in (p for apps in (MAC_APPLICATIONS, Path.home() / "Applications") for p in apps.glob("*.app/Contents/Info.plist")):
        try:
            if str(plistlib.loads(info.read_bytes()).get("CFBundleIdentifier", "")).lower() == wanted.lower():
                return info.parents[1].stem
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
    return ""


def _windows_default_browser() -> str:  # pragma: no cover — the registry is Windows' own
    import winreg  # noqa: PLC0415

    choice = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, choice) as key:
        program = winreg.QueryValueEx(key, "ProgId")[0]
    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{program}\Application") as key:
        return str(winreg.QueryValueEx(key, "ApplicationName")[0])


def _linux_default_browser() -> str:
    if shutil.which("xdg-settings") is None:
        return ""
    ran = subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True, text=True, check=True)
    program = ran.stdout.strip().removesuffix(".desktop")
    return next((b.name for b in CATALOG if program in b.linux_bins), "")


def list_browser_profiles() -> BrowserProfiles:
    os_name = current_os()
    browsers = []
    for browser in CATALOG:
        profiles = _read_profiles(browser, os_name)
        if profiles and find_executable(browser, os_name):
            browsers.append(Browser(id=browser.id, name=browser.name, profiles=profiles))
    return BrowserProfiles(browsers=browsers)


class ExtensionProfile(DataSpec):
    """One browser profile and whether a given extension is installed in it."""

    browser: str
    #: The browser's catalog id (``chrome``), where ``browser`` is its name for a person.
    browser_id: str = ""
    profile: BrowserProfile
    installed: bool


class ExtensionScan(DataSpec):
    """``denied``: a browser's profile list exists but this process may not read it
    (macOS privacy), so its profiles are known by their folders only — not by name."""

    profiles: list[ExtensionProfile]
    denied: bool = False


def scan_extension(extension_id: str) -> ExtensionScan:
    """Every Chromium profile on this machine, and whether ``extension_id`` is installed in
    it (``<profile>/Extensions/<id>`` exists)."""
    os_name = current_os()
    found: list[ExtensionProfile] = []
    denied = False
    for browser in CATALOG:
        if browser.kind == "firefox":
            continue
        for root in _profile_roots(browser, os_name):
            if not (root / "Local State").exists():
                continue
            profiles = read_chromium_profiles(root) if os.access(root / "Local State", os.R_OK) else []
            if not profiles:
                # The names are unknown; the folders still say which profiles there are.
                denied = True
                profiles = probe_chromium_profiles(root)
            if not profiles:
                continue
            for profile in profiles:
                installed = (root / profile.id / "Extensions" / extension_id).is_dir()
                found.append(ExtensionProfile(browser=browser.name, browser_id=browser.id, profile=profile, installed=installed))
            break
    return ExtensionScan(profiles=found, denied=denied)


def launch_argv(kind: BrowserKind, target: str, profile_id: str, url: str, os_name: OsName) -> list[str]:
    """The command line, as a list — never a shell string, so a URL is one argument whatever it
    contains. No ``url`` opens the profile's own window."""
    if kind == "firefox":
        args = ["-P", profile_id, *(("-new-tab", url) if url else ())]
    else:
        args = [f"--profile-directory={profile_id}", *((url,) if url else ())]
    return os_argv(target, args, os_name)


def os_argv(target: str, args: list[str], os_name: OsName) -> list[str]:
    """Start the browser at ``target`` with ``args``, as each OS does it. A browser already running
    on the same profile folder takes the launch over and opens a window; on macOS that does not
    always bring it to the front (``agent_browser._bring_to_front`` raises it by pid)."""
    if os_name == "mac":
        # -n: without it `open` hands the args to nothing when the app is
        # already running; with it the browser forwards them to its live window.
        return ["open", "-na", target, "--args", *args]
    return [target, *args]


def _check_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or any(c.isspace() for c in url):
        raise BrowserProfileError("BAD_URL", f"only http(s) links open in a browser profile: {url!r}")


def _installed(browser_id: str) -> tuple[BrowserDef, OsName, str]:
    """The catalog's browser, this OS and its executable. Raises ``BrowserProfileError``."""
    browser = next((b for b in CATALOG if b.id == browser_id), None)
    if browser is None:
        raise BrowserProfileError("UNKNOWN_BROWSER", f"unknown browser: {browser_id!r}")
    os_name = current_os()
    target = find_executable(browser, os_name)
    if target is None:
        raise BrowserProfileError("NOT_INSTALLED", f"{browser.name} is not installed")
    return browser, os_name, target


def open_in_profile(req: OpenInProfileRequest) -> None:
    """Open ``req.url`` in that browser's profile.

    Everything the request names is checked against what is on disk NOW: the
    browser must be in the catalog and installed, the profile in its current list.
    """
    from flow_sdk.server.launch import start_detached_process  # noqa: PLC0415 — keeps core free of server at import

    _check_url(req.url)
    browser, os_name, target = _installed(req.browser)
    if req.profile not in {p.id for p in _read_profiles(browser, os_name)}:
        raise BrowserProfileError("UNKNOWN_PROFILE", f"{browser.name} has no profile {req.profile!r}")
    logger.info("browser_profiles: open %s profile=%s", browser.id, req.profile)
    start_detached_process(launch_argv(browser.kind, target, req.profile, req.url, os_name))


def open_profile(browser_id: str, profile_id: str, url: str = "") -> None:
    """Bring up that browser profile's own window, on ``url`` when given. The profile's folder
    must exist: a browser asked for a profile it does not have creates one."""
    from flow_sdk.server.launch import start_detached_process  # noqa: PLC0415 — keeps core free of server at import

    if url:
        _check_url(url)
    browser, os_name, target = _installed(browser_id)
    # The folder is asked for, not the browser's profile list: that list is unreadable where the
    # OS keeps another app's data private, a named folder is still answered.
    plain = profile_id and Path(profile_id).name == profile_id
    if not plain or not any((root / profile_id).is_dir() for root in _profile_roots(browser, os_name)):
        raise BrowserProfileError("UNKNOWN_PROFILE", f"{browser.name} has no profile {profile_id!r}")
    logger.info("browser_profiles: open %s profile=%s", browser.id, profile_id)
    start_detached_process(launch_argv(browser.kind, target, profile_id, url, os_name))
