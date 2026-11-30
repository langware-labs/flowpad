"""A help desk's optional agent, as the desk's own page sets it up and lists it, and what staff say about a ticket."""

from __future__ import annotations

from enum import StrEnum


class TicketVerdict(StrEnum):
    """What the desk's staff (its support agent too) say about a ticket."""

    #: The customer confirmed it is solved: the ticket closes now.
    CLOSED = "closed"
    #: The desk believes it is solved: the hub closes it after the desk's days unless somebody writes in it.
    SOLVED = "solved"
