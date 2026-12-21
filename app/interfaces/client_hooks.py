"""Project-local routing hooks, extensions and fallback rules."""

import json
import re

from app.interfaces.client_config import (
    GUIDANCE,
    clean_json,
    command_hook,
    member_span,
    remove_formatted_member,
    unique,
)
from app.interfaces.extensions import extension
from app.interfaces.harnesses import HARNESSES


def hook_index(groups, managed):
    """Only accept a dedicated, unchanged FireLens hook group."""
    if not isinstance(groups, list):
        raise ValueError("Expected a list of hook groups")
    found = None
    for index, group in enumerate(groups):
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            raise ValueError("Expected a group of hooks")
        if group == managed:
            if found is not None:
                raise ValueError("FireLens hook was duplicated")
            found = index
            continue
        for hook in group["hooks"]:
            if not isinstance(hook, dict):
                raise ValueError("Expected a hook object")
            command = hook.get("command")
            if isinstance(command, str) and re.search(
                r"""\bfirelens['"]?\s+route\b""", command
            ):
                raise ValueError("FireLens hook was edited or duplicated")
    return found


def edit_hook(previous, client, executable, install):
    """Prepend a dedicated hook without formatting or exposing other settings."""
    events = command_hook(client, executable)
    event = next(iter(events))
    group = events[event][0]
    initial = json.dumps({"hooks": events}, indent=2) + "\n"
    if previous is None:
        return initial if install else None
    if previous == initial:
        return previous if install else None

    comments = client == "gemini"
    cleaned = clean_json(previous, comments)
    doc = json.loads(cleaned, object_pairs_hook=unique)
    if not isinstance(doc, dict) or not isinstance(doc.get("hooks", {}), dict):
        raise ValueError("Expected a JSON object with a hooks map")
    hooks = doc.get("hooks", {})
    groups = hooks.get(event, [])
    index = hook_index(groups, group)
    if install == (index is not None):
        return previous

    # Insert the smallest missing part. Each possible insertion has a distinct
    # prefix, so uninstall can restore existing empty objects and arrays too.
    root = cleaned.index("{")
    slots = [(root, doc, "hooks", '"hooks": ' + json.dumps(events))]
    if "hooks" in doc:
        start = member_span(cleaned, root, "hooks")[2]
        member = json.dumps(event) + ": " + json.dumps([group])
        slots.append((start, hooks, event, member))
        if event in hooks:
            start = member_span(cleaned, start, event)[2]
            slots.append((start, groups, 0, json.dumps(group)))

    if install:
        start, container, _, member = slots[-1]
        fragment = "\n  " + member + ("," if container else "\n")
        edited = previous[: start + 1] + fragment + previous[start + 1 :]
        doc.setdefault("hooks", {}).setdefault(event, []).insert(0, group)
    else:
        for start, container, key, member in slots:
            fragment = "\n  " + member + ("," if len(container) > 1 else "\n")
            if previous.startswith(fragment, start + 1):
                edited = previous[: start + 1] + previous[start + 1 + len(fragment) :]
                del container[key]
                break
        else:
            # An editor reformatted the settings or added other handlers.
            edited = remove_formatted_member(previous, cleaned, slots[-1][0], index)
            del groups[index]
    if json.loads(clean_json(edited, comments), object_pairs_hook=unique) != doc:
        raise ValueError("Edit would affect other settings")
    return edited


def edit_routing(previous, client, executable, install):
    routing = HARNESSES[client].routing
    if routing == "hook":
        return edit_hook(previous, client, executable, install)
    if routing == "extension":
        content = extension(client, executable)
    else:
        content = "---\nalwaysApply: true\n---\n\n" + GUIDANCE
    if previous is not None and previous != content:
        raise ValueError("Refusing to replace a different project extension or rule")
    return content if install else None
