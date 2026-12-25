"""Boot lift: contacts that are one person become one contact.

Every roster, message and account used to be matched to a contact by its own rule, so one person could sit in several
rows (a help desk sender beside the contact with that Flowpad account). A person is known by their keys now
(``contacts.identity``), and rows that share one are joined: accounts, trust and a block are kept, a block wins over
trust. Rows that are the local person join their own row. Two rows that share only a phone number and that the user
judged differently are left apart and reported. What was held from somebody stays held: nothing runs because of this.
A second run finds nothing.
Approved by the user (2026-12-25).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field


@dataclass
class Report:
    dry_run: bool = True
    moved: list[str] = field(default_factory=list)
    apart: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [f"contacts: {'would join' if self.dry_run else 'joined'} {len(self.moved)} duplicate(s)"]
        if self.apart:
            out.append("contacts: share a phone number, judged differently, left apart: " + ", ".join(self.apart))
        return out


async def lift(*, dry_run: bool = True) -> Report:
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    report = Report(dry_run=dry_run)
    contacts_and_me = ExpressionNode(op=QueryOp.OR, operands=[
        ExpressionNode(op=QueryOp.IS_NULL, operands=["uname"]),
        ExpressionNode(op=QueryOp.IN, operands=["uname", ["", "local"]]),
    ])
    rows = await User.get_all(QueryFilter(match=contacts_and_me)) or []
    rows.sort(key=lambda row: (not row.is_local, not row.email, not row.user_id, str(row.created_date or "")))
    holders: dict[str, list[User]] = defaultdict(list)
    for row in rows:
        for key in row.person_keys:
            holders[key].append(row)
    done: set[str] = set()
    changed: set[str] = set()
    for person in rows:  # the best row of each person comes first, and takes the others
        if str(person.id) in done:
            continue
        done.add(str(person.id))
        joining: list[User] = []
        while True:  # each row taken may bring a key that leads to one more
            sharing = [row for key in person.person_keys for row in holders[key] if str(row.id) not in done]
            other = next(filter(person.is_same_person, sharing), None)
            if other is None:
                break
            person.take(other)
            done.add(str(other.id))
            joining.append(other)
        report.moved += [str(row.id)[:8] for row in joining]
        report.apart += [str(person.id)[:8]] if sharing else []
        if joining and not dry_run:
            changed.update((await person.absorb(joining)).person_keys)
    await User.refresh_shown(changed)
    return report
