AGENT = {'mode': 'procedure',
 'name': 'host-inventory',
 'policy': 'read_only',
 'requires': ['os-coreutils'],
 'wall_seconds': 60}

BUNDLES = {'bundles': {'aws-cli': {'enabled': False,
                         'license': 'Apache-2.0',
                         'path': 'aws',
                         'provenance': 'https://github.com/aws/aws-cli/releases',
                         'provided_by': 'download',
                         'reason': 'not pinned: fetch the release artifact, hash it, record '
                                   'sha256 + url, then enable',
                         'sha256': None},
             'cpython-standalone': {'enabled': True,
                                    'license': 'PSF-2.0',
                                    'path': 'python3',
                                    'provenance': 'https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18+20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz',
                                    'provided_by': 'build',
                                    'reason': 'our own interpreter: 3.13.18 clears the four '
                                              'fixable CPython CVEs the vendor base ships '
                                              "(3.13.15). Verified against GitHub's asset "
                                              'digest at build time; the image is the runtime '
                                              'record.',
                                    'sha256': 'ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7'},
             'gcloud-cli': {'enabled': False,
                            'license': 'Apache-2.0',
                            'path': 'gcloud',
                            'provenance': 'https://cloud.google.com/sdk/docs/downloads-versioned-archives',
                            'provided_by': 'download',
                            'reason': 'not pinned: fetch the versioned archive, hash it, '
                                      'record sha256 + url, then enable',
                            'sha256': None},
             'os-coreutils': {'enabled': True,
                              'image_digest': 'sha256:b2c67bd901aa18664b2a444cc4b7a7a4200e6bcbea6e2db540646ff47e808e9a',
                              'license': 'GPL-2.0-or-later',
                              'path': 'getent',
                              'provenance': 'ghcr.io/hal-fm/python-agent (Debian 12 userland)',
                              'provided_by': 'image',
                              'reason': 'coverage is the image digest; no per-binary pin is '
                                        'meaningful across distro userlands',
                              'sha256': None}},
 'note': 'Every external binary a capability may invoke. provided_by=image means integrity is '
         'covered by the attested image digest; anything else must carry a sha256 of the exact '
         'artifact and stay enabled.',
 'schema': 1}


# ---- procedure: procedures/host-inventory.sh ----
PROCEDURE = r'''
#!/bin/sh
# Deterministic host inventory: no model, no network, read-only.
# Every command is in the attested image userland; nothing here installs or mutates.
set -eu

say() { printf '\n== %s ==\n' "$1"; }

say identity
id
printf 'kernel: %s\n' "$(uname -sr)"
printf 'host:   %s\n' "$(uname -n)"

say os
if [ -r /etc/os-release ]; then
  grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release | sed 's/^/  /'
fi

say accounts_uid_ge_1000
awk -F: '$3 >= 1000 && $1 != "nobody" { printf "  %-16s uid=%-6s shell=%s\n", $1, $3, $7 }' /etc/passwd

say uid_zero
awk -F: '$3 == 0 { printf "  %s\n", $1 }' /etc/passwd

say privileged_groups
for g in root sudo wheel admin; do
  line=$(awk -F: -v g="$g" '$1 == g { print $1 "(" $3 "):" $4 }' /etc/group)
  [ -n "$line" ] && printf '  %s\n' "$line"
done

say sudoers
present=no
for f in /etc/sudoers /etc/sudoers.d/*; do
  if [ -f "$f" ]; then
    present=yes
    printf '  present: %s\n' "$f"
    if [ -r "$f" ]; then
      grep -vE '^[[:space:]]*(#|$)' "$f" 2>/dev/null | head -20 | sed 's/^/    /' || true
    else
      printf '    unreadable\n'
    fi
  fi
done
[ "$present" = no ] && printf '  no sudoers file: sudo is not configured on this host\n'

say disk
df -h / 2>/dev/null | sed 's/^/  /'

say memory
awk '/MemTotal|MemAvailable/ { printf "  %-14s %s kB\n", $1, $2 }' /proc/meminfo

say listening_sockets
if command -v ss >/dev/null 2>&1; then
  ss -ltn 2>/dev/null | sed 's/^/  /'
elif [ -r /proc/net/tcp ]; then
  printf '  ss not installed; /proc/net/tcp present (%s rows)\n' "$(wc -l < /proc/net/tcp)"
else
  printf '  no socket inventory available\n'
fi

say runtime
if command -v python3 >/dev/null 2>&1; then
  printf '  %s\n' "$(python3 -c 'import sys;print("python "+sys.version.split()[0])' 2>/dev/null || echo 'python3 present')"
else
  printf '  no python in this image\n'
fi
printf '  packages: %s\n' "$(dpkg -l 2>/dev/null | grep -c '^ii' || echo 'n/a')"

printf '\n== end ==\n'
'''


# ---- harness/protocol.py ----
"""The wire contract with the agent container.

`input` arrives as a list of messages, each message a list of MCP content blocks:

    [[{"type": "text", "text": "hello"}], ...]

The harness returns a list of items; one `assistant_text_content` is the reply.
"""


def normalize(items):
    """Flatten the container's input into canonical messages."""
    messages = []
    for message in items or []:
        blocks = message if isinstance(message, list) else [message]
        texts = []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text" and block.get("text"):
                texts.append(block["text"])
            elif kind == "resource" and isinstance(block.get("resource"), dict):
                texts.append(str(block["resource"].get("text") or ""))
            elif kind in ("image", "audio", "resource_link"):
                texts.append("[%s block omitted: this harness is text-only]" % kind)
        if texts:
            messages.append({"role": "user", "content": "\n".join(texts)})
    return messages


