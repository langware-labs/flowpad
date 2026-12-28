"""DesktopActionsMixin — desktop/OS interaction actions for ComputeNode."""

from __future__ import annotations

import json
import logging
import os
import platform
import sys
from typing import Optional

from flow_sdk.builtin.faas.system_profile_types import SystemProfile
from flow_sdk import config as flow_config
from flow_sdk.flowpad_types.machine_status import ExecutionEnvironmentStatus, MachineStatus
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse


def _app_launcher(path: str, backend: str) -> Optional[str]:
    """For an ``app.html`` that opens on something (``opened_on``): a one-line page that sends the browser to
    ``file://<path>?state=<key>&api=<backend>``; None for any other path.

    A page, not the address itself: the OS drops the query of a ``file://`` address it is asked to open
    (macOS ``open``, Windows ``startfile``), and the query is the app's key. A browser navigating from one
    file to another keeps it. One file per instance, rewritten on each open, readable by this user only.
    """
    import html  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415
    from urllib.parse import urlencode  # noqa: PLC0415

    from flow_sdk.builtin.flow_message import opened_on  # noqa: PLC0415
    from flow_sdk.capsules.atomic import atomic_write  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415
    from flow_sdk.schema.data_spec.page_state_spec import PageState  # noqa: PLC0415
    from flow_sdk.server import page_state  # noqa: PLC0415

    context = opened_on(path)
    if not context:
        return None
    key = page_state.mint(PageState(context=context, title=Path(path).name))
    target = f"{Path(path).as_uri()}?{urlencode({'state': key, 'api': backend.rstrip('/')})}"
    launcher = get_instance_settings().instance_dir / "open_in_browser.html"
    atomic_write(launcher, f'<!doctype html><meta http-equiv="refresh" content="0;url={html.escape(target)}">'.encode())
    return str(launcher)


