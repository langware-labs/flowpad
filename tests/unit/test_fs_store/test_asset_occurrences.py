from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import flow_sdk.fs_store.asset_occurrences as occurrence_module
from flow_sdk.config import system_projects_root
from flow_sdk.fs_store.asset_occurrences import (
    AssetOccurrence,
    resolve_asset_collisions,
    stored_asset_occurrences,
)

NOW = datetime(2026, 7, 20, 12, tzinfo=timezone.utc)
OLD = NOW - timedelta(days=10)


def _identity(candidate: tuple[str, str, str]):
    return candidate if not isinstance(candidate, str) else None


def _resolve(candidates, stored=None, git=None):
    """``git`` is a per-path answer (a dict's ``.get``, a fake); the resolver asks in one batch."""
    per_path = git or (lambda _path: None)
    return resolve_asset_collisions(
        candidates,
        stored or {},
        _identity,
        lambda paths: {path: per_path(path) for path in paths},
        NOW,
    )


def test_git_commit_and_earliest_introduction_win_independent_of_input_order(
    tmp_path: Path,
) -> None:
    a, b, c = (tmp_path / name for name in ("a.md", "b.md", "c.md"))
    introduced = {str(b): NOW - timedelta(days=2), str(c): NOW - timedelta(days=4)}
    candidates = [("markdown", "id", str(path)) for path in (a, b, c)]

    forward = _resolve(candidates, git=introduced.get)[0]
    reverse = _resolve(reversed(candidates), git=introduced.get)[0]

    assert forward == reverse
    assert forward.primary_path == str(c.resolve())
    assert forward.duplicate_paths == (str(b.resolve()), str(a.resolve()))


def test_birth_then_persisted_first_seen_then_path_are_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = str((tmp_path / "a").resolve()), str((tmp_path / "b").resolve())
    births = {a: NOW - timedelta(days=1), b: NOW - timedelta(days=2)}
    monkeypatch.setattr(occurrence_module, "_trusted_birth_time", births.get)
    candidates = [("skill", "id", a), ("skill", "id", b)]
    assert _resolve(candidates)[0].primary_path == b

    monkeypatch.setattr(occurrence_module, "_trusted_birth_time", lambda _path: None)
    stored = {("skill", "id"): [AssetOccurrence(a, OLD)]}
    assert _resolve(candidates, stored)[0].primary_path == a
    assert _resolve(candidates)[0].primary_path == a


def test_legacy_incumbent_first_seen_beats_new_lexical_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(occurrence_module, "_trusted_birth_time", lambda _path: None)
    stored = {("markdown", "id"): [AssetOccurrence("/z/incumbent.md", OLD)]}
    candidates = [
        ("markdown", "id", "/a/new-copy.md"),
        ("markdown", "id", "/z/incumbent.md"),
    ]

    assert _resolve(candidates, stored)[0].primary_path == "/z/incumbent.md"


def test_legacy_db_row_seeds_incumbent_with_stable_first_seen() -> None:
    stored = stored_asset_occurrences(
        "markdown",
        {"id": ("/z/incumbent.md", "user", None)},
    )
    incumbent = stored[("markdown", "id")][0]

    assert incumbent.path == "/z/incumbent.md"
    assert incumbent.first_seen_at == datetime.min.replace(tzinfo=timezone.utc)
    assert ("markdown", "id") in stored.synthetic_keys


def test_persisted_empty_occurrences_are_not_reseeded_from_asset_ref() -> None:
    stored = stored_asset_occurrences(
        "markdown",
        {"id": ("/stale.md", "user", None, [], NOW)},
    )

    assert stored[("markdown", "id")] == ()
    assert stored.synthetic_keys == set()


def test_malformed_occurrences_fall_back_to_legacy_incumbent() -> None:
    stored = stored_asset_occurrences(
        "markdown",
        {"id": ("/incumbent.md", "user", None, [{"path": "/broken"}], NOW)},
    )

    assert stored[("markdown", "id")][0].path == "/incumbent.md"
    assert ("markdown", "id") in stored.synthetic_keys


def test_pruning_primary_swap_and_idempotence() -> None:
    stored = {
        ("markdown", "id"): [
            AssetOccurrence("/z/primary.md", OLD),
            AssetOccurrence("/a/copy.md", OLD + timedelta(days=1)),
        ]
    }

    swapped = _resolve([("markdown", "id", "/a/copy.md")], stored)[0]
    assert swapped.primary_path == str(Path("/a/copy.md").resolve())
    assert swapped.duplicate_paths == ()
    assert swapped.changed is True

    persisted = {(swapped.type_name, swapped.entity_id): swapped.occurrences}
    assert _resolve([("markdown", "id", "/a/copy.md")], persisted)[0].changed is False

    cleared = _resolve([], persisted)[0]
    assert cleared.primary_path is None and cleared.occurrences == ()
    assert cleared.changed is True