def latest_user_text(items):
    for message in reversed(normalize(items)):
        if message["content"].strip():
            return message["content"]
    return ""


def reply(text):
    return [{"type": "assistant_text_content", "text": text}]

# ---- harness/budget.py ----
"""Spend control. The budget is what a lease renews against."""

import time

DEFAULTS = {"steps": 8, "tool_calls": 12, "tokens": 20000, "wall_seconds": 150}


class Budget(object):
    def __init__(self, **limits):
        self.limits = dict(DEFAULTS, **{k: v for k, v in limits.items() if v})
        self.steps = 0
        self.tool_calls = 0
        self.tokens = 0
        self.started = time.time()
        self.exhausted = None

    def elapsed(self):
        return round(time.time() - self.started, 1)

    def _stop(self, reason):
        if not self.exhausted:
            self.exhausted = reason
        return False

    def take_step(self):
        if self.exhausted:
            return False
        if self.steps >= self.limits["steps"]:
            return self._stop("steps")
        if self.elapsed() >= self.limits["wall_seconds"]:
            return self._stop("wall_seconds")
        self.steps += 1
        return True

    def take_tool_call(self):
        if self.exhausted:
            return False
        if self.tool_calls >= self.limits["tool_calls"]:
            return self._stop("tool_calls")
        self.tool_calls += 1
        return True

    def add_tokens(self, count):
        self.tokens += max(0, int(count or 0))
        if self.tokens >= self.limits["tokens"]:
            return self._stop("tokens")
        return True

    def usage(self):
        return {"steps": self.steps, "tool_calls": self.tool_calls, "tokens": self.tokens,
                "elapsed_s": self.elapsed(), "budget": dict(self.limits),
                "exhausted": self.exhausted}

# ---- harness/decode.py ----
"""Reading what a small model actually wrote, and cutting what it repeats.

A 1.7B-class model asked for tool arguments rarely returns JSON. It returns a fenced block, a
trailing comma, single quotes, Python's ``True``, or the object wrapped in a sentence. The wire
parser used to answer ``{"_raw": …}`` to all of it, so a decode that was one character away from
working became a tool call that failed for a reason the model could not see and could not fix.

This module is the ladder between the two, and it is deliberately narrow: every rung is safe to
apply to a *tool-argument object* and unsafe to apply to arbitrary text, so nothing here parses
anything else. Each rung is reported, so a caller can tell "it parsed" from "it parsed after three
guesses" — the difference between a model that is working and one that is being carried.

``cut_repetition`` is the other half. When a model loses its thread it repeats a sentence or a
paragraph until the token budget ends, and the repetition carries no information. Cutting it at
the first repeat keeps the answer and drops the runaway.
"""

import json
import re

_FENCE = re.compile(r"```[a-zA-Z]*\s*\n?(.*?)```", re.S)
_ENVELOPE = re.compile(r"(\{.*\}|\[.*\])", re.S)
_TRAILING = re.compile(r",(\s*[}\]])")
_LITERALS = (("True", "true"), ("False", "false"), ("None", "null"))


def _unfenced(text):
    found = _FENCE.search(text)
    return found.group(1).strip() if found else text


def _enveloped(text):
    found = _ENVELOPE.search(text)
    return found.group(1).strip() if found else text


def _no_trailing_commas(text):
    return _TRAILING.sub(r"\1", text)


def _double_quoted(text):
    """Only when the text holds no double quote at all: then every quote is a delimiter."""
    if "'" in text and '"' not in text:
        return text.replace("'", '"')
    return text


def _python_literals(text):
    for written, js in _LITERALS:
        text = re.sub(r"\b%s\b" % written, js, text)
    return text


_LADDER = (
    ("as written", lambda text: text),
    ("unfenced", _unfenced),
    ("envelope cut", _enveloped),
    ("trailing commas", _no_trailing_commas),
    ("single quotes", _double_quoted),
    ("python literals", _python_literals),
)


def repair_arguments(text):
    """Return ``(arguments, repair)`` for one tool call's raw arguments.

    ``repair`` is ``""`` when the text parsed as it arrived, the rung's name when one was needed,
    and ``"unreadable"`` when nothing worked — in which case the arguments stay ``{"_raw": text}``,
    the shape callers already handle, so a failed decode is still a failed tool call and never a
    silent empty one.
    """
    if isinstance(text, dict):
        return text, ""
    if text is None or (isinstance(text, str) and not text.strip()):
        return {}, ""
    if not isinstance(text, str):
        return {"_raw": text}, "unreadable"
    working = text
    for name, rung in _LADDER:
        working = rung(working)
        try:
            value = json.loads(working)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value, ("" if name == "as written" else name)
    return {"_raw": text}, "unreadable"


_PROSE = re.compile(r"[A-Za-z]")


def _looks_like_prose(piece):
    """A period worth cutting is a sentence, not a glyph run or a data row.

    This is what keeps the cut from corrupting output: a dashed rule, a line of underscores, a hex
    blob and a repeated CSV row all repeat perfectly, and none of them is a model losing its
    thread. Prose has letters and spaces; those have one or neither.
    """
    return bool(_PROSE.search(piece)) and " " in piece


