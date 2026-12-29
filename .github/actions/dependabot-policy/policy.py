"""Read-only Dependabot classification. Never check out or execute PR content."""
import json
import os
import re
import subprocess
from collections import Counter
from urllib.parse import quote

BOT = "dependabot[bot]"
PATCH = "version-update:semver-patch"
MINOR = "version-update:semver-minor"
LOCKFILES = {"npm_and_yarn": "package-lock.json", "bun": "bun.lock"}
FIELDS = {"dependency-version", "dependency-type", "dependency-group", "update-type"}


def dependencies(message):
    """Parse only the single machine-readable block in the signed commit."""
    blocks = re.findall(r"^---\nupdated-dependencies:\n(.+?)^\.\.\.$", message, re.M | re.S)
    if len(blocks) != 1:
        raise ValueError("Missing or repeated dependency metadata")
    result = []
    for line in blocks[0].splitlines():
        if line.startswith("- dependency-name: "):
            name = line.removeprefix("- dependency-name: ").strip("'\"")
            if not name:
                raise ValueError("Empty name")
            result.append({"dependency-name": name})
        else:
            field = re.fullmatch(r"  ([a-z-]+): (.+)", line)
            if not result or not field or field[1] not in FIELDS or field[1] in result[-1]:
                raise ValueError("Malformed or duplicate field")
            result[-1][field[1]] = field[2]
    if not result:
        raise ValueError("No dependencies")
    return result


def stable(version):
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version):
        raise ValueError("Not a stable semantic version")
    return tuple(map(int, version.split(".")))


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate lockfile key")
    return result


def lockfile(text, bun):
    if bun:
        # Bun's text format allows trailing commas. Preserve quoted strings verbatim.
        text = re.sub(r'("(?:[^"\\]|\\.)*")|,(?=\s*[\]}])', r'\1', text)
    data = json.loads(text, object_pairs_hook=unique_keys)
    if data["lockfileVersion"] not in ((1, 2) if bun else (3,)):
        raise ValueError("Unsupported lockfile format")
    packages = data.pop("packages")
    if not isinstance(packages, dict):
        raise ValueError("Missing package map")
    return data, packages


def package(path, entry, bun):
    if bun:
        if not isinstance(entry, list) or len(entry) < 3 or not isinstance(entry[2], dict):
            raise ValueError("Unsupported Bun package record")
        name, _, version = entry[0].rpartition("@")
        if path != name and not path.endswith("/" + name):
            raise ValueError("Ambiguous Bun package")
    else:
        _, marker, name = path.rpartition("node_modules/")
        if not marker or entry.get("name", name) != name or entry.get("link"):
            raise ValueError("Ambiguous npm package")
        version = entry["version"]
    return name, version


def compare_locks(before, after, bun):
    old_meta, old = lockfile(before, bun)
    new_meta, new = lockfile(after, bun)
    if old_meta != new_meta or new.keys() - old.keys():
        raise ValueError("Unexpected metadata or new package paths")
    changes = set()
    dropped = set()
    for path, entry in new.items():
        if old[path] == entry:
            continue
        name, previous = package(path, old[path], bun)
        target, version = package(path, entry, bun)
        start, end = stable(previous), stable(version)
        if target != name or start[0] != end[0] or end <= start:
            raise ValueError("Renamed, major or non-increasing version")
        kind = PATCH if start[1] == end[1] else MINOR
        changes.add((name, version, kind))
        old_info, new_info = (old[path][2], entry[2]) if bun else (old[path], entry)
        dropped.update(old_info.get("dependencies", {}).keys() - new_info.get("dependencies", {}).keys())
    # A new release may drop a transitive dependency, e.g. axios removing proxy-from-env.
    for path in old.keys() - new.keys():
        if package(path, old[path], bun)[0] not in dropped:
            raise ValueError("Unexplained removal")
    if not changes:
        raise ValueError("No upgrade")
    return changes


def verify_locks(commit, branch, base, deps, read):
    ecosystem = branch.split("/")[1]
    lock = LOCKFILES[ecosystem]
    if [p["sha"] for p in commit["parents"]] != [base] or not 1 <= len(commit["files"]) <= 20:
        raise ValueError("Unexpected parent or file count")
    actual = Counter()
    for file in commit["files"]:
        path = file["filename"]
        if file["status"] != "modified" or not re.fullmatch(r"(?:[\w-]+/)*" + re.escape(lock), path):
            raise ValueError("Only existing lockfiles are eligible for inference")
        actual.update(compare_locks(read(path, base), read(path, commit["sha"]), ecosystem == "bun"))

    # Count per directory: the same package may be updated in several lockfiles.
    # Match explicit types first so inference cannot consume a declared update.
    for dep in sorted(deps, key=lambda d: "update-type" not in d):
        key = (dep["dependency-name"], dep["dependency-version"])
        matches = [k for k in actual if k[:2] == key and k[2] == dep.get("update-type", k[2])]
        if len(matches) != 1:
            raise ValueError("Missing or ambiguous target")
        match = matches[0]
        actual[match] -= 1
        if not actual[match]:
            del actual[match]
    if actual:
        raise ValueError("Unlisted version change")
    return lock


def classify(commit, branch, base, read):
    if ((commit.get("author") or {}).get("login") != BOT
            or commit["commit"]["verification"]["verified"] is not True):
        return False, "Unverified Dependabot commit"
    try:
        deps = dependencies(commit["commit"]["message"])
        if any(d.get("update-type") not in (None, PATCH, MINOR) for d in deps):
            return False, "Major or unsupported update type"
        if all("update-type" in d for d in deps):
            return True, "Patch/minor updates verified in signed metadata"
        lock = verify_locks(commit, branch, base, deps, read)
        return True, f"Patch/minor updates verified against both revisions of {lock}"
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return False, "Incomplete metadata or ambiguous lockfile changes"


def api(path, raw=False):
    args = ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}"]
    if raw:
        args += ["-H", "Accept: application/vnd.github.raw+json"]
    data = subprocess.check_output(args, text=True)
    return data if raw else json.loads(data)


def read_file(path, sha):
    return api(f"contents/{quote(path)}?ref={sha}", raw=True)


def main():
    scan = os.environ["SCAN_OPEN"] == "true"
    if scan:
        candidates = [(pr["head"]["sha"], pr["head"]["ref"])
                      for pr in api("pulls?state=open&base=main&per_page=100")
                      if pr["user"]["login"] == BOT and not pr["draft"]
                      and (pr["head"]["repo"] or {}).get("full_name") == os.environ["GITHUB_REPOSITORY"]]
    else:
        candidates = [(os.environ["HEAD_SHA"], os.environ["HEAD_BRANCH"])]
    accepted = []
    for sha, branch in candidates:
        if not re.fullmatch("[0-9a-f]{40}", sha) or not branch.startswith("dependabot/"):
            raise ValueError("Unexpected revision")
        commit = api(f"commits/{sha}?per_page=100")
        if commit["sha"] != sha:
            raise ValueError("Unexpected commit response")
        eligible, reason = classify(commit, branch, os.environ["GITHUB_SHA"], read_file)
        if eligible:
            accepted.append(sha)
        status = "Eligible for CI checks" if eligible else "Manual review required"
        message = f"{sha[:12]}: {status}. {reason}."
        print(f"::notice::{message}")
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            print(f"- {message}", file=summary)
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print("eligible=" + str(not scan and bool(accepted)).lower(), file=output)
        print("eligible-shas=" + json.dumps(accepted), file=output)


if __name__ == "__main__":
    main()
