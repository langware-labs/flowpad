"""Equal questions asked at once share one read, and no answer is older than its question (``SharedReads``)."""
import asyncio

import pytest

from flow_sdk.utils.loop_locks import SharedReads


@pytest.mark.asyncio
async def test_calls_share_a_read_and_a_call_during_one_gets_the_next():
    shared, started, finish, stored, reads = SharedReads(), asyncio.Event(), asyncio.Event(), "old", []

    async def read() -> str:
        reads.append(stored)
        answer = stored
        started.set()
        await finish.wait()
        return answer

    first = [asyncio.create_task(shared.get("k", read)) for _ in range(5)]
    await started.wait()
    stored = "new"  # written while the first read runs: whoever asks now must see it
    later = [asyncio.create_task(shared.get("k", read)) for _ in range(3)]
    await asyncio.sleep(0)
    first[0].cancel()  # the caller that started the read goes away
    finish.set()

    assert await asyncio.gather(*first[1:], *later) == ["old"] * 4 + ["new"] * 3
    assert reads == ["old", "new"]
    assert await shared.get("k", read) == "new" and len(reads) == 3  # nothing is kept once it is answered