def cut_repetition(text, repeats=3, least=200, least_period=16):
    """Cut a runaway tail at its first copy.

    Finds the smallest repeating suffix that occurs at least ``repeats`` times back to back and
    returns the text up to and including the first of that run. Anything shorter than ``least``
    characters is returned untouched: a three-word answer legitimately repeats a word, and this is
    for a model that lost the thread, not for ordinary prose.

    Only a period that ``_looks_like_prose`` is cut, so tool output that happens to repeat — a
    table rule, a base64 run, a fixture with identical rows — survives intact.
    """
    if not isinstance(text, str) or len(text) < least:
        return text
    end = len(text)
    for size in range(least_period, end // repeats + 1):
        piece = text[end - size:]
        if not _looks_like_prose(piece):
            continue
        run = 0
        start = end - size
        while start >= 0 and text[start:start + size] == piece:
            run += 1
            start -= size
        if run >= repeats:
            return text[:end - size * (run - 1)].rstrip()
    return text

# ---- harness/llm.py ----
"""Model clients. Two wire styles, one canonical message shape, no SDKs.

Canonical messages are OpenAI-shaped dicts:
    {"role": "system"|"user"|"assistant"|"tool", "content": str,
     "tool_calls": [{"id","name","arguments"}], "tool_call_id": str}
"""

import json
import os
import time
import urllib.error
import urllib.request


DEFAULT_BASE = os.environ.get("HARNESS_LLM_URL", "http://192.168.1.80:11434")
DEFAULT_MODEL = os.environ.get("HARNESS_MODEL", "gpt-oss:20b")
DEFAULT_STYLE = os.environ.get("HARNESS_LLM_STYLE", "openai")  # openai | anthropic


class Model(object):
    def __init__(self, base=None, model=None, style=None, timeout=90, api_key=None):
        self.base = (base or DEFAULT_BASE).rstrip("/")
        self.model = model or DEFAULT_MODEL
        self.style = style or DEFAULT_STYLE
        self.timeout = timeout
        self.retries = max(1, int(os.environ.get("HARNESS_LLM_RETRIES", "3") or 3))
        self.api_key = api_key or os.environ.get("HARNESS_LLM_KEY", "")

    # -- transport ---------------------------------------------------------
    def _post(self, path, body, headers):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode(),
            headers=dict({"Content-Type": "application/json"}, **headers),
        )
        last = None
        for attempt in range(self.retries):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                detail = error.read()[:400].decode("utf-8", "replace")
                last = "HTTP %s from %s: %s" % (error.code, path, detail)
                if error.code < 500 and error.code != 429:
                    break
            except Exception as error:  # connection reset, timeout
                last = "%s: %s" % (type(error).__name__, error)
            time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(last or "model call failed")

    # -- canonical -> wire -------------------------------------------------
    def _openai_body(self, messages, tools):
        wire = []
        for message in messages:
            if message["role"] == "tool":
                wire.append({"role": "tool", "tool_call_id": message["tool_call_id"],
                             "content": message["content"]})
            elif message.get("tool_calls"):
                wire.append({"role": "assistant", "content": message["content"] or "",
                             "tool_calls": [
                                 {"id": call["id"], "type": "function",
                                  "function": {"name": call["name"],
                                               "arguments": json.dumps(call["arguments"])}}
                                 for call in message["tool_calls"]]})
            else:
                wire.append({"role": message["role"], "content": message["content"]})
        body = {"model": self.model, "messages": wire, "temperature": 0, "max_tokens": 900}
        if tools:
            body["tools"] = [{"type": "function", "function": tool} for tool in tools]
        return body

    def _anthropic_body(self, messages, tools):
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        wire = []
        for message in messages:
            if message["role"] == "system":
                continue
            if message["role"] == "tool":
                wire.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": message["tool_call_id"],
                     "content": message["content"]}]})
            elif message.get("tool_calls"):
                content = []
                if message["content"]:
                    content.append({"type": "text", "text": message["content"]})
                content.extend({"type": "tool_use", "id": call["id"], "name": call["name"],
                                "input": call["arguments"]} for call in message["tool_calls"])
                wire.append({"role": "assistant", "content": content})
            else:
                wire.append({"role": message["role"],
                             "content": [{"type": "text", "text": message["content"]}]})
        body = {"model": self.model, "max_tokens": 900, "temperature": 0, "messages": wire}
        if system:
            body["system"] = system
        if tools:
            body["tools"] = [{"name": t["name"], "description": t.get("description", ""),
                              "input_schema": t.get("parameters", {})} for t in tools]
        return body

    # -- wire -> canonical -------------------------------------------------
    def chat(self, messages, tools):
        """Return (assistant_message, usage_dict)."""
        if self.style == "anthropic":
            payload = self._post("/v1/messages", self._anthropic_body(messages, tools),
                                 {"anthropic-version": "2023-06-01",
                                  "x-api-key": self.api_key or "local"})
            text, calls = "", []
            for block in payload.get("content", []):
                if block.get("type") == "text":
                    text += block.get("text", "")
                elif block.get("type") == "tool_use":
                    calls.append({"id": block.get("id"), "name": block.get("name"),
                                  "arguments": block.get("input") or {}})
            usage = payload.get("usage") or {}
            return ({"role": "assistant", "content": text, "tool_calls": calls},
                    {"tokens": int(usage.get("input_tokens", 0)) +
                               int(usage.get("output_tokens", 0))})

        payload = self._post("/v1/chat/completions", self._openai_body(messages, tools),
                             {"Authorization": "Bearer " + (self.api_key or "local")})
        choice = (payload.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        calls = []
        for raw in message.get("tool_calls") or []:
            function = raw.get("function") or {}
            arguments, _repair = repair_arguments(function.get("arguments"))
            calls.append({"id": raw.get("id") or "call_0", "name": function.get("name"),
                          "arguments": arguments})
        usage = payload.get("usage") or {}
        return ({"role": "assistant", "content": message.get("content") or "",
                 "tool_calls": calls},
                {"tokens": int(usage.get("total_tokens", 0) or 0)})

# ---- bundles/verify.py ----
"""The bundle gate.

A capability that needs an external binary may only run when that binary is either part of
the attested image (integrity covered by the image digest) or pinned by sha256 here. There
is no third state: an unpinned tool is a capability that does not exist.

In a packed bundle the manifest arrives as BUNDLES, injected by the packager; when run from
the repo it is read from bundles/manifest.json. Nothing here touches __file__ at import time,
because the container evaluates the bundle from a string.
"""

import hashlib
import json
import os
import shutil


def _shipped():
    try:
        return BUNDLES  # injected by the packager
    except NameError:
        return None


def manifest(path=None):
    if path is None:
        shipped = _shipped()
        if shipped is not None:
            return shipped
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "manifest.json")
    with open(path) as handle:
        return json.load(handle)


