"""A rule step: the pull requests the message the rule ran for is about, as their links.

Read, never guessed: a message that IS a pull request's (its own address) is about that one; any other is about
those its text links to, in a repository that is a project here. The links are built from the repository and the
number alone, so nothing else a sender wrote reaches the prompt they go into.
"""
import re

from flow_sdk.automations.operations import message_of
from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue
from flow_sdk.stream_inbox.filing import linked_here

_PULL_REQUEST = re.compile(r"github\.com/([a-z0-9-]+)/([a-z0-9._-]+)/pull/([1-9][0-9]*)(?![\w-])")


async def _pull_requests(text: str) -> list[str]:
    found = (_PULL_REQUEST.match(page) for page in await linked_here(text))
    return list(dict.fromkeys("https://github.com/{}/{}/pull/{}".format(*pr.groups()) for pr in found if pr))


async def call(input=None, *, context) -> ReturnedValue:
    message = await message_of(context.event) if getattr(context, "event", None) is not None else None
    if message is None:
        return ReturnedValue.not_applicable("This run is not about a message.")
    found = await _pull_requests(message.origin_url or "") or await _pull_requests(message.text or "")
    if not found:
        return ReturnedValue.not_applicable("The message links to no pull request of a project here.")
    return ReturnedValue.satisfied(", ".join(found), value=" ".join(found))
