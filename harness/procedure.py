"""Deterministic procedure mode: a shell script instead of a model loop.

Use this when a task has a known answer shape and no judgement is required — inventory,
collection, rotation. It cannot spend tokens because there are none, and it cannot wander
because there is no model to wander. The script's own exit code is the verdict.

The procedure is embedded at pack time as PROCEDURE; bundle requirements are checked before
a single line of it runs, so an unpinned tool is a refusal, not a surprise.
"""

import json
import os
import subprocess
import tempfile
import time

from bundles.verify import bundle_state
from harness.protocol import reply

MAX_OUTPUT = 6000


def _agent():
    try:
        return AGENT  # injected by the packager
    except NameError:
        return {}


def _procedure():
    try:
        return PROCEDURE  # injected by the packager
    except NameError:
        return ""


def run_procedure(items):
    started = time.time()
    agent = _agent()
    script = _procedure()
    wall = int(agent.get("wall_seconds") or 60)

    if not script.strip():
        return reply("this agent has no procedure embedded; nothing was run")

    missing = []
    for bundle_id in agent.get("requires") or []:
        state = bundle_state(bundle_id)
        if not state["ok"]:
            missing.append("%s: %s" % (bundle_id, state["reason"]))
    usage = {"steps": 0, "tool_calls": 0, "tokens": 0, "elapsed_s": 0.0,
             "exit_code": None, "budget": {"wall_seconds": wall}, "exhausted": None}
    if missing:
        return reply("refused before running: this procedure needs unavailable bundles\n  " +
                     "\n  ".join(missing) + "\n\n--- usage: " + json.dumps(usage) + " ---")

    handle = tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False)
    shell = next((path for path in ("/bin/sh", "/bin/dash", "/bin/busybox")
                  if os.path.exists(path)), None)
    if shell is None:
        handle.close()
        os.unlink(handle.name)
        return reply("refused: this image has no shell to run a procedure with")
    try:
        handle.write(script)
        handle.close()
        done = subprocess.run([shell, "-eu", handle.name], capture_output=True, text=True,
                              timeout=wall, env=dict(os.environ, HARNESS_PROCEDURE="1"))
        usage["elapsed_s"] = round(time.time() - started, 1)
        usage["exit_code"] = done.returncode
        body = (done.stdout or "").strip()
        if done.returncode != 0:
            body = ("the procedure failed with exit %d\n\n%s\n\nstderr:\n%s" % (
                done.returncode, (done.stdout or "")[-1500:] or "(no stdout)",
                (done.stderr or "")[-1500:] or "(no stderr)"))
        elif not body:
            body = "the procedure completed with no output"
    except subprocess.TimeoutExpired:
        usage["elapsed_s"] = round(time.time() - started, 1)
        usage["exhausted"] = "wall_seconds"
        body = "the procedure exceeded its %ss wall budget and was killed" % wall
    finally:
        try:
            os.unlink(handle.name)
        except OSError:
            pass

    return reply(body[:MAX_OUTPUT] + "\n\n--- usage: " + json.dumps(usage) + " ---")