def digest_of(binary_path):
    hasher = hashlib.sha256()
    with open(binary_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def bundle_state(bundle_id, data=None):
    """Return {"ok": bool, "reason": str, "path": str|None} for one bundle."""
    entry = ((data or manifest()).get("bundles") or {}).get(bundle_id)
    if not entry:
        return {"ok": False, "reason": "bundle %r is not declared in the manifest" % bundle_id,
                "path": None}

    if entry.get("provided_by") == "image":
        return {"ok": True, "reason": "provided by the attested image %s" %
                                      str(entry.get("image_digest", "?"))[:19], "path": None}
    if entry.get("provided_by") == "build":
        # A build input, not a runtime binary: the tarball's sha256 is verified while the image
        # is built, and the image digest is what records the result. Verifying it again inside
        # the container would compare against an extracted tree, which is a different artifact.
        return {"ok": True, "reason": "verified at build time (sha256 %s…)" %
                                      str(entry.get("sha256", "?"))[:12], "path": None}

    binary = shutil.which(entry.get("path") or bundle_id)
    if not binary:
        return {"ok": False, "reason": "%s is not installed in this container" % entry.get("path"),
                "path": None}
    if not entry.get("sha256"):
        return {"ok": False, "reason": "binary %s is present but not pinned; refusing to use it"
                                       % binary, "path": binary}
    if not entry.get("enabled"):
        return {"ok": False, "reason": "%s is pinned but disabled in the manifest" % bundle_id,
                "path": binary}
    actual = digest_of(binary)
    if actual != entry["sha256"]:
        return {"ok": False, "reason": "sha256 mismatch for %s: manifest %s, found %s" %
                                       (binary, str(entry["sha256"])[:12], actual[:12]),
                "path": binary}
    return {"ok": True, "reason": "pinned and verified", "path": binary}


def report(path=None):
    data = manifest(path)
    return {bundle_id: bundle_state(bundle_id, data) for bundle_id in (data.get("bundles") or {})}

# ---- adapters/base.py ----
"""The adapter interface. One intent, many providers."""

import json
import subprocess


class Adapter(object):
    """A provider permutation of a set of IAM capabilities.

    Subclasses set `name` and `requires` (bundle ids), return capability definitions from
    `capabilities()`, and implement `call(capability, args)`.
    """

    name = "base"
    requires = ()

    def capabilities(self):
        return []

    def probe(self):
        """Return (usable, reason) for this permutation in this container."""
        return True, "no external requirement"

    def call(self, capability, args):
        raise NotImplementedError(capability)

    # -- helpers shared by permutations ------------------------------------
    @staticmethod
    def tool(name, description, properties=None, required=None):
        return {"name": name, "description": description,
                "parameters": {"type": "object", "properties": properties or {},
                               "required": required or []}}

    @staticmethod
    def run(argv, timeout=20, stdin=None):
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                                  input=stdin)
        except FileNotFoundError:
            return 127, "", "%s is not installed in this container" % argv[0]
        except subprocess.TimeoutExpired:
            return 124, "", "%s timed out after %ss" % (argv[0], timeout)
        return done.returncode, done.stdout, done.stderr

    @staticmethod
    def as_json(value, limit=6000):
        """Serialise for the model without ever emitting invalid JSON.

        Truncation happens on the data (long lists, then deep values), never mid-string,
        so a consumer can always parse the result.
        """
        def dump(item):
            return json.dumps(item, indent=2, sort_keys=True, default=str)

        text = dump(value)
        if len(text) <= limit:
            return text
        if isinstance(value, dict):
            slim = {key: (item[:20] if isinstance(item, list) and len(item) > 20 else item)
                    for key, item in value.items()}
            slim["_truncated"] = "lists capped at 20 entries; result was %d bytes" % len(text)
            text = dump(slim)
            if len(text) <= limit:
                return text
            flat = {key: item for key, item in slim.items()
                    if not isinstance(item, (list, dict))}
            flat["_truncated"] = "values elided; result was %d bytes" % len(text)
            text = dump(flat)
            if len(text) <= limit:
                return text
        return dump({"truncated": True, "reason": "result exceeded %d bytes" % limit})

# ---- adapters/iam/linux.py ----
"""Linux IAM permutation: users, groups, privilege, sudoers.

Deliberately stdlib-only — pwd/grp and flat files, no `getent`, no `id`, no external binary
to trust. Anything this adapter reports is read straight out of the container's own
userland, which the image digest already covers.
"""

import glob
import os
import pwd
import grp


PRIVILEGED_GROUPS = ("sudo", "wheel", "admin", "root")


