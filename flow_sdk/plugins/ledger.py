"""What this machine knows about a plugin's releases beyond git: the steps of the one going out, how each place
is doing, and the fixes that can be undone. Beside the plugin's record, never in the project."""
from __future__ import annotations

from pathlib import Path

from flow_sdk.instances.atomic import read_json, write_json_atomic
from flow_sdk.schema.data_spec.agent_plugin_spec import (
    PluginCheckSpec,
    PluginFixSpec,
    PluginReleaseSpec,
    PluginTestsSpec,
)


class Ledger:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    @classmethod
    def of(cls, plugin_id: str) -> "Ledger":
        from flow_sdk.fs_store.record_paths import data_dir_for  # noqa: PLC0415
        from flow_sdk.schema.types import EntityType  # noqa: PLC0415

        return cls(data_dir_for(EntityType.AGENT_PLUGIN.value, plugin_id))

    @property
    def calls(self) -> Path:
        return self.folder / "calls"

    def files(self, version: str) -> Path:
        """The release tree as it was written, kept while the release is going out."""
        return self.folder / "out" / version

    def zip(self, name: str, version: str) -> Path:
        """The file a person uploads to the Codex directory."""
        return self.folder / "upload" / f"{name}-{version}.zip"

    # ── releases ──

    def releases(self) -> dict[str, PluginReleaseSpec]:
        held = read_json(self.folder / "releases.json").get("releases") or []
        return {r.version: r for r in map(PluginReleaseSpec.model_validate, held)}

    def save(self, release: PluginReleaseSpec) -> PluginReleaseSpec:
        rows = {**self.releases(), release.version: release}
        self._write("releases.json", {"releases": [r.model_dump(mode="json") for r in rows.values()]})
        return release

    # ── fixes ──

    def fixes(self) -> list[PluginFixSpec]:
        return [PluginFixSpec.model_validate(f) for f in read_json(self.folder / "fixes.json").get("fixes") or []]

    def save_fixes(self, fixes: list[PluginFixSpec]) -> None:
        self._write("fixes.json", {"fixes": [f.model_dump(mode="json") for f in fixes]})

    # ── tests ──

    def tests(self) -> PluginTestsSpec:
        return PluginTestsSpec.model_validate(read_json(self.folder / "tests.json") or {})

    def save_tests(self, tests: PluginTestsSpec) -> PluginTestsSpec:
        self._write("tests.json", tests.model_dump(mode="json"))
        return tests

    # ── the Claude directory's answer about these exact files ──

    def directory(self, key: str) -> list[PluginCheckSpec] | None:
        held = read_json(self.folder / "directory.json")
        return [PluginCheckSpec.model_validate(c) for c in held["checks"]] if held.get("files") == key else None

    def save_directory(self, key: str, found: list[PluginCheckSpec]) -> list[PluginCheckSpec]:
        self._write("directory.json", {"files": key, "checks": [c.model_dump(mode="json") for c in found]})
        return found

    def _write(self, name: str, data: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.folder / name, data)
