"""GCP IAM permutation. Gated on the pinned gcloud bundle."""

import json

from adapters.base import Adapter
from bundles.verify import state as bundle_state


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
