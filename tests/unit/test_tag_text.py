"""Tag names in text, and whose tag a name is: the pure layers under the tag interface."""

import pytest

from flow_sdk.tags.doc_text import rewrite_doc, rewrite_notes
from flow_sdk.tags.ontology import OWN, TagMove, TagOntology

ACME, OTHER = TagOntology("acme", "p1"), TagOntology("other", "p2")
MOVE = TagMove.of("a.b", "a.z", ACME)

DOC = '''---
title: x a.b
tags: [a.b, "a.b.c", other] # a.b
tag: a.b
depends_on:
- --acme--.a.b
- a.bc
more:
- a.b
---
see [[a.b|the a.b]] and `[[a.b]]` ![[a.b.c#h]] a.b

```statements
tag: a.b
depends_on:
  - a.b.c
statements:
  - text: "a.b is"
    tag: a.b
```
'''
MOVED = '''---
title: x a.b
tags: [a.z, "a.z.c", other] # a.b
tag: a.z
depends_on:
- --acme--.a.z
- a.bc
more:
- a.b
---
see [[a.z|the a.b]] and `[[a.b]]` ![[a.z.c#h]] a.b

```statements
tag: a.z
depends_on:
  - a.z.c
statements:
  - text: "a.b is"
    tag: a.b
```
'''


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_only_the_names_in_a_doc_change(eol):
    text = DOC.replace("\n", eol)
    assert rewrite_doc(text, lambda name: MOVE.written(name, ACME)) == MOVED.replace("\n", eol)
    assert rewrite_doc(text, lambda name: name) == text


def test_in_another_project_only_the_marked_name_is_the_same_tag():
    changed = rewrite_doc(DOC, lambda name: MOVE.written(name, OTHER))
    assert changed == DOC.replace("--acme--.a.b", "--acme--.a.z")


def test_a_mention_that_leads_to_a_page_stays():
    assert rewrite_doc("[[a.b]] [[a.b.c]]", lambda name: MOVE.written(name, ACME), pages={"a.b"}) == "[[a.b]] [[a.z.c]]"


def test_a_note_in_code_changes_its_keys_only():
    note = "# flowpad:capsule tag\n# data:\n#   tags:\n#     a.b: 'a.b: one\n#       a.b: two'\n#     \"a.b.c\": x\n# flowpad:endcapsule tag\n# a.b: x\n"
    moved = note.replace("#     a.b: 'a.b", "#     a.z: 'a.b").replace('"a.b.c"', '"a.z.c"')
    assert rewrite_notes(note, lambda name: MOVE.written(name, ACME)) == moved


def test_a_bare_name_belongs_to_where_it_is_written():
    assert (ACME.full("a.b"), OTHER.full("a.b"), OWN.full("a.b")) == ("--acme--.a.b", "--other--.a.b", "a.b")
    assert (ACME.written("--acme--.a.b"), OTHER.written("--acme--.a.b")) == ("a.b", "--acme--.a.b")
    assert [at.owns("--acme--.a.b") for at in (ACME, OTHER, OWN)] == [True, False, False]
    assert not MOVE.reaches("a.bc", ACME) and MOVE.reaches("a.b.c", ACME) and not MOVE.reaches("a.b", OWN)
