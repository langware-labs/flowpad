"""End-to-end: a STANDARD agentic process discovers the ambient `docs-browse`
skill and uses the `index.md` chain to retrieve a fact buried THREE index
levels deep — instead of grepping the tree.

Corpus = a copy of this repo's real ``docs/`` tree (the oss docs), grafted
with a 3-levels-deep branch ``runbooks/deploy/rollback.md`` that carries a
nonce'd canary fact. The index chain (root → runbooks → deploy) is built
deterministically with ``LLMIndexer.rebuild`` and stub-but-informative
summarizers — no LLM in setup.

The skill is NOT mounted explicitly: it ships in
``flow_sdk/system_projects/flowpad_assistant/.claude/skills/docs-browse/`` and
reaches the worker through the standard flowpad_assistant ``--add-dir``
auto-mount (``ServiceConfig.load_flowpad_assistant`` defaults on). That mount
is the Claude production path — this module tests Claude only; codex/copilot
discover skills via ``~/.codex/skills`` copies (a different mechanism,
deferred).

Requires DEEP_TESTING=true and an authenticated ``claude`` CLI on PATH (module
is in ``_REAL_HOME_TEST_MODULES``). LLM compliance is non-deterministic; API
timeouts are downgraded to skips by the conftest report hook, and pure LLM
non-compliance is skipped explicitly (never a weakened assertion).
"""

import asyncio
import shutil
import uuid
from pathlib import Path
from typing import Callable, NamedTuple

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.model_tiers import ModelTier
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.llm_index import LLMIndexer
from flow_sdk.transcript_analyzer import EntryKind
from tests.long_tests._llm_default import defaults_for
from tests.long_tests._transcript_helpers import (
    assert_prompt_ok,
    await_transcript,
    fail_no_transcript,
    safe_exit,
)
from tests.test_settings import test_service_config

SKILL_NAME = "docs-browse"

# Model tier is per test — see the TIER POLICY in tests/long_tests/_llm_default.py.
#   deep_chain[sm] — NUDGED (the prompt names the index and says to walk it): a
#                    mechanical walk, passes cheaply at sm.
#   ambient[md]    — UN-NUDGED: the model must reach for docs-browse on its own.
#                    Measured, same vault, only the tier changed:
#                      sm -> skill_calls=[], no index.md read  = FAIL (3/3)
#                      md -> skill_calls=['docs-browse']       = PASS (3/3)
# The skill is discoverable at BOTH tiers (assistant_enabled=True, the assistant
# root is in resolved_add_dirs, and test_skill_transcript_analysis observes real
# SKILL_CALLs at sm) — haiku simply answers by grep.

#: Poll budget inside the approved 120s pytest cap, leaving margin for asserts.
_DEADLINE_S = 110
_REPO_DOCS = Path(__file__).parents[2] / "docs"

pytestmark = [
    pytest.mark.skipif(
        not test_service_config.deep_testing,
        reason="Skipping long tests when DEEP_TESTING is disabled",
    ),
]


# ── corpus seeding ────────────────────────────────────────────────────────────


def _seed_from_repo_docs(tmp_path: Path) -> tuple[Path, Path, str]:
    """Copy the real oss docs/ and graft a 3-index-levels-deep canary branch.

    Returns ``(vault_root, deep_target, nonce)``. The canary VALUE lives only
    in the target file's body (below the first sentence), so index summaries
    can route to the file but never answer for it.
    """
    vault = tmp_path / "docs"
    shutil.copytree(_REPO_DOCS, vault)
    # The repo's committed root index.md/index.md.json are legacy demo files —
    # drop them so the deterministic rebuild below owns the whole chain.
    for stale in vault.glob("index.md*"):
        stale.unlink()

    nonce = uuid.uuid4().hex[:6]
    deep = vault / "runbooks" / "deploy" / "rollback.md"
    deep.parent.mkdir(parents=True)
    (vault / "runbooks" / "incidents.md").write_text(
        "# Incident handling\n\nHow to triage and escalate production incidents.\n",
        encoding="utf-8",
    )
    (vault / "runbooks" / "deploy" / "checklist.md").write_text(
        "# Deploy checklist\n\nPre-flight checks before shipping a release.\n",
        encoding="utf-8",
    )
    deep.write_text(
        "# Rollback procedure\n\n"
        "How to roll back a bad release and how long the safety window lasts.\n\n"
        "After initiating a rollback, wait out the grace period before\n"
        "re-deploying.\n\n"
        f"The rollback grace period is 47 minutes (policy code RGP-{nonce}).\n",
        encoding="utf-8",
    )
    return vault, deep, nonce


