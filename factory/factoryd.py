#!/usr/bin/env python3
"""A loopback service over the factory's own scripts.

The factory is a set of commands a person runs: package an agent, scan the
image, publish it, attest it, deploy the template. Each takes seconds to
minutes and prints as it goes, which makes them useless to a UI if it has to
wait on one blocking request.

So each becomes a *job*: the service accepts it, answers immediately with an
id, runs the script in a thread, and keeps the output as lines anyone can read
back. Nothing here reimplements the factory; every job is one of its scripts,
run from the repository root with the same arguments a person would type.

    python3 factory/factoryd.py --port 8790

Endpoints (JSON, loopback only):

    GET  /api/health                 what this is, and how many jobs are known
    GET  /api/agents                 each agent, its bundle digest and build state
    GET  /api/jobs                   every job, newest first, without its lines
    POST /api/jobs                   {"kind": "pack", "params": {"name": "…"}} -> {"id": "…"}
    GET  /api/jobs/<id>              one job: state, exit code, and its last lines
    POST /api/jobs/<id>/cancel       stop the script if it is still running
    GET  /api/handoff                the outcome queue the harness writes
    GET  /api/receipts               attestation receipts on disk

Bound to 127.0.0.1 and nothing else. It runs only the five kinds below, each
with validated arguments: it is not a shell, and a request cannot name a
script of its own.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERBOSE = False

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = os.path.join(ROOT, "agents")
RECEIPTS = os.path.join(ROOT, "receipts")
VERSION = open(os.path.join(ROOT, "VERSION")).read().strip() if os.path.exists(os.path.join(ROOT, "VERSION")) else "0"

# A bundle name, a tag, an image reference: plain, short, no leading dash (the
# CLI would read it as a flag) and no control characters.
PLAIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$")

MAX_LINES = 4000

JOBS = {}
JOBS_LOCK = threading.Lock()


def diverge_binary():
    local = os.path.expanduser("~/.diverge/bin/diverge")
    if os.path.exists(local):
        return local
    return shutil.which("diverge") or "diverge"


def handoff_path():
    configured = os.environ.get("HARNESS_HANDOFF")
    if configured:
        return os.path.expanduser(configured)
    return os.path.expanduser("~/.local/state/microharness/handoff.jsonl")


class Job:
    def __init__(self, kind, params, argv):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.params = params
        self.argv = argv
        self.state = "queued"
        self.lines = []
        self.returncode = None
        self.started = None
        self.ended = None
        self.error = None
        self.process = None
        self.extra = {}
        self.cancelled = False

    def add(self, line):
        self.lines.append(line.rstrip("\n"))
        if len(self.lines) > MAX_LINES:
            del self.lines[: len(self.lines) - MAX_LINES]

    def summary(self):
        return {
            "id": self.id,
            "kind": self.kind,
            "params": self.params,
            "state": self.state,
            "returncode": self.returncode,
            "started": self.started,
            "ended": self.ended,
            "lines": len(self.lines),
            "error": self.error,
            "result": self.extra,
        }

    def detail(self, tail=400):
        full = self.summary()
        full["argv"] = self.argv
        full["output"] = self.lines[-tail:]
        return full


def validate(params, key, required=True, pattern=PLAIN):
    value = params.get(key)
    if value is None or value == "":
        if required:
            raise ValueError("%s is required" % key)
        return None
    if not isinstance(value, str) or not pattern.match(value):
        raise ValueError("%s is not a plain name: %r" % (key, value))
    return value


def agent_dir(name):
    """`agents/<name>`, and never anything outside `agents/`."""
    validate({"name": name}, "name")
    path = os.path.join(AGENTS, name)
    if not os.path.isdir(path):
        raise ValueError("no agent named %r" % name)
    return path


def build_argv(kind, params):
    """The command a person would type, for each kind. Nothing else is runnable."""
    python = os.environ.get("PYTHON", "python3")

    if kind == "pack":
        return [python, "factory/package.py", os.path.join("agents", agent_name(params))]

    if kind == "test":
        return [python, "-m", "unittest", "discover", "-s", "tests"]

    if kind == "scan":
        argv = [python, "factory/scan.py"]
        image = validate(params, "image", required=False)
        if image:
            argv += ["--image", image]
        return argv

    if kind == "publish":
        argv = [python, "factory/publish.py"]
        tag = validate(params, "tag", required=False)
        if tag:
            argv += ["--tag", tag]
        return argv

    if kind == "attest":
        argv = [python, "factory/attest.py"]
        for key in ("image", "agent", "store-digest"):
            value = validate(params, key, required=False)
            if value:
                argv += ["--" + key, value]
        return argv

    if kind == "deploy":
        name = agent_name(params)
        return [diverge_binary(), "run", "agents", "templates", "create", deploy_payload(name)]

    raise ValueError("unknown kind %r; this service runs pack, test, scan, publish, attest, deploy" % kind)


def agent_name(params):
    name = validate(params, "name")
    agent_dir(name)
    return name


def deploy_payload(name):
    """The template request, from what `package.py` wrote for this agent."""
    path = os.path.join(AGENTS, name, "dist", "template.json")
    if not os.path.exists(path):
        raise ValueError("%s has no dist/template.json: pack it first" % name)
    with open(path) as handle:
        template = json.load(handle)
    template.pop("type", None)  # the CLI's request carries the image, not the kind
    return json.dumps(template, separators=(",", ":"))


def run_job(job):
    job.state = "running"
    job.started = time.time()
    try:
        job.process = subprocess.Popen(
            job.argv,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=dict(os.environ, PYTHONUNBUFFERED="1"),
        )
        assert job.process.stdout is not None
        for line in job.process.stdout:
            job.add(line)
        job.returncode = job.process.wait()
        if job.cancelled:
            job.state = "cancelled"
        else:
            job.state = "done" if job.returncode == 0 else "failed"
        if job.kind == "deploy" and job.returncode == 0:
            job.extra["template"] = parse_template_id(job.lines)
    except Exception as error:  # the script could not start at all
        job.state = "failed"
        job.error = "%s: %s" % (type(error).__name__, error)
    finally:
        job.ended = time.time()


def parse_template_id(lines):
    """`templates create` prints the template it made; keep its id if it does."""
    for line in reversed(lines):
        text = line.strip()
        if text.startswith("{"):
            try:
                payload = json.loads(text)
            except ValueError:
                continue
            for key in ("id", "template", "exists"):
                value = payload.get(key)
                if isinstance(value, str):
                    return value
            added = payload.get("added")
            if isinstance(added, dict) and isinstance(added.get("id"), str):
                return added["id"]
    return None


def start(kind, params):
    argv = build_argv(kind, params)
    job = Job(kind, params, argv)
    with JOBS_LOCK:
        JOBS[job.id] = job
    threading.Thread(target=run_job, args=(job,), daemon=True).start()
    return job


def agent_summary(name):
    path = os.path.join(AGENTS, name)
    config_path = os.path.join(path, "agent.json")
    config = {}
    if os.path.exists(config_path):
        try:
            with open(config_path) as handle:
                config = json.load(handle)
        except ValueError:
            config = {"error": "agent.json is not JSON"}

    # `package.py` writes `<bundle>.py` and `<bundle>.py.sha256` into dist/.
    digest = None
    for suffix in (".py.sha256", ".sha256"):
        digest_path = os.path.join(path, "dist", name + suffix)
        if os.path.exists(digest_path):
            digest = open(digest_path).read().split()[0]
            break

    procedure = config.get("mode") == "procedure"
    return {
        "name": name,
        "kind": "procedure" if procedure else "microharness",
        "permutation": config.get("permutation"),
        "policy": config.get("policy"),
        "model": config.get("model") if not procedure else None,
        "script": config.get("script_path") if procedure else None,
        "requires": config.get("requires") if procedure else None,
        "budget": config.get("budget") if not procedure else {"wall_seconds": config.get("wall_seconds")},
        "digest": digest,
        "packed": digest is not None,
        "template": os.path.exists(os.path.join(path, "dist", "template.json")),
        "image": config.get("image"),
    }


def agents_listing():
    if not os.path.isdir(AGENTS):
        return []
    names = sorted(
        entry for entry in os.listdir(AGENTS) if os.path.isdir(os.path.join(AGENTS, entry))
    )
    return [agent_summary(name) for name in names]


def handoff_listing(limit=200):
    path = handoff_path()
    if not os.path.exists(path):
        return {"path": path, "exists": False, "entries": []}
    entries = []
    with open(path) as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                entries.append(json.loads(text))
            except ValueError:
                entries.append({"unparsed": text})
    return {"path": path, "exists": True, "entries": entries[-limit:]}


def receipts_listing():
    if not os.path.isdir(RECEIPTS):
        return []
    out = []
    for entry in sorted(os.listdir(RECEIPTS), reverse=True):
        path = os.path.join(RECEIPTS, entry)
        if os.path.isfile(path):
            stat = os.stat(path)
            out.append({"name": entry, "bytes": stat.st_size, "modified": int(stat.st_mtime)})
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "factoryd/" + VERSION

    def log_message(self, fmt, *args):  # quiet by default: the console polls
        if VERBOSE:
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))
            sys.stderr.flush()

    def send_json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def fail(self, status, message):
        self.send_json({"error": message}, status)

    def read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode()
        try:
            return json.loads(raw)
        except ValueError as error:
            raise ValueError("the body is not JSON: %s" % error)

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/") or "/"
        try:
            if path == "/api/health":
                return self.send_json(
                    {
                        "ok": True,
                        "service": "factoryd",
                        "version": VERSION,
                        "root": ROOT,
                        "jobs": len(JOBS),
                        "handoff": handoff_path(),
                    }
                )
            if path == "/api/agents":
                return self.send_json({"agents": agents_listing()})
            if path == "/api/jobs":
                with JOBS_LOCK:
                    jobs = sorted(JOBS.values(), key=lambda j: j.started or 0, reverse=True)
                return self.send_json({"jobs": [job.summary() for job in jobs]})
            if path.startswith("/api/jobs/"):
                job_id = path.split("/")[3]
                job = JOBS.get(job_id)
                if not job:
                    return self.fail(404, "no job %r" % job_id)
                return self.send_json({"job": job.detail()})
            if path == "/api/handoff":
                return self.send_json(handoff_listing())
            if path == "/api/receipts":
                return self.send_json({"receipts": receipts_listing()})
            return self.fail(404, "no such endpoint: %s" % path)
        except Exception as error:
            return self.fail(500, "%s: %s" % (type(error).__name__, error))

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        try:
            if path == "/api/jobs":
                body = self.read_body()
                kind = body.get("kind")
                params = body.get("params") or {}
                if not isinstance(params, dict):
                    return self.fail(400, "params must be an object")
                job = start(kind, params)
                return self.send_json({"id": job.id, "kind": job.kind, "argv": job.argv}, 202)
            if path.startswith("/api/jobs/") and path.endswith("/cancel"):
                job_id = path.split("/")[3]
                job = JOBS.get(job_id)
                if not job:
                    return self.fail(404, "no job %r" % job_id)
                if job.process and job.state == "running":
                    job.cancelled = True
                    job.process.terminate()
                    return self.send_json({"cancelled": job.id})
                return self.fail(409, "job %s is %s, not running" % (job.id, job.state))
            return self.fail(404, "no such endpoint: %s" % path)
        except ValueError as error:
            return self.fail(400, str(error))
        except Exception as error:
            return self.fail(500, "%s: %s" % (type(error).__name__, error))


def main(argv=None):
    global VERBOSE
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--verbose", action="store_true", help="log every request to stderr")
    args = parser.parse_args(argv)
    VERBOSE = args.verbose
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print("factoryd %s on http://%s:%d — root %s" % (VERSION, args.host, args.port, ROOT))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
