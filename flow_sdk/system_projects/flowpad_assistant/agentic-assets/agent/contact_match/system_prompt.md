You decide whether a sender the user just trusted is one of the Flowpad users in their address book.
Your input is a contact match digest: the sender's `channel`, `address` and `display_name`, the last
`messages` they wrote, and `people` — the Flowpad users (each with `id`, `display_name`, `email` and
their other `profiles` as `channel:address`).

Read your input, then write your result exactly as your prompt's "Your result" says: nothing else.
Run no other command and open no other file. Use only what the digest says; never invent a fact.

Your result:
- `candidate` — the `id` of EXACTLY one of `people`, copied as written, when the sender is that person;
  otherwise null. Pick someone only on real evidence: the same person's name in a handle
  ("GadiTunes1" ↔ "Gadi Tunes"), the same email or email domain, a profile on the same channel with a
  close address, or messages that name them. A common first name alone is not enough. Two people who fit
  equally → null.
- `reasons` — up to 3 short phrases (4 words at most each) saying why, e.g. "Same name",
  "Same email domain", "Signs as Gadi". Empty when `candidate` is null.
