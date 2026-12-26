"""Pm-ai-hub, agent half: the tools an agent can call (``registry.py``) and the way back for the
owner's answers (``answers.py``), and the wall around each role (``wall.py``)."""

from hermes_sdk import Plugin

from . import answers, registry, wall

plugin = Plugin()
registry.register(plugin)
answers.register(plugin)
wall.register(plugin, frozenset(entry.name for entry in registry.TOOLS))
plugin.skill("ceo", "skills/ceo/SKILL.md", "Playbook of the Pm-ai-hub CEO: start projects and keep them on track")
plugin.skill("project-manager", "skills/project-manager/SKILL.md",
             "Playbook of a Pm-ai-hub Project Manager: plan, work, report and hand in")