class LinuxIam(Adapter):
    name = "linux"
    requires = ()

    def capabilities(self):
        return [
            self.tool("iam.whoami", "Identity of the account this agent runs as."),
            self.tool("iam.list_principals",
                      "Local accounts. uid>=min_uid filters service accounts out.",
                      {"min_uid": {"type": "integer", "description": "default 1000"}}),
            self.tool("iam.list_groups", "Local groups and their members."),
            self.tool("iam.list_privileged",
                      "Accounts that hold privilege here, and the sudoers rules granting it."),
            self.tool("iam.describe_access", "What one account can do on this host.",
                      {"user": {"type": "string"}}, ["user"]),
        ]

    # -- helpers -----------------------------------------------------------
    def _accounts(self, min_uid=0):
        return [{"user": entry.pw_name, "uid": entry.pw_uid, "gid": entry.pw_gid,
                 "home": entry.pw_dir, "shell": entry.pw_shell}
                for entry in pwd.getpwall() if entry.pw_uid >= min_uid]

    def _user_groups(self, user):
        names = []
        for entry in grp.getgrall():
            if user in entry.gr_mem and entry.gr_name not in names:
                names.append(entry.gr_name)
        try:
            primary = grp.getgrgid(pwd.getpwnam(user).pw_gid).gr_name
            if primary not in names:
                names.append(primary)
        except KeyError:
            pass
        return names

    def _sudoers(self):
        """Rules mentioning an account or %group.

        Absent and unreadable are different findings: "sudo is not installed here" is a
        fact, "I could not read the policy" is an unknown, and an audit must not confuse them.
        """
        paths = ["/etc/sudoers"] + sorted(glob.glob("/etc/sudoers.d/*"))
        rules, missing, unreadable = [], [], []
        for path in paths:
            try:
                with open(path) as handle:
                    for line in handle:
                        clean = line.strip()
                        if clean and not clean.startswith("#"):
                            rules.append("%s: %s" % (os.path.basename(path), clean))
            except FileNotFoundError:
                missing.append(path)
            except OSError:
                unreadable.append(path)
        return rules, missing, unreadable

    # -- capabilities ------------------------------------------------------
    def call(self, capability, args):
        if capability == "iam.whoami":
            groups = self._user_groups(pwd.getpwuid(os.getuid()).pw_name)
            return self.as_json({"user": pwd.getpwuid(os.getuid()).pw_name,
                                 "uid": os.getuid(), "gid": os.getgid(), "groups": groups,
                                 "host": os.uname().nodename,
                                 "python": "%d.%d.%d" % tuple(__import__("sys").version_info[:3])})

        if capability == "iam.list_principals":
            min_uid = int((args or {}).get("min_uid") or 1000)
            return self.as_json({"min_uid": min_uid, "count": len(self._accounts(min_uid)),
                                 "accounts": self._accounts(min_uid)})

        if capability == "iam.list_groups":
            return self.as_json({"count": len(grp.getgrall()),
                                 "groups": [{"group": g.gr_name, "gid": g.gr_gid,
                                             "members": g.gr_mem} for g in grp.getgrall()]})

        if capability == "iam.list_privileged":
            privileged = {}
            for name in PRIVILEGED_GROUPS:
                try:
                    members = list(grp.getgrnam(name).gr_mem)
                    privileged[name] = members
                except KeyError:
                    continue
            rules, missing, unreadable = self._sudoers()
            # uid 0 is privileged regardless of group membership or account name.
            uid_zero = [entry["user"] for entry in self._accounts(0) if entry["uid"] == 0]
            return self.as_json({"privileged_groups": privileged,
                                 "uid_zero_accounts": uid_zero,
                                 "sudoers_rules": rules,
                                 "sudoers_files_missing": missing, "unreadable": unreadable,
                                 "note": "group member lists omit implicit membership; uid 0 "
                                         "accounts are privileged by identity. A missing sudoers "
                                         "file means sudo is not configured here; unreadable "
                                         "means unknown, not none."})

        if capability == "iam.describe_access":
            user = (args or {}).get("user")
            if not user:
                return self.as_json({"error": "user is required"})
            try:
                entry = pwd.getpwnam(user)
            except KeyError:
                return self.as_json({"error": "no such local account: %s" % user})
            groups = self._user_groups(user)
            rules, missing, unreadable = self._sudoers()
            mine = [rule for rule in rules
                    if (" %s " % user) in (" " + rule + " ") or
                       any((" %%" + group) in rule for group in groups)]
            return self.as_json({"user": user, "groups": groups, "shell": entry.pw_shell,
                                 "home": entry.pw_dir,
                                 "home_exists": os.path.isdir(entry.pw_dir),
                                 "sudoers_rules_matching": mine,
                                 "sudoers_files_missing": missing,
                                 "unreadable": unreadable})

        return self.as_json({"error": "unknown capability: %s" % capability})

# ---- adapters/iam/aws.py ----
"""AWS IAM permutation. Gated on the pinned aws-cli bundle.

The mapping is written now so the procedure is stable; the capability stays dark until
bundles/manifest.json carries a sha256 for the exact aws binary we intend to run.
"""

import json



