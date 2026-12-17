"""Tool surface: the adapter's capabilities plus three primitives, and nothing else.

Capability names lose their dots for the model (`iam.list_principals` -> `iam_list_principals`)
because most model APIs restrict tool names to [A-Za-z0-9_-].
"""

import os
import re

MAX_OUTPUT = 6000
# A guardrail for the model, not a boundary: the container is the boundary.
READ_ONLY_BLOCKERS = re.compile(
    r"(^|[\s;&|])(rm|rmdir|mv|cp|chmod|chown|chgrp|ln|truncate|dd|mkfs|mount|umount|"
    r"useradd|usermod|userdel|groupadd|groupmod|groupdel|passwd|chpasswd|sudo|su|kill|"
    r"systemctl|service|apt|apt-get|dpkg|pip|pip3|npm|yarn|docker|podman|terraform|"
    r"kubectl|helm|aws|gcloud|az|psql|mysql|redis-cli|curl|wget)\b", re.IGNORECASE)


def _short(name):
    return name.replace(".", "_")


# Deny by default. An agent gets its declared intents and nothing else unless its build says
# otherwise, in writing, in the repo -- because a tool nobody asked for is a capability nobody
# reviewed. Opt in with "tools": {"shell": true} and be ready to explain why.
DEFAULT_SURFACE = {"shell": False, "read_file": False, "write_file": False}


def surface(allow):
    """Which non-capability tools this agent was built with. Missing keys mean denied."""
    merged = dict(DEFAULT_SURFACE)
    merged.update({k: bool(v) for k, v in (allow or {}).items() if k in DEFAULT_SURFACE})
    return merged


def build(adapter, policy="read_only", allow=None):
    tools = [{"name": _short(c["name"]), "description": c["description"],
              "parameters": c.get("parameters") or {"type": "object", "properties": {}}}
             for c in adapter.capabilities()]
    allowed = surface(allow)
    if allowed["shell"]:
        tools.append({"name": "shell",
                      "description": "Run a shell command in this container. Read-only policy "
                                     "blocks mutating commands.",
                      "parameters": {"type": "object",
                                     "properties": {"cmd": {"type": "string"},
                                                    "timeout_s": {"type": "integer"}},
                                     "required": ["cmd"]}})
    if allowed["read_file"]:
        tools.append({"name": "read_file",
                      "description": "Read a text file.",
                      "parameters": {"type": "object",
                                     "properties": {"path": {"type": "string"},
                                                    "max_bytes": {"type": "integer"}},
                                     "required": ["path"]}})
    if policy != "read_only" and allowed["write_file"]:
        tools.append({"name": "write_file",
                      "description": "Write a text file (mutate policy only).",
                      "parameters": {"type": "object",
                                     "properties": {"path": {"type": "string"},
                                                    "content": {"type": "string"}},
                                     "required": ["path", "content"]}})
    return tools


def execute(name, args, adapter, policy="read_only", allow=None):
    args = args or {}
    allowed = surface(allow)

    if name == "shell":
        # The surface is a boundary, not a hint: an agent built without shell must refuse a
        # shell call even if the model invents one. The tool being absent from the list is not
        # enough on its own -- a prompt can still produce the call.
        if not allowed["shell"]:
            return ("refused: this agent was built capabilities-only; it has no shell. Report "
                    "what you would run instead, or name the capability that would answer this.")
        command = str(args.get("cmd") or "").strip()
        if not command:
            return "error: empty command"
        if policy == "read_only":
            blocked = READ_ONLY_BLOCKERS.search(command)
            if blocked:
                return ("refused: %r is a mutating or networked command and this agent runs "
                        "read-only. Report what you would run instead." % blocked.group(2))
        timeout = max(1, min(int(args.get("timeout_s") or 30), 60))
        code, out, err = adapter.run(["sh", "-c", command], timeout=timeout)
        body = ((out or "") + (err or "")).strip()
        return ("exit %s\n%s" % (code, body[:MAX_OUTPUT] or "(no output)"))

    if name == "read_file":
        if not allowed["read_file"]:
            return "refused: this agent was built capabilities-only; it has no file reads"
        path = str(args.get("path") or "")
        limit = max(1, min(int(args.get("max_bytes") or 20000), 200000))
        try:
            with open(path, "r", errors="replace") as handle:
                return handle.read(limit)
        except OSError as error:
            return "error: %s" % error

    if name == "write_file":
        if policy == "read_only":
            return "refused: this agent runs read-only"
        if not allowed["write_file"]:
            return "refused: this agent was built without file writes"
        path = str(args.get("path") or "")
        if not path.startswith(("/tmp/", "/workspace/")):
            return "refused: writes are limited to /tmp and /workspace"
        os.makedirs(os.path.dirname(path) or "/tmp", exist_ok=True)
        with open(path, "w") as handle:
            handle.write(str(args.get("content") or ""))
        return "wrote %d bytes to %s" % (len(str(args.get("content") or "")), path)

    for capability in adapter.capabilities():
        if _short(capability["name"]) == name:
            try:
                return adapter.call(capability["name"], args)[:MAX_OUTPUT]
            except Exception as error:
                return "error: adapter raised %s: %s" % (type(error).__name__, error)

    return "error: unknown tool %r; available: %s" % (
        name, ", ".join(t["name"] for t in build(adapter, policy, allow)))
