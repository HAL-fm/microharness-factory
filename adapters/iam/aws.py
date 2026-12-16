"""AWS IAM permutation. Gated on the pinned aws-cli bundle.

The mapping is written now so the procedure is stable; the capability stays dark until
bundles/manifest.json carries a sha256 for the exact aws binary we intend to run.
"""

import json

from adapters.base import Adapter
from bundles.verify import state as bundle_state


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
