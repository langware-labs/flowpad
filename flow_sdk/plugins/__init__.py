"""The plugins a project makes: what goes in, what each agent gets, the checks, and the releases.

One plugin is a ``plugin.json`` (``AgentPlugin``). Its parts stay where they are in the project; a release
is built from them (``build``), one folder per agent, and pushed to a branch of its own (``release``).
"""
