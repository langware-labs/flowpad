"""Flow CLI package."""

# `flow_cli` is imported lazily, inside `cli_main`. Importing it here pulled the
# whole CLI — flow_cli -> journey -> graph_workflow_manager -> capabilities,
# ~210ms — into EVERY importer of anything under `flow_sdk.cli`, including
# `server/app.py` reading two config values and three `instance_settings`
# modules reading `app_config`. The console-script entry point
# (`flow = "flow_sdk.cli:cli_main"`) resolves the attribute at call time, so
# only the people who never wanted the CLI stop paying for it.
#
# INTERIM, not the fix: the real problem is that `flow_sdk.cli` is also the
# app's config/auth store (`config_manager`, `app_config`, `auth/`), so ~60
# non-CLI runtime sites import through this package and several already carry
# hand-written `# noqa: PLC0415` cycle-dodges. Moving that content to a neutral
# leaf would let this package import `flow_cli` eagerly again.

__all__ = ["cli_main", "utf8_stdio"]


def utf8_stdio() -> None:
    """Make redirected stdio UTF-8, so no CLI input or output can break on a character.

    Windows hands a stream that is not a console the ANSI code page (cp1252), and
    the first character outside it raised: ``flow connect`` died printing its own
    enrollment code (the QR's block glyphs) whenever its output was piped,
    redirected, scripted or sent over ssh. Input was worse, because it did not
    raise: Claude Code pipes its UTF-8 hook payload into ``flow hooks report``, and
    cp1252 with Windows' ``surrogateescape`` turned Hebrew into mojibake with lone
    surrogates (ם = D7 9D → ``\\udc9d``) that no response can encode. A console
    already speaks Unicode and is left alone; ``errors="replace"`` keeps a peer
    that is not UTF-8 from failing.
    """
    import sys

    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is None or stream.isatty():
            continue
        if (getattr(stream, "encoding", "") or "").lower().replace("-", "") == "utf8":
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def cli_main() -> None:
    """Entry point for the installed ``flow`` console script.

    Boot progress first, the CLI second. `flow start` under the desktop app is
    a startup stage of its own — the CLI import, then migrations, then the
    monitor spawn — and the app's startup gate reads this process's stdout for
    evidence that the stage is still moving. The CLI import is the slow part on
    a weak machine, so the reporter starts before that import, not inside it.
    Off unless the launcher asked (FLOWPAD_BOOT_PROGRESS=1): a terminal user
    sees no extra lines.

    A process hook report never reaches that import (``process_hook_report``).
    """
    import sys

    utf8_stdio()

    from .process_hook_report import run_from_argv

    exit_code = run_from_argv(sys.argv[1:])
    if exit_code is not None:
        sys.exit(exit_code)

    from flow_sdk.boot_progress import start_if_requested

    start_if_requested(sys.stdout)

    from flow_sdk.instance_settings.cookie_gate import install_gate_opener

    install_gate_opener()

    from .flow_cli import cli_main as _cli_main

    _cli_main()
