"""The send verb — and the two ways it must NOT resemble fetch.

Sending is the only irreversible thing this subsystem does. Fetch is safe to
retry because the digest gate makes a re-run an upsert; a retried send puts a
second copy in someone's inbox. These tests pin the asymmetry.
"""
from __future__ import annotations

import asyncio

import pytest

from flow_sdk.builtin.agentic_process.launch_health import LaunchError, LaunchHealth
from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.ingest.driver_registry import asset_module

CONNECTOR_PROFILES = asset_module("agent").CONNECTOR_PROFILES
agent_transport = asset_module("agent", "transport")
RECEIPT_FILENAME = asset_module("agent", "transport").RECEIPT_FILENAME
SEND_RECEIPT_FILENAME = asset_module("agent", "transport").SEND_RECEIPT_FILENAME
HarnessWorker = asset_module("agent", "transport").HarnessWorker
send_instruction = asset_module("agent", "transport").send_instruction
send_result_from = asset_module("agent", "transport").send_result_from


class TestBudgetIsTheManifests:
    def test_reads_and_sends_are_bounded_separately_by_the_engine(self):
        # A reply never queues behind two mailbox polls, and N clicks never spawn N workers: both are the
        # manifest's `limits`, which the engine enforces in its own pools.
        limits = DataDriver.loaded("agent").limits
        assert (limits.read_seconds, limits.send_seconds, limits.concurrent_reads, limits.concurrent_sends) == (120, 120, 2, 2)


class TestReceiptReading:
    def test_a_confirmed_send_yields_its_ids(self):
        out = send_result_from({"sent": True, "external_id": "m-1", "item": "the copy"})
        assert out == {"external_id": "m-1", "drafted": False, "item": "the copy"}

    def test_a_receipt_without_confirmation_is_not_an_outcome(self):
        # No error, no send and no draft is ambiguous, and ambiguity must not
        # read as success — a caller would tell the user their mail went out.
        with pytest.raises(LaunchError) as caught:
            send_result_from({"external_id": "m-1"})
        assert caught.value.health is LaunchHealth.CONFIG_ERROR

    def test_a_draft_is_a_real_outcome_not_a_failure(self):
        # The claude.ai Gmail connector exposes `create_draft` and NO send verb
        # at all, so drafting is the best a whole class of connectors can do.
        # Reporting it as an error would make the feature look broken.
        out = send_result_from({"drafted": True, "draft_id": "r-1"})
        assert (out["drafted"], out["external_id"]) == (True, "r-1")
        # A draft has reached nobody, so it is never recorded as a message.
        assert out["item"] is None

    def test_a_reported_error_is_never_retryable(self):
        with pytest.raises(LaunchError) as caught:
            send_result_from({"error": "auth_failed"})
        assert caught.value.health is LaunchHealth.CONFIG_ERROR

    def test_a_missing_connector_is_a_config_problem(self):
        with pytest.raises(LaunchError) as caught:
            send_result_from({"error": "no_connector"})
        assert caught.value.health is LaunchHealth.CONFIG_ERROR

    def test_the_mail_is_sent_even_when_the_worker_wrote_no_copy(self):
        # The mail is gone. Reporting this as a failure invites a re-send; the engine records what it knows.
        out = send_result_from({"sent": True, "external_id": "m-1", "error": "the batch could not be written"})
        assert (out["external_id"], out["item"]) == ("m-1", None)