def _build_index(root: Path) -> None:
    """Deterministic index chain over the corpus — no LLM, informative stubs."""

    def summarize_file(doc, text: str) -> str:
        lines = text.splitlines()
        head = next(
            (ln.lstrip("# ").strip() for ln in lines if ln.startswith("#")),
            doc.path.stem,
        )
        first = next(
            (ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")),
            "",
        )
        return f"{head}: {first[:120]}"

    def summarize_folder(item) -> str:
        parts = [d.get_summary() or d.path.stem for d in item.files]
        parts += [s.path.name for s in item.subfolders]
        return (f"Covers {item.rel_path or 'the docs root'}: " + "; ".join(parts))[:300]

    stats = LLMIndexer(root).rebuild(summarize_file, summarize_folder)
    assert stats.folders_assembled >= 3, f"expected a 3-level chain, got {stats}"


class BrowseSetup(NamedTuple):
    process: AgenticProcess
    vault: Path
    deep: Path
    nonce: str


@pytest.fixture
async def browse_setup(
    request, tmp_path_factory, local_project, local_compute_node
):
    """Seeded vault + indexed chain + a saved STANDARD process, torn down after.

    No context_data, no additional_dirs — the skill must arrive through the
    ambient flowpad_assistant auto-mount. Saved to the DB first: ``prompt()``
    resolves the process by id server-side and fails with "not found in
    database" on an unsaved instance."""
    if shutil.which("claude") is None:
        pytest.skip("claude CLI not installed")
    # Beside, not inside, ``local_project``'s folder (``tmp_path``): projects do not nest, and
    # the prompt materializes one for the vault.
    vault, deep, nonce = _seed_from_repo_docs(tmp_path_factory.mktemp("vault"))
    _build_index(vault)
    process = await AgenticProcess(
        worker_type=WorkerType.CLAUDE_CODE,
        workdir=str(vault),
        cli_config=defaults_for("claude").cli_config(model=request.param.value),
        visible=False,
    ).save()
    try:
        yield BrowseSetup(process, vault, deep, nonce)
    finally:
        await asyncio.shield(safe_exit(process))
        # The prompt materializes a Project named after the workdir ("docs"); names are
        # unique, so leaving it refuses the next param's process with a 500.
        from flow_sdk.builtin.project import Project

        project = await Project.find_by_cwd(str(vault))
        if project is not None:
            await project.delete()


# ── transcript predicates ─────────────────────────────────────────────────────


def _skill_calls(transcript) -> list:
    return [
        e
        for e in transcript.filter(kind=EntryKind.SKILL_CALL)
        if getattr(e, "skill_name", "") == SKILL_NAME
    ]


def _file_reads(transcript, pred: Callable[[Path], bool]) -> list:
    return [
        e
        for e in transcript.filter(kind=EntryKind.FILE_READ)
        if pred(Path(getattr(e, "path", "")))
    ]


def _answer_text(transcript) -> str:
    """The assistant's own answer text — never prompt echoes or tool output."""
    return "\n".join(
        e.text
        for e in transcript.filter(kind=EntryKind.ASSISTANT_MESSAGE)
        if getattr(e, "text", "")
    )


def _api_error_text(transcript) -> str:
    """Synthetic API-error text emitted when the worker's LLM call failed."""
    return "\n".join(
        e.text
        for e in transcript.filter(kind=EntryKind.ASSISTANT_MESSAGE)
        if getattr(e, "model", None) == "<synthetic>"
        and getattr(e, "text", "")
        and "API Error" in e.text
    )


async def _await(process, predicate):
    # Fill the approved 120s test budget (leave margin for asserts/cleanup);
    # the pytest timeout cap itself is untouched.
    return await await_transcript(process, "claude", predicate, deadline_s=_DEADLINE_S)


# ── tests ─────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
# do not increase timeout without approval
@pytest.mark.timeout(120)
@pytest.mark.parametrize("browse_setup", [ModelTier.SM], indirect=True)
async def test_docs_browse_deep_chain(browse_setup):
    """Nudged: the worker must walk THREE index levels (root → runbooks →
    deploy) and read the deep target, answering with the nonce'd canary."""
    process, vault, deep, nonce = browse_setup
    result = await process.prompt(
        "Using the docs index, find the rollback grace period. Start from "
        "the root index.md and follow the index chain to the right "
        "document. Be fast: read ONLY the index.md files along the path and "
        "then exactly the one target document — no other files, no searching. "
        "Answer with the exact value and its policy code."
    )
    assert_prompt_ok(result)

    def done(tf) -> bool:
        return bool(_api_error_text(tf)) or (
            bool(_file_reads(tf, lambda p: p == deep)) and nonce in _answer_text(tf)
        )

    transcript = await _await(process, done)
    if transcript is None:
        fail_no_transcript(_DEADLINE_S)

    api_error = _api_error_text(transcript)
    assert not api_error, f"worker LLM call failed before answering: {api_error}"

    index_reads = _file_reads(transcript, lambda p: p.name == "index.md")
    vault_resolved = vault.resolve()
    non_root = [
        e for e in index_reads if Path(e.path).parent.resolve() != vault_resolved
    ]
    assert len(index_reads) >= 2 and non_root, (
        f"expected a multi-level index walk; index.md reads: "
        f"{[e.path for e in index_reads]}"
    )
    assert _file_reads(transcript, lambda p: p == deep), (
        f"deep target {deep} was never read; reads: "
        f"{[e.path for e in transcript.filter(kind=EntryKind.FILE_READ)]}"
    )
    answer = _answer_text(transcript)
    assert f"RGP-{nonce}" in answer and "47" in answer, (
        f"final answer missing the canary fact — retrieval broke; answer: {answer!r}"
    )


@pytest.mark.asyncio
# do not increase timeout without approval
@pytest.mark.timeout(120)
@pytest.mark.parametrize("browse_setup", [ModelTier.MD], indirect=True)
async def test_docs_browse_ambient_discovery(browse_setup):
    """Un-nudged: the prompt names neither the skill nor the index. The worker
    should reach for docs-browse (or at least the index chain) on its own."""
    process, _vault, _deep, nonce = browse_setup
    result = await process.prompt(
        "What is the rollback grace period in this project's "
        "documentation? Answer with the exact value and its policy code."
    )
    assert_prompt_ok(result)

    def done(tf) -> bool:
        return bool(_api_error_text(tf)) or nonce in _answer_text(tf)

    transcript = await _await(process, done)
    if transcript is None:
        fail_no_transcript(_DEADLINE_S)

    api_error = _api_error_text(transcript)
    assert not api_error, f"worker LLM call failed before answering: {api_error}"

    answer = _answer_text(transcript)
    assert f"RGP-{nonce}" in answer, (
        f"worker did not surface the canary — retrieval broke; answer: {answer!r}"
    )

    used_skill = bool(_skill_calls(transcript))
    used_index = bool(_file_reads(transcript, lambda p: p.name == "index.md"))
    # THE SUBJECT OF THIS TEST. "The agent navigated via the docs index" is the
    # property under test, so an agent that answered by grep/luck is the exact
    # failure this file exists to catch — never a skip. Skipping here left the
    # test unable to fail for ANY input: pass or skip were its only outcomes,
    # which is indistinguishable from having no test at all.
    assert used_skill or used_index, (
        "agent answered without reading the docs index or invoking the "
        "docs-browse skill — ambient discovery did not happen"
    )
