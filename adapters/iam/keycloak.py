"""Keycloak permutation: pure HTTP, no binary and no SDK.

Requires KC_URL, KC_REALM and a bearer KC_TOKEN in the container environment. Read-only:
the adapter never issues a write call, so a leaked token cannot be used by the model to
change the realm.
"""

import json
import os
import urllib.error
import urllib.request

from adapters.base import Adapter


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