class TestTimeoutIsNotRetryable:
    """THE test. `fetch` classes a timeout transient — "the next attempt may
    succeed" — which for a send means mailing the recipient twice."""

    @pytest.mark.asyncio
    async def test_a_send_past_its_limit_is_unknown_and_its_worker_is_stopped(self, monkeypatch):
        stopped = asyncio.Event()

        async def _never(*a, **kw):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                stopped.set()  # the run's `finally` ends the worker process from here
                raise

        monkeypatch.setattr(HarnessWorker, "_run_send", _never)
        monkeypatch.setattr(agent_transport, "ensure_launchable", _async_none)
        driver = DataDriver.loaded("agent")
        monkeypatch.setattr(driver, "limits", driver.limits.model_copy(update={"send_seconds": 0.05}))

        # A refused send, never source health: there must not be an automatic next attempt.
        with pytest.raises(ValueError, match="may or may not have been sent"):
            await driver.send(_source(), thread_key="t", to="a@b.c", text="hi")
        assert stopped.is_set()

    @pytest.mark.asyncio
    async def test_a_send_failure_never_parks_the_data_source(self, monkeypatch):
        # `SourceError` health drives DataSource parking. One failed reply must
        # not stop a mailbox from syncing.
        async def _boom(*a, **kw):
            raise RuntimeError("connector exploded")

        monkeypatch.setattr(HarnessWorker, "_run_send", _boom)
        monkeypatch.setattr(agent_transport, "ensure_launchable", _async_none)

        with pytest.raises(LaunchError):
            await DataDriver.loaded("agent").send(_source(), thread_key="t", to="a@b.c", text="hi")

    @pytest.mark.asyncio
    async def test_an_unlaunchable_harness_is_reported_before_any_worker(self, monkeypatch):
        problem = LaunchError.config("not_installed", "no claude", "claude")

        async def _problem(*a, **kw):
            return problem

        monkeypatch.setattr(agent_transport, "ensure_launchable", _problem)
        with pytest.raises(LaunchError) as caught:
            await DataDriver.loaded("agent").send(_source(), thread_key="t", to="a@b.c", text="hi")
        assert caught.value is problem


class TestInstruction:
    def test_the_files_to_attach_are_listed_after_the_body(self):
        out = send_instruction(
            _source(), {"connector": "gmail"}, "/tmp/sent.json", "/tmp/batch.json",
            thread_key="t", to="", text="caption", subject="", files=("/tmp/out/report.html",),
        )
        assert out.index("```\ncaption\n```") < out.index("Files to attach") < out.index("`/tmp/out/report.html` (report.html)")

    def test_no_files_no_attach_section(self):
        out = send_instruction(
            _source(), {"connector": "gmail"}, "/tmp/sent.json", "/tmp/batch.json",
            thread_key="t", to="", text="hi", subject="",
        )
        assert "Files to attach" not in out

    def test_the_body_is_fenced_verbatim(self):
        text = "please  DON'T   fix my spacing\nor my grammer"
        out = send_instruction(
            _source(), {"connector": "gmail"}, "/tmp/sent.json", "/tmp/batch.json",
            thread_key="t-1", to="a@b.c", text=text, subject="Re: x",
        )
        # Fenced so the model can see exactly where the user's words begin and
        # end — and present byte-for-byte.
        assert f"```\n{text}\n```" in out
        assert "send exactly this" in out.lower()

    def test_it_names_the_receipt_and_the_batch_and_records_nothing_itself(self):
        out = send_instruction(
            _source(), {"connector": "gmail"}, "/tmp/sent.json", "/tmp/batch.json",
            thread_key="t", to="a@b.c", text="hi", subject="",
        )
        assert "/tmp/sent.json" in out and "/tmp/batch.json" in out
        assert "record create" not in out  # the engine records the sent copy

    def test_a_threadless_send_says_so_rather_than_sending_blank(self):
        out = send_instruction(
            _source(), {"connector": "gmail"}, "/tmp/sent.json", "/tmp/batch.json",
            thread_key="", to="a@b.c", text="hi", subject="Hello",
        )
        assert "start a new thread" in out


class TestDriverContract:
    def test_the_agent_transport_declares_that_it_sends(self):
        assert DataDriver.loaded("agent").sends is True

    def test_replying_uses_its_own_agent_not_the_summarizer(self):
        # Each connector's send persona is distinct from its fetch persona —
        # `email-summarizer`'s prose says "You do not open the mailbox".
        for profile in CONNECTOR_PROFILES.values():
            assert profile.send_agent != profile.agent

    def test_the_two_verbs_never_read_each_others_receipt(self):
        assert SEND_RECEIPT_FILENAME != RECEIPT_FILENAME


async def _async_none(*a, **kw):
    return None


def _source(**config):
    from types import SimpleNamespace

    return SimpleNamespace(id="ds-1", name="Gmail", provider="agent", account_key="", config={"connector": "gmail", **config})
