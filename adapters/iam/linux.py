"""Linux IAM permutation: users, groups, privilege, sudoers.

Deliberately stdlib-only — pwd/grp and flat files, no `getent`, no `id`, no external binary
to trust. Anything this adapter reports is read straight out of the container's own
userland, which the image digest already covers.
"""

import glob
import os
import pwd
import grp

from adapters.base import Adapter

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
