"""Pack an agent into one script, hash it, and emit the Diverge template body.

The artifact of an agent is a single text file plus its sha256. Nothing is installed at run
time, so the hash is the whole distribution story.
"""

import hashlib
import json
import os
import pprint
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Dependency order: each module may use names defined above it, and none may import another
# of ours at run time (imports are stripped for the bundle and kept for the tests).
MODULES = [
    "harness/protocol.py",
    "harness/budget.py",
    "harness/decode.py",
    "harness/llm.py",
    "bundles/verify.py",
    "adapters/base.py",
    "adapters/iam/linux.py",
    "adapters/iam/aws.py",
    "adapters/iam/gcp.py",
    "adapters/iam/keycloak.py",
    "adapters/registry.py",
    "harness/tools.py",
    "harness/core.py",
    "harness/procedure.py",
]

OURS = ("harness", "adapters", "bundles")


def sanitise(source):
    """Make a module safe to inline.

    Two transformations, both load-bearing:
      - drop imports of our own packages (the bundle is one flat namespace);
      - drop a trailing `if __name__ == "__main__":` block. The container executes the
        bundle as __main__, so a CLI shim would run *and exit* before the entry point.
    """
    marker = 'if __name__ == "__main__":'
    cut = source.find(marker)
    if cut != -1:
        source = source[:cut].rstrip() + "\n"
    kept = []
    for line in source.splitlines():
        head = line.strip()
        if head.startswith(("from ", "import ")):
            parts = head.replace("from ", "").replace("import ", "").split()[0]
            if parts.split(".")[0] in OURS:
                continue
        kept.append(line)
    return "\n".join(kept)


def definition(agent_dir):
    path = os.path.join(agent_dir, "agent.json")
    with open(path) as handle:
        data = json.load(handle)
    prompt = os.path.join(agent_dir, "prompt.md")
    if os.path.exists(prompt):
        with open(prompt) as handle:
            data["system"] = handle.read().strip()
    if not data.get("name"):
        raise SystemExit("%s: agent.json needs a name" % agent_dir)
    # The python-agent runtime installs `requirements` with pip at registration, from the
    # network, inside the container — measured: `six 1.17.0` on the vendor image. That is
    # arbitrary code at registration and exactly the supply chain this repo exists to avoid.
    # Our agents bundle nothing; a third-party import is a decision, not a field.
    if data.get("requirements"):
        raise SystemExit("%s: requirements are not allowed — vendor the code or pin a bundle "
                         "binary instead of pip-installing at registration" % agent_dir)
    return data


def literal(text):
    """Embed a script so the artifact stays readable but can never break the bundle."""
    if "'''" not in text and not text.endswith("\\"):
        return "r'''\n" + text.rstrip("\n") + "\n'''"
    return repr(text)


def pack(agent_dir):
    data = definition(agent_dir)
    with open(os.path.join(ROOT, "bundles", "manifest.json")) as handle:
        bundles = json.load(handle)
    subset = {k: data[k] for k in
              ("name", "mode", "permutation", "policy", "llm_url", "model", "llm_style",
               "budget", "requires", "wall_seconds", "system", "tools", "capabilities_only")
              if k in data}
    # repr-shaped (Python literals, not JSON): the bundle is source, and JSON's false/null
    # are not Python.
    header = ("AGENT = " + pprint.pformat(subset, width=96, sort_dicts=True) +
              "\n\nBUNDLES = " + pprint.pformat(bundles, width=96, sort_dicts=True) + "\n")
    parts = [header]
    if data.get("mode") == "procedure":
        relative = data.get("script_path")
        if not relative:
            raise SystemExit("%s: procedure mode needs script_path" % agent_dir)
        with open(os.path.join(ROOT, relative)) as handle:
            script = handle.read()
        parts.append("# ---- procedure: %s ----\nPROCEDURE = %s\n" % (relative, literal(script)))
        entry = "run_procedure(input)"
    else:
        entry = "main(input)"
    for relative in MODULES:
        with open(os.path.join(ROOT, relative)) as handle:
            parts.append("# ---- %s ----\n%s" % (relative, sanitise(handle.read())))
    source = "\n\n".join(parts) + "\n\n" + entry + "\n"
    compile(source, "<bundle:%s>" % data["name"], "exec")  # fail here, not in the container
    return data, source


def main(argv):
    if not argv:
        raise SystemExit("usage: package.py agents/<name> [agents/<name> ...]")
    for agent_dir in argv:
        data, source = pack(agent_dir)
        out_dir = os.path.join(agent_dir, "dist")
        os.makedirs(out_dir, exist_ok=True)
        artifact = os.path.join(out_dir, data["name"] + ".py")
        with open(artifact, "w") as handle:
            handle.write(source)
        digest = hashlib.sha256(source.encode()).hexdigest()
        with open(artifact + ".sha256", "w") as handle:
            handle.write(digest + "  " + os.path.basename(artifact) + "\n")
        template = {"type": "agent", "image": data["image"],
                    "extra_memory": int(data.get("extra_memory") or 0),
                    "extra_disk": int(data.get("extra_disk") or 0),
                    "arguments": {"python": source}}
        with open(os.path.join(out_dir, "template.json"), "w") as handle:
            json.dump(template, handle, indent=2)
        print("%-16s %6d bytes  sha256=%s" % (data["name"], len(source), digest))
        print("                 -> %s" % artifact)
        print("                 -> %s" % os.path.join(out_dir, "template.json"))


if __name__ == "__main__":
    main(sys.argv[1:])