class AwsIam(Adapter):
    name = "aws"
    requires = ("aws-cli",)

    def probe(self):
        state = bundle_state("aws-cli")
        return bool(state["ok"]), state["reason"]

    def capabilities(self):
        return [
            self.tool("iam.whoami", "AWS identity behind this agent (sts get-caller-identity)."),
            self.tool("iam.list_principals", "IAM users in the account.",
                      {"limit": {"type": "integer", "description": "default 100"}}),
            self.tool("iam.list_groups", "IAM groups and their members."),
            self.tool("iam.list_privileged",
                      "Roles with administrator-equivalent managed policies attached."),
            self.tool("iam.describe_access", "Policies and groups attached to one IAM user.",
                      {"user": {"type": "string"}}, ["user"]),
        ]

    def call(self, capability, args):
        state = bundle_state("aws-cli")
        if not state["ok"]:
            return self.as_json({"error": "aws adapter is disabled: %s" % state["reason"]})
        binary = state["path"]

        if capability == "iam.whoami":
            argv = [binary, "sts", "get-caller-identity", "--output", "json"]
        elif capability == "iam.list_principals":
            argv = [binary, "iam", "list-users", "--max-items",
                    str(int((args or {}).get("limit") or 100)), "--output", "json"]
        elif capability == "iam.list_groups":
            argv = [binary, "iam", "list-groups", "--output", "json"]
        elif capability == "iam.list_privileged":
            argv = [binary, "iam", "list-roles", "--output", "json"]
        elif capability == "iam.describe_access":
            user = (args or {}).get("user")
            if not user:
                return self.as_json({"error": "user is required"})
            code, out, err = self.run([binary, "iam", "list-attached-user-policies",
                                       "--user-name", user, "--output", "json"])
            code2, out2, _ = self.run([binary, "iam", "list-groups-for-user",
                                       "--user-name", user, "--output", "json"])
            return self.as_json({"user": user, "attached_policies": _load(out),
                                 "groups": _load(out2), "stderr": err.strip()[:400]})
        else:
            return self.as_json({"error": "unknown capability: %s" % capability})

        code, out, err = self.run(argv)
        if code != 0:
            return self.as_json({"error": "aws exited %s" % code, "stderr": err.strip()[:600]})
        payload = _load(out)
        if capability == "iam.list_privileged":
            roles = [role for role in (payload.get("Roles") or [])
                     if any("AdministratorAccess" in str(a) for a in role.get("RolePolicyList", []))]
            return self.as_json({"role_count": len(payload.get("Roles") or []),
                                 "wide_roles": [role.get("RoleName") for role in roles],
                                 "note": "role list only; inline policy expansion is v0.1"})
        return self.as_json(payload)


def _load(text):
    try:
        return json.loads(text)
    except ValueError:
        return {"raw": (text or "").strip()[:800]}

# ---- adapters/iam/gcp.py ----
"""GCP IAM permutation. Gated on the pinned gcloud bundle."""

import json



class GcpIam(Adapter):
    name = "gcp"
    requires = ("gcloud-cli",)

    def probe(self):
        state = bundle_state("gcloud-cli")
        return bool(state["ok"]), state["reason"]

    def capabilities(self):
        return [
            self.tool("iam.whoami", "Active gcloud account and project."),
            self.tool("iam.list_principals", "Service accounts and IAM members in the project.",
                      {"limit": {"type": "integer", "description": "default 100"}}),
            self.tool("iam.list_groups", "Groups visible to this credential."),
            self.tool("iam.list_privileged", "Members holding roles/owner or roles/editor."),
            self.tool("iam.describe_access", "IAM policy bindings for one principal.",
                      {"user": {"type": "string"}}, ["user"]),
        ]

    def call(self, capability, args):
        state = bundle_state("gcloud-cli")
        if not state["ok"]:
            return self.as_json({"error": "gcp adapter is disabled: %s" % state["reason"]})
        binary = state["path"]

        if capability == "iam.whoami":
            argv = [binary, "auth", "list", "--format", "json"]
        elif capability == "iam.list_principals":
            argv = [binary, "iam", "service-accounts", "list",
                    "--limit", str(int((args or {}).get("limit") or 100)), "--format", "json"]
        elif capability == "iam.list_privileged":
            argv = [binary, "projects", "get-iam-policy",
                    os.environ.get("GOOGLE_CLOUD_PROJECT", ""), "--format", "json"]
        elif capability == "iam.list_groups":
            return self.as_json({"error": "gcloud has no group listing without Cloud Identity "
                                          "admin credentials; declared, not implemented"})
        elif capability == "iam.describe_access":
            user = (args or {}).get("user")
            if not user:
                return self.as_json({"error": "user is required"})
            argv = [binary, "projects", "get-iam-policy",
                    os.environ.get("GOOGLE_CLOUD_PROJECT", ""), "--flatten", "bindings",
                    "--filter", "bindings.members:%s" % user, "--format", "json"]
        else:
            return self.as_json({"error": "unknown capability: %s" % capability})

        code, out, err = self.run(argv)
        if code != 0:
            return self.as_json({"error": "gcloud exited %s" % code, "stderr": err.strip()[:600]})
        try:
            return self.as_json(json.loads(out))
        except ValueError:
            return self.as_json({"raw": out.strip()[:1200]})

# ---- adapters/iam/keycloak.py ----
"""Keycloak permutation: pure HTTP, no binary and no SDK.

Requires KC_URL, KC_REALM and a bearer KC_TOKEN in the container environment. Read-only:
the adapter never issues a write call, so a leaked token cannot be used by the model to
change the realm.
"""

import json
import os
import urllib.error
import urllib.request



