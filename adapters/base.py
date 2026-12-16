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