def test_type_id_isolation_validation_and_duplicate_candidate_collapse() -> None:
    candidates = [
        ("skill", "same", "/x"),
        ("skill", "same", "/x"),
        ("markdown", "same", "/x"),
        ("skill", "other", "/y"),
        ("", "bad", "/ignored"),
    ]
    decisions = _resolve(candidates)

    assert [(item.type_name, item.entity_id) for item in decisions] == [
        ("markdown", "same"),
        ("skill", "other"),
        ("skill", "same"),
    ]
    assert all(len(item.occurrences) == 1 for item in decisions)


def test_git_probe_is_collision_only_batched_and_failure_is_best_effort() -> None:
    calls: list[list[str]] = []

    def probe(paths):
        calls.append(list(paths))
        raise RuntimeError("git unavailable")

    resolve_asset_collisions([("skill", "one", "/single")], {}, _identity, probe, NOW)
    assert calls == [], "a lone path is never compared, so never probed"

    decision = resolve_asset_collisions(
        [("skill", "many", "/a"), ("skill", "many", "/b"), ("skill", "two", "/c"), ("skill", "two", "/d")],
        {},
        _identity,
        probe,
        NOW,
    )[0]
    assert calls == [["/a", "/b", "/c", "/d"]], "every collided path in ONE call"
    assert decision.primary_path == "/a"


def test_a_path_an_earlier_pass_ranked_is_never_probed_again() -> None:
    """When a path entered its repository is history; the stored occurrence kept the answer."""
    first = _resolve(
        [("skill", "many", "/a"), ("skill", "many", "/b")], git={"/a": OLD, "/b": NOW}.get
    )[0]
    stored = {("skill", "many"): first.occurrences}
    calls: list[list[str]] = []

    def probe(paths):
        calls.append(list(paths))
        return {path: OLD - timedelta(days=1) for path in paths}

    again = resolve_asset_collisions(
        [("skill", "many", "/a"), ("skill", "many", "/b"), ("skill", "many", "/c")], stored, _identity, probe, NOW
    )[0]

    assert calls == [["/c"]], "only the path no pass has ranked is asked"
    assert again.primary_path == "/c"


def test_scoped_resolution_retains_live_stored_path_and_first_seen(
    tmp_path: Path,
) -> None:
    current = tmp_path / "scope" / "current.md"
    outside = tmp_path / "outside" / "copy.md"
    current.parent.mkdir()
    outside.parent.mkdir()
    current.write_text("current\n", encoding="utf-8")
    outside.write_text("copy\n", encoding="utf-8")
    stored_occurrence = AssetOccurrence(str(outside), OLD)

    def identity(candidate):
        path = candidate[2] if isinstance(candidate, tuple) else candidate
        return ("markdown", "same", path)

    decisions = resolve_asset_collisions(
        [("markdown", "same", str(current))],
        {("markdown", "same"): [stored_occurrence]},
        identity,
        lambda _paths: {},
        NOW,
    )

    assert {item.path for item in decisions[0].occurrences} == {
        str(current.resolve()),
        str(outside.resolve()),
    }
    retained = next(item for item in decisions[0].occurrences if item.path == str(outside.resolve()))
    assert retained.first_seen_at == OLD


def test_stored_missing_and_rekeyed_paths_are_pruned(tmp_path: Path) -> None:
    missing = tmp_path / "missing.md"
    rekeyed = tmp_path / "rekeyed.md"
    rekeyed.write_text("new identity\n", encoding="utf-8")
    stored = {
        ("markdown", "old"): [
            AssetOccurrence(str(missing), OLD),
            AssetOccurrence(str(rekeyed), OLD),
        ]
    }

    def identity(candidate):
        path = candidate[2] if isinstance(candidate, tuple) else candidate
        return ("markdown", "new", path)

    decision = resolve_asset_collisions([], stored, identity, lambda _paths: {}, NOW)[0]
    assert decision.primary_path is None
    assert decision.occurrences == ()
    assert decision.changed is True


def test_a_built_in_asset_is_the_running_installs_own_copy(tmp_path: Path) -> None:
    """A checkout holds the same shipped assets, known longer and older in Git; the backend is not that code."""
    asset = Path("flowpad_assistant") / "agentic-assets" / "agent" / "slack-summarizer"
    ours = str((system_projects_root() / asset).resolve())
    checkout = tmp_path / "checkout" / "flow_sdk" / "system_projects" / asset
    checkout.mkdir(parents=True)

    def identity(candidate):
        return ("agent", "same", candidate[2] if isinstance(candidate, tuple) else candidate)

    decision = resolve_asset_collisions(
        [("agent", "same", ours)],
        {("agent", "same"): [AssetOccurrence(str(checkout), OLD)]},
        identity,
        lambda _paths: {str(checkout.resolve()): OLD},
        NOW,
    )[0]

    assert (decision.primary_path, decision.occurrences[0].rank_basis) == (ours, "running")
    assert decision.duplicate_paths == (str(checkout.resolve()),)