class KeycloakIam(Adapter):
    name = "keycloak"
    requires = ()

    def probe(self):
        missing = [name for name in ("KC_URL", "KC_REALM", "KC_TOKEN") if not os.environ.get(name)]
        if missing:
            return False, "missing environment: %s" % ", ".join(missing)
        return True, "reachable config present"

    def _get(self, path):
        base = os.environ["KC_URL"].rstrip("/")
        url = "%s/admin/realms/%s/%s" % (base, os.environ["KC_REALM"], path)
        request = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + os.environ["KC_TOKEN"],
            "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return {"ok": True, "data": json.load(response)}
        except urllib.error.HTTPError as error:
            return {"ok": False, "status": error.code,
                    "detail": error.read()[:300].decode("utf-8", "replace")}
        except Exception as error:
            return {"ok": False, "status": None, "detail": "%s: %s" % (type(error).__name__, error)}

    def capabilities(self):
        return [
            self.tool("iam.whoami", "Realm being administered and token subject."),
            self.tool("iam.list_principals", "Realm users.",
                      {"limit": {"type": "integer", "description": "default 50"}}),
            self.tool("iam.list_groups", "Realm groups."),
            self.tool("iam.list_privileged", "Users holding realm-management roles."),
            self.tool("iam.describe_access", "Realm roles and groups for one user.",
                      {"user": {"type": "string"}}, ["user"]),
        ]

    def call(self, capability, args):
        usable, reason = self.probe()
        if not usable:
            return self.as_json({"error": "keycloak adapter is disabled: %s" % reason})

        if capability == "iam.whoami":
            result = self._get("")
            return self.as_json({"realm": os.environ.get("KC_REALM"),
                                 "url": os.environ.get("KC_URL"),
                                 "probe": result.get("ok")})

        if capability == "iam.list_principals":
            limit = int((args or {}).get("limit") or 50)
            result = self._get("users?max=%d" % limit)
            if not result["ok"]:
                return self.as_json(result)
            users = [{"id": u.get("id"), "username": u.get("username"),
                      "email": u.get("email"), "enabled": u.get("enabled")}
                     for u in result["data"]]
            return self.as_json({"count": len(users), "users": users})

        if capability == "iam.list_groups":
            result = self._get("groups")
            if not result["ok"]:
                return self.as_json(result)
            return self.as_json({"count": len(result["data"]),
                                 "groups": [{"name": g.get("name"), "path": g.get("path"),
                                             "id": g.get("id")} for g in result["data"]]})

        if capability == "iam.list_privileged":
            roles = self._get("roles")
            if not roles["ok"]:
                return self.as_json(roles)
            admin = [r for r in roles["data"]
                     if "realm-management" in (r.get("containerId") or "")
                     or r.get("name") in ("admin", "realm-admin", "manage-realm")]
            return self.as_json({"admin_roles": [r.get("name") for r in admin],
                                 "note": "role aggregates are not expanded in v0"})

        if capability == "iam.describe_access":
            user = (args or {}).get("user")
            if not user:
                return self.as_json({"error": "user is required"})
            lookup = self._get("users?username=%s&exact=true" % user)
            if not lookup["ok"] or not lookup["data"]:
                return self.as_json({"error": "no such realm user: %s" % user})
            user_id = lookup["data"][0].get("id")
            roles = self._get("users/%s/role-mappings/realm" % user_id)
            groups = self._get("users/%s/groups" % user_id)
            return self.as_json({
                "user": user, "id": user_id,
                "realm_roles": [r.get("name") for r in (roles.get("data") or [])]
                if roles.get("ok") else roles,
                "groups": [g.get("path") for g in (groups.get("data") or [])]
                if groups.get("ok") else groups,
            })

        return self.as_json({"error": "unknown capability: %s" % capability})

# ---- adapters/registry.py ----
"""Permutation registry: pick an adapter, prove it is usable, or say why not."""

import os


PERMUTATIONS = {"linux": LinuxIam, "aws": AwsIam, "gcp": GcpIam, "keycloak": KeycloakIam}
DEFAULT = "linux"


def names():
    return sorted(PERMUTATIONS)


def select(name=None):
    """Return (adapter, reason). Falls back to the default permutation loudly."""
    wanted = (name or os.environ.get("HARNESS_IAM") or DEFAULT).strip()
    factory = PERMUTATIONS.get(wanted)
    if not factory:
        return (PERMUTATIONS[DEFAULT](),
                "unknown permutation %r; known: %s — using %r" %
                (wanted, ", ".join(names()), DEFAULT))
    adapter = factory()
    usable, reason = adapter.probe()
    if not usable:
        fallback = PERMUTATIONS[DEFAULT]()
        return (fallback, "permutation %r is not usable (%s); using %r" % (wanted, reason, DEFAULT))
    return (adapter, "using %r: %s" % (wanted, reason))


def inventory():
    rows = []
    for name in names():
        adapter = PERMUTATIONS[name]()
        usable, reason = adapter.probe()
        rows.append({"permutation": name, "usable": usable, "reason": reason,
                     "capabilities": [c["name"] for c in adapter.capabilities()],
                     "requires": list(adapter.requires)})
    return rows

# ---- harness/tools.py ----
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

# ---- harness/core.py ----
"""The procedure: normalise the request, run the loop inside the budget, report the spend."""

import json
import os


DEFAULT_SYSTEM = (
    "You are a read-only IAM analyst running inside a container. Use the adapter capabilities "
    "first; use the shell only for what no capability covers. Never claim a fact you did not "
    "observe: every statement must come from a tool result in this conversation. If a capability "
    "is unavailable, say so plainly and name what would be needed. Finish with a short answer, "
    "no preamble."
)


def _agent():
    try:
        return AGENT  # injected by the packager
    except NameError:
        return {}


