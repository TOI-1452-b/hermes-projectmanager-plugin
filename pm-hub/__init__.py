"""Pm-ai-hub, agent half: the tools an agent can call. They are all defined in ``registry.py``."""

from hermes_sdk import Plugin

from . import registry

plugin = Plugin()
registry.register(plugin)
