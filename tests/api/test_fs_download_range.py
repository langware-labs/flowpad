"""``fs/download`` answers a ``Range`` request with that part of the file.

A video player jumps ahead by asking for bytes from the middle. Answered with the whole file, the browser
treats the video as unseekable: the progress dot snaps back to where it was.
"""

import pytest

BYTES = bytes(range(256)) * 40


def _url(path) -> str:
    return f"/api/v1/graph/compute_node/@local/fs/download{path}"


@pytest.mark.asyncio
async def test_a_range_gets_that_part_of_the_file(bootstrapped_client, user, tmp_path):
    video = tmp_path / "demo.mp4"
    video.write_bytes(BYTES)

    part = await bootstrapped_client.get(_url(video), headers={"Range": "bytes=1000-1099"})
    assert part.status_code == 206
    assert part.content == BYTES[1000:1100]
    assert part.headers["content-range"] == f"bytes 1000-1099/{len(BYTES)}"
    assert part.headers["content-type"] == "video/mp4"
    assert part.headers["content-disposition"].startswith("inline")
    # A part carries validators; without this the browser may keep showing an older version of the file.
    assert part.headers["cache-control"] == "no-cache"

    whole = await bootstrapped_client.get(_url(video))
    assert (whole.status_code, whole.content) == (200, BYTES)
    # Still streamed with no declared length: a file that grows while it is read must not break the answer.
    assert "content-length" not in whole.headers


@pytest.mark.asyncio
async def test_a_range_of_what_cannot_be_read_fails_before_the_answer_starts(bootstrapped_client, user, tmp_path):
    locked = tmp_path / "locked.mp4"
    locked.write_bytes(BYTES)
    locked.chmod(0)

    for path, status in ((tmp_path, 404), (locked, 403)):
        answer = await bootstrapped_client.get(_url(path), headers={"Range": "bytes=0-"})
        assert answer.status_code == status, path