def _limits(agent):
    limits = dict(agent.get("budget") or {})
    for key in ("steps", "tool_calls", "tokens", "wall_seconds"):
        override = os.environ.get("HARNESS_" + key.upper())
        if override:
            limits[key] = int(override)
    return limits


def _surface(agent):
    """Non-capability tools this agent was built with -- denied unless the build opted in.

    Deny is the default because the alternative, a permissive default, means an agent nobody
    reviewed gets a shell on a live homeserver. `capabilities_only` stays as the explicit way to
    say "nothing but intents", and the environment may only ever *tighten* this: a boundary an
    environment variable can widen is not a boundary.
    """
    if os.environ.get("HARNESS_CAPABILITIES_ONLY") or agent.get("capabilities_only"):
        return {"shell": False, "read_file": False, "write_file": False}
    return agent.get("tools") or {}


def _policy(agent):
    """Mutate is a build-time decision, never a runtime one.

    The environment may tighten to read_only (an operator wants a dry run) but never widen to
    mutate: whoever needs writes changes the agent definition, which leaves a diff to review.
    """
    policy = agent.get("policy") or "read_only"
    if os.environ.get("HARNESS_POLICY") == "read_only":
        return "read_only"
    return policy


def _hand_off(record):
    """A failed run is never dropped: if a queue path is configured, the record is appended to it.

    The harness does not retry, renew or reschedule -- that decision belongs to the process that
    invoked it. This is only the durable note that says "come back to me".
    """
    path = os.environ.get("HARNESS_HANDOFF")
    if not path or record["status"] == "answered":
        return
    try:
        with open(path, "a") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        pass


def main(items):
    agent = _agent()
    budget = Budget(**_limits(agent))
    # The environment wins over the baked definition: an operator must be able to point an
    # already-packed agent at a different endpoint without repacking it, and a test must be
    # able to make it unreachable without editing the agent. Getting this backwards made a
    # hermetic test quietly reach the real model — it passed locally and timed out in CI.
    model = Model(base=os.environ.get("HARNESS_LLM_URL") or agent.get("llm_url") or None,
                  model=os.environ.get("HARNESS_MODEL") or agent.get("model") or None,
                  style=os.environ.get("HARNESS_LLM_STYLE") or agent.get("llm_style") or None)
    adapter, note = select(agent.get("permutation"))
    policy = _policy(agent)
    allow = _surface(agent)

    usable, reason = adapter.probe()
    banner = "[%s | permutation=%s (%s) | policy=%s | %s]" % (
        agent.get("name", "microharness"), adapter.name, "usable" if usable else reason,
        policy, note)

    messages = [{"role": "system", "content": (agent.get("system") or DEFAULT_SYSTEM) +
                                             "\n\n" + banner}]
    messages.extend(normalize(items))

    answer = ""
    error = ""
    seen = {}
    while budget.take_step():
        try:
            message, usage = model.chat(messages, build(adapter, policy, allow))
        except Exception as failure:
            error = "%s" % failure
            break
        budget.add_tokens(usage.get("tokens"))
        messages.append(message)
        calls = message.get("tool_calls") or []
        if not calls:
            answer = cut_repetition((message.get("content") or "").strip())
            break
        if budget.exhausted:
            answer = ""
            break
        for call in calls:
            if not budget.take_tool_call():
                break
            # A small model that repeats a call it has already made is not gathering information;
            # it has lost the thread. Re-running the same call spends the budget to learn what the
            # conversation already says, so the second one is answered with a steering message and
            # the third ends the run with a reason instead of a timeout.
            signature = json.dumps([call.get("name"), call.get("arguments")],
                                   sort_keys=True, default=str)
            seen[signature] = seen.get(signature, 0) + 1
            if seen[signature] >= 3:
                error = ("the same tool call was repeated %d times without new information: %s"
                         % (seen[signature], call.get("name")))
                break
            if seen[signature] == 2:
                messages.append({"role": "user", "content": (
                    "You already called %s with exactly these arguments, and the result is above. "
                    "Do not call it again: use what it returned, call something different, or "
                    "answer the question." % call.get("name"))})
                continue
            result = execute(call["name"], call["arguments"], adapter, policy, allow)
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": cut_repetition(result)[:6000]})
        if error or budget.exhausted:
            break

    if error:
        status, reason = "failed", error
        body = "the harness could not complete this task: %s" % error
    elif answer:
        status, reason = "answered", ""
        body = answer
    elif budget.exhausted:
        status, reason = "stopped", budget.exhausted
        limit = budget.exhausted
        used = {"steps": budget.steps, "tool_calls": budget.tool_calls,
                "tokens": budget.tokens, "wall_seconds": budget.elapsed()}.get(limit)
        body = ("I stopped at the %s limit (%s of %s) before finishing: %d steps, %d tool calls."
                % (limit, used, budget.limits.get(limit), budget.steps, budget.tool_calls))
    else:
        status, reason = "empty", "the loop ended without an answer"
        body = "the loop ended without an answer"

    # The caller is a process with no inference in it, and it decides what happens next: renew
    # the lease, enqueue for another run, or escalate to a human. It needs a verdict in a fixed
    # shape rather than prose to parse, so the outcome is a machine-readable line of its own.
    record = {"status": status, "reason": reason, "agent": agent.get("name", "microharness"),
              "steps": budget.steps, "tool_calls": budget.tool_calls}
    _hand_off(record)
    return reply(body + "\n\n--- usage: " + json.dumps(budget.usage())
                 + " ---\n--- outcome: " + json.dumps(record) + " ---")

# ---- harness/procedure.py ----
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

run_procedure(input)
