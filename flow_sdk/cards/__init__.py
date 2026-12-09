"""Cards — typed blocks in plain markdown docs, and the tree of index tables that links them.

A **card** is a fenced ``card`` block in an ordinary markdown doc; a doc may hold several. Its body
is a YAML mapping: ``id`` (unique in the doc), ``kind`` (a ``data_schema`` kind) and that kind's
fields::

    ```card
    id: tapo
    kind: device.brand
    status: route
    ```

An **index** is an ``index.md`` holding exactly one GitHub-style table, no YAML; the first cell of a
row may link to a child — a doc of cards, or another folder's ``index.md``. The folders are the tree.

``blocks`` reads and writes cards, ``table`` reads index tables, ``tree`` walks from a root index,
``check`` gathers every problem. ``flow cards check|tree|show|put|drop`` is the command line. The
fence scanner is lw's (``flow_sdk.lw.blocks.scan_fences``); statements blocks are not cards.
"""
