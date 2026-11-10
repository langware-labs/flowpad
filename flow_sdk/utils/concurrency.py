import asyncio
import os
from typing import Literal, overload

import anyio

recommended_concurrency_limit = min(32, (os.cpu_count() or 1) + 4)


@overload
async def read_files_in_parallel(
    files: list[str],
    mode: Literal["rb"],
    encoding: str | None = None,
    return_errors: bool = True,
    offsets: list[int] | None = None,
    lengths: list[int] | None = None,
) -> list[bytes]: ...


@overload
async def read_files_in_parallel(
    files: list[str],
    mode: Literal["r"] = "r",
    encoding: str | None = None,
    return_errors: bool = True,
    offsets: list[int] | None = None,
    lengths: list[int] | None = None,
) -> list[str]: ...


async def read_files_in_parallel(
    files: list[str],
    mode: Literal["r", "rb"] = "r",
    encoding: str | None = None,
    return_errors: bool = True,
    offsets: list[int] | None = None,
    lengths: list[int] | None = None,
) -> list[str] | list[bytes]:
    """
    Read the content of multiple files concurrently.
    Returns a list of file contents, and an error message if unable to read a file.
    """
    if offsets is None:
        offsets = [0] * len(files)
    if lengths is None:
        lengths = [-1] * len(files)

    async def read_file_content(path, offset, length, semaphore, mode, encoding):
        async with semaphore:
            try:
                async with await anyio.open_file(path, mode=mode, encoding=encoding) as file:
                    await file.seek(offset)
                    return await file.read(length)
            except Exception as e:
                if return_errors:
                    return str(e)  # Return error message as content if unable to read
                else:
                    raise e

    file_read_semaphore = asyncio.Semaphore(recommended_concurrency_limit)
    return await asyncio.gather(
        *(
            read_file_content(path, offset, length, file_read_semaphore, mode, encoding)
            for path, offset, length in zip(files, offsets, lengths)
        )
    )