def test_evidence_is_carried_only_for_collided_groups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lone occurrence stays byte-identical; a collided one explains itself.

    The single-path case matters as much as the collided one: evidence there
    would dirty every asset row in the corpus on the first index after upgrade,
    for a panel that never renders.
    """
    a, b = str((tmp_path / "a.md").resolve()), str((tmp_path / "vendor" / "a.md").resolve())
    monkeypatch.setattr(occurrence_module, "_trusted_birth_time", {a: OLD}.get)

    lone = _resolve([("markdown", "solo", a)])[0].occurrences[0]
    assert (lone.introduced_at, lone.birth_time, lone.rank_basis) == (None, None, "")
    assert lone.origin == occurrence_module.ORIGIN_LOCAL
    assert occurrence_module.asset_occurrence_dicts([lone]) == [
        {"path": a, "first_seen_at": lone.first_seen_at.isoformat()}
    ]

    introduced = {a: NOW - timedelta(days=3)}
    primary, duplicate = _resolve(
        [("markdown", "dup", a), ("markdown", "dup", b)], git=introduced.get
    )[0].occurrences
    assert primary.path == a
    assert primary.introduced_at == introduced[a]
    assert primary.birth_time == OLD
    # Git separated them, and only the primary explains the group's decision.
    assert (primary.rank_basis, duplicate.rank_basis) == ("git", "")
    assert duplicate.origin == occurrence_module.ORIGIN_DEPENDENCY


def test_rank_basis_names_the_signal_that_actually_decided(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = str((tmp_path / "a.md").resolve()), str((tmp_path / "b.md").resolve())
    candidates = [("markdown", "id", a), ("markdown", "id", b)]

    monkeypatch.setattr(occurrence_module, "_trusted_birth_time", {a: OLD, b: NOW}.get)
    assert _resolve(candidates)[0].occurrences[0].rank_basis == "created"

    # No git, no birth time, no stored history: only the path separates them.
    monkeypatch.setattr(occurrence_module, "_trusted_birth_time", lambda _path: None)
    assert _resolve(candidates)[0].occurrences[0].rank_basis == "path"

    stored = {("markdown", "id"): [AssetOccurrence(b, OLD)]}
    assert _resolve(candidates, stored)[0].occurrences[0].rank_basis == "first_seen"


def test_origin_classification_is_narrow_by_design() -> None:
    classify = occurrence_module.classify_origin
    assert classify("/repo/.venv/lib/python3.12/site-packages/pkg/doc.md") == (
        occurrence_module.ORIGIN_INSTALLED_PACKAGE
    )
    assert classify("/repo/ui/node_modules/pkg/doc.md") == occurrence_module.ORIGIN_DEPENDENCY
    # A real user folder that merely *contains* the substring is not vendored.
    assert classify("/repo/docs/my-vendored-notes/doc.md") == occurrence_module.ORIGIN_LOCAL


def test_stored_path_under_a_walk_denylisted_dir_is_not_retained(tmp_path: Path) -> None:
    """A vendored copy the walker can NEVER reach must not be re-admitted.

    ``.venv`` is in the indexer's ``_WALK_IGNORED``, so discovery never yields
    these paths — the live candidate list below contains only the real file,
    exactly as an instrumented index run showed (the live-candidate branch fired
    zero times for any ``site-packages`` path). Retention, however, admits any
    stored path that still exists and still resolves to the same id, so one
    historical bad index keeps itself alive on every subsequent run and no
    tightening of the ignore rules can ever evict it.
    """
    real = tmp_path / "repo" / "docs" / "doc.md"
    vendored = (
        tmp_path
        / "repo"
        / ".venv"
        / "lib"
        / "python3.12"
        / "site-packages"
        / "pkg"
        / "docs"
        / "doc.md"
    )
    for path in (real, vendored):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("shipped doc\n", encoding="utf-8")

    # The reader resolves a stored path to the same identity — the observed
    # behaviour of the real indexer reader, which is why retention fires.
    def identity(candidate):
        path = candidate[2] if isinstance(candidate, tuple) else candidate
        return ("markdown", "shipped", path)

    decision = resolve_asset_collisions(
        [("markdown", "shipped", str(real))],
        {("markdown", "shipped"): [AssetOccurrence(str(vendored), OLD)]},
        identity,
        lambda _paths: {},
        NOW,
    )[0]

    assert [item.path for item in decision.occurrences] == [str(real.resolve())]
    assert decision.duplicate_paths == ()


def test_denylisted_ancestor_detection_is_ancestor_only(tmp_path: Path) -> None:
    """Only ANCESTOR directories disqualify a path — never the file's own name."""
    from flow_sdk.fs_store.gitignore import is_under_denylisted_dir

    assert is_under_denylisted_dir("/repo/.venv/lib/site-packages/pkg/doc.md") is True
    assert is_under_denylisted_dir("/repo/ui/node_modules/pkg/doc.md") is True
    assert is_under_denylisted_dir("/repo/docs/guide.md") is False
    # A FILE named like a denylisted dir is still a file the user wrote.
    assert is_under_denylisted_dir("/repo/docs/.venv") is False
