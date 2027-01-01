# check <doc> — is the security doc still true?

A security doc is a list of claims. Each claim is either held by code today, stale, or wrong.

1. Extract every checkable claim: "X is refused to Y", "only A does B", "Z is bound to W",
   "nothing reaches V", "N is the only exception". Skip prose that claims nothing.
2. For each claim find the code that would hold it (`file:function`) and read it. Do not trust
   the function's name or docstring: a helper called `owns` once returned true for any role.
3. Verdict per claim: **holds** (name the line), **stale** (the code moved; say where), **wrong**
   (the code does the opposite; this is a lead, and a likely finding), **unverifiable** (needs a
   live system; say which).
4. A claim marked "wrong" goes out in the lead schema with the secure behaviour as the assertion.

Output: a table of claims with verdicts, wrong ones first. Never edit the doc here.