class DesktopActionsMixin:
    async def _desktop_get_machine_status(self) -> ApiResponse:
        """Get machine status (processes, network, CPU, memory) from this compute node.

        This is a READ-ONLY operation - it does not attempt to resume paused nodes.
        If the node is in an unrecoverable state, it returns ERROR status quickly.

        Returns:
            ApiResponse with MachineStatus data
        """
        if not self.node_provider_id:
            machine_status = MachineStatus(
                node_provider_status=ExecutionEnvironmentStatus.NOT_FOUND,
                status_msg="Compute node provider ID not set",
            )
            return ApiSuccessResponse(data=machine_status.model_dump())

        machine_status = await self.get_machine_status()
        return ApiSuccessResponse(data=machine_status.model_dump())

    async def _desktop_get_system_profile(self) -> ApiResponse:
        """Get system profile (Claude Code environment info) from this compute node.

        Returns a simplified local system profile with platform info.
        Production runs a full system_profile script on the compute node;
        the local desktop version returns basic platform data directly.

        Returns:
            ApiResponse with SystemProfile data
        """
        from datetime import datetime

        try:
            profile = SystemProfile(
                generated=datetime.now().isoformat(),
                machine=platform.node(),
            )
            return ApiSuccessResponse(data=profile.model_dump())
        except Exception as e:
            logging.exception(f"ComputeNode {self.id} get-system-profile error: {e}")
            return ApiFailResponse(message=str(e))

    async def _desktop_open_external(self) -> ApiResponse:
        """Open a file or directory in the system's default application.

        This is useful for opening files like settings.json, CLAUDE.md, or commands
        in the user's preferred editor directly from the FlowPad UI.

        POST body:
            path: Absolute path to the file or directory to open

        Returns:
            ApiResponse with success status
        """
        import subprocess

        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")

        try:
            body = await request_info.get_post_data()
            if not isinstance(body, dict):
                return ApiFailResponse(message="Invalid request body (expected JSON object)")

            path = body.get("path")
            if not path:
                return ApiFailResponse(message="path field is required")

            raw_path = str(path).strip()
            if not raw_path:
                return ApiFailResponse(message="path field is required")

            # Accept both absolute OS paths and relative desktop paths.
            # Relative paths are resolved against workspace/root fallbacks so
            # callers can pass project names like "my_first_project".
            expanded_path = os.path.expanduser(raw_path)
            if os.path.isabs(expanded_path):
                candidate_paths = [expanded_path]
            else:
                relative_path = expanded_path.lstrip("/\\")
                candidate_paths = [
                    os.path.join(str(flow_config.agent_workspace_root()), relative_path),
                    os.path.join(os.sep, relative_path),
                    os.path.abspath(expanded_path),
                ]

            seen = set()
            resolved_path = None
            for candidate in candidate_paths:
                normalized_candidate = os.path.normpath(candidate)
                if normalized_candidate in seen:
                    continue
                seen.add(normalized_candidate)
                if os.path.exists(normalized_candidate):
                    resolved_path = normalized_candidate
                    break

            if not resolved_path:
                return ApiFailResponse(message=f"Path does not exist: {raw_path}")

            select = bool(body.get("select", False)) and os.path.isfile(resolved_path)

            system = platform.system()
            if select:
                if system == "Darwin":
                    subprocess.Popen(["open", "-R", resolved_path])
                elif system == "Windows":
                    # Raw string, not a list: a list quotes the whole "/select,<path>"
                    # when the path has a space, and Explorer then opens Documents.
                    subprocess.Popen(f'explorer /select,"{resolved_path}"')
                else:
                    # Most Linux file managers lack a universal --select flag;
                    # opening the parent directory is the consistent fallback.
                    subprocess.Popen(["xdg-open", os.path.dirname(resolved_path)])
            else:
                # A page that opens on something opens in the browser as the file itself, handed what every opener
                # hands it: its state key, and -- since no backend serves a file -- where the backend is.
                opened = _app_launcher(resolved_path, str(request_info.request.base_url)) or resolved_path
                if system == "Darwin":
                    subprocess.Popen(["open", opened])
                elif system == "Windows":
                    os.startfile(opened)  # type: ignore
                else:
                    subprocess.Popen(["xdg-open", opened])

            return ApiSuccessResponse(data={"opened": resolved_path, "selected": select})

        except Exception as e:
            logging.exception(f"Failed to open external file: {e}")
            return ApiFailResponse(message=str(e))

    async def _desktop_open_terminal(self) -> ApiResponse:
        """Open an OS terminal and run a command, optionally in a specific directory.

        POST body:
            command: The command to execute in the terminal
            cwd: Optional working directory to open the terminal in

        Returns:
            ApiResponse with success status
        """
        import subprocess

        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")

        try:
            body = await request_info.get_post_data()
            if not isinstance(body, dict):
                return ApiFailResponse(message="Invalid request body (expected JSON object)")

            command = body.get("command") or ""
            cwd = body.get("cwd")
            # No command: just a terminal in ``cwd`` ("Open in terminal").
            if not command and not cwd:
                return ApiFailResponse(message="command or cwd is required")
            system = platform.system()
            # Optional ``browser: {browser, profile}``: pages the command opens land in that profile.
            env = None
            if body.get("browser"):
                import os  # noqa: PLC0415

                from flow_sdk.core.browser_command import browser_env, with_browser  # noqa: PLC0415
                from flow_sdk.core.browser_profiles import ProfileChoice  # noqa: PLC0415

                choice = ProfileChoice(**body["browser"])
                if system == "Darwin":
                    # Terminal.app starts its own login shell, which does not inherit our environment.
                    command = with_browser(command, choice, "posix")
                else:
                    env = {**os.environ, "BROWSER": browser_env(choice)}

            if system == "Darwin":
                # On macOS, open a new Terminal tab and run the command.
                # Escape double-quotes and backslashes for embedding in AppleScript strings.
                def _escape_applescript(s: str) -> str:
                    return s.replace("\\", "\\\\").replace('"', '\\"')

                escaped_command = _escape_applescript(command)
                if cwd:
                    escaped_cwd = _escape_applescript(cwd)
                    shell_cmd = f'cd \\"{escaped_cwd}\\"'
                    if command:
                        shell_cmd += f" && {escaped_command}"
                else:
                    shell_cmd = escaped_command

                apple_script = f'tell application "Terminal"\n  activate\n  do script "{shell_cmd}"\nend tell'
                subprocess.Popen(["osascript", "-e", apple_script])
            elif system == "Windows":
                args = ["cmd", "/c", "start", "cmd", "/k", command] if command else ["cmd", "/c", "start", "cmd"]
                subprocess.Popen(args, cwd=cwd, env=env)
            else:
                # Linux - try common terminal emulators
                for term in ["gnome-terminal", "xterm", "konsole"]:
                    import shutil

                    if shutil.which(term):
                        if not command:
                            subprocess.Popen([term], cwd=cwd, env=env)
                        elif term == "gnome-terminal":
                            subprocess.Popen([term, "--", "bash", "-c", command], cwd=cwd, env=env)
                        else:
                            subprocess.Popen([term, "-e", command], cwd=cwd, env=env)
                        break
                else:
                    return ApiFailResponse(message="No supported terminal emulator found")

            return ApiSuccessResponse(data={"command": command, "cwd": cwd})

        except Exception as e:
            logging.exception(f"Failed to open terminal: {e}")
            return ApiFailResponse(message=str(e))

    async def _desktop_worker_launch_commands(self) -> ApiResponse:
        """The shell lines this machine would run to start each harness — and a
        bare shell — interactively in ``cwd``.

        POST body:
            cwd: The working directory the commands should start in.

        Returns:
            ApiSuccessResponse with ``{"commands": [{"key", "command"}, ...]}``,
            ``key`` being the vendor's ``worker_type`` (plus ``"shell"``).

        Every line is DERIVED from the vendor's real ``AgentOptions``, so this
        cannot drift from what the spawn path runs — which is the only reason
        the caller (an "open it outside" debug affordance) is worth having. It
        composes nothing itself: a vendor that changes a flag changes this.

        A vendor whose options fail to build is OMITTED rather than failing the
        request — one broken harness must not cost the user the other three.
        """
        from flow_sdk.builtin.agentic_process.cli_drivers.cli_serialization import quote_shell_arg  # noqa: PLC0415
        from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
            interactive_launch_command,
        )
        from flow_sdk.flowpad_types.vendors import VENDORS  # noqa: PLC0415

        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")

        body = await request_info.get_post_data()
        if not isinstance(body, dict):
            return ApiFailResponse(message="Invalid request body (expected JSON object)")
        cwd = body.get("cwd")
        if not cwd or not isinstance(cwd, str):
            return ApiFailResponse(message="cwd field is required")

        commands: list[dict[str, str]] = []
        for vendor in VENDORS:
            if not vendor.interactive:
                continue  # headless-only: there is no TUI to launch in a terminal
            try:
                commands.append({"key": vendor.worker_type, "command": interactive_launch_command(vendor.worker_type, cwd)})
            except Exception:
                logging.exception(f"Failed to build launch command for {vendor.worker_type}")
        # The plain shell is not a vendor and has no options object: `cd` is the
        # whole command. Quoted for THIS platform's shell, the same way every
        # vendor line quotes its own workdir.
        commands.append({"key": "shell", "command": f"cd {quote_shell_arg(cwd, sys.platform)}"})
        return ApiSuccessResponse(data={"commands": commands})

    async def _desktop_pick_folder(self) -> ApiResponse:
        """Open a native OS folder-picker dialog and return the selected path.

        Accepts an optional JSON body: {"initial_dir": "/path/to/open"}.

        Returns:
            ApiSuccessResponse with {"path": "/selected/path"} or {"path": null} if cancelled.
        """
        try:
            from flow_sdk.request_context.methods import get_current_request_info

            request_info = get_current_request_info()
            body = await request_info.get_post_data() if request_info else {}
            initial_dir: str | None = body.get("initial_dir") if isinstance(body, dict) else None
            mode: str = (body.get("mode") if isinstance(body, dict) else None) or "folder"
            selected_path = await self.compute_provider.pick_folder(
                self.verified_node_provider_id, initial_dir=initial_dir, mode=mode
            )
            return ApiSuccessResponse(data={"path": selected_path})
        except Exception as e:
            logging.exception(f"Failed to open folder picker: {e}")
            return ApiFailResponse(message=str(e))

    async def _desktop_get_json_file(self) -> ApiResponse:
        """Read a JSON file and return its parsed contents.

        Query params:
            path: Absolute path to the JSON file

        Returns:
            ApiResponse with parsed JSON data
        """
        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")

        path = request_info.get_param("path")
        if not path:
            return ApiFailResponse(message="path parameter is required")

        try:
            # Read the file
            file_contents = await self.read_files(path)
            if path not in file_contents:
                return ApiFailResponse(message=f"File not found: {path}")

            content = file_contents[path]
            if not content:
                return ApiFailResponse(message=f"File is empty: {path}")

            # Parse JSON
            data = json.loads(content)
            return ApiSuccessResponse(data=data)

        except json.JSONDecodeError as e:
            return ApiFailResponse(message=f"Invalid JSON in file: {e}")
        except Exception as e:
            logging.exception(f"ComputeNode {self.id} get-json-file error: {e}")
            return ApiFailResponse(message=str(e))

    async def _desktop_save_json_file(self) -> ApiResponse:
        """Write JSON data to a file.

        POST body:
            path: Absolute path to the JSON file
            data: JSON data to write

        Returns:
            ApiResponse with success/failure status
        """
        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")

        try:
            body = await request_info.get_post_data()
            if not isinstance(body, dict):
                return ApiFailResponse(message="Invalid request body (expected JSON object)")

            path = body.get("path")
            if not path:
                return ApiFailResponse(message="path field is required")

            data = body.get("data")
            if data is None:
                return ApiFailResponse(message="data field is required")

            # Serialize JSON with pretty formatting
            json_content = json.dumps(data, indent=2)

            # Write the file
            await self.write_files(path, json_content)

            return ApiSuccessResponse(data={"message": f"File saved: {path}"})

        except Exception as e:
            logging.exception(f"ComputeNode {self.id} save-json-file error: {e}")
            return ApiFailResponse(message=str(e))

    async def _desktop_generate_amd_plan(self) -> ApiResponse:
        """Generate an AMD execution plan from user content.

        This is a stub implementation for the desktop version.

        POST body:
            content: The content to create a plan for

        Returns:
            ApiResponse with stub message
        """
        request_info = get_current_request_info()
        if not request_info or not request_info.request:
            return ApiFailResponse(message="No request info available")

        try:
            body = await request_info.get_post_data()
            if not isinstance(body, dict):
                return ApiFailResponse(message="Invalid request body (expected JSON object)")

            content = body.get("content")
            if not content:
                return ApiFailResponse(message="content field is required")

            return ApiFailResponse(
                message="AMD plan generation is not available in desktop mode. Use AgenticProcessor for task execution."
            )

        except Exception as e:
            logging.exception(f"Failed to generate AMD plan: {e}")
            return ApiFailResponse(message=str(e))
