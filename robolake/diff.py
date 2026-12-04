"""Compare two published versions of a dataset, one source episode at a time."""
import json

from .catalog import Catalog, CatalogError

# Change kinds in the order they are counted and described.
LABELS = {
    "added": "added",
    "removed": "removed",
    "corrected": "corrected",
    "reverted": "reverted",
    "replaced": "replaced",
    "validated": "newly validated",
    "quarantined": "newly quarantined",
    "reasons_changed": "new quarantine reasons",
    "split_changed": "moved split",
}


def ancestors(catalog: Catalog, manifest_sha: str) -> set[str]:
    """Return the IDs of every recording that a recording corrects, directly or through earlier corrections."""
    found = set()
    record = json.loads(catalog.object_path(manifest_sha).read_bytes())
    while "correction" in record:
        found.add(record["correction"]["parent_id"])
        record = json.loads(catalog.object_path(record["correction"]["parent_manifest_sha256"]).read_bytes())
    return found


def members(catalog: Catalog, manifest: dict) -> dict[str, dict]:
    """Map each source episode (its group) to the recording a version pins for it."""
    pinned = {}
    for status, entries in (("validated", manifest["episodes"]), ("quarantined", manifest["quarantined"])):
        for entry in entries:
            record = json.loads(catalog.object_path(entry["manifest_sha256"]).read_bytes())
            report = json.loads(catalog.object_path(entry["validation_sha256"]).read_bytes())
            pinned[record["group"]] = {
                "episode": record["source"]["episode"],
                "id": entry["id"],
                "manifest_sha256": entry["manifest_sha256"],
                "status": status,
                "split": entry.get("split"),
                "issues": [issue["code"] for issue in report["issues"]],
            }
    return pinned


def change_kinds(catalog: Catalog, before: dict | None, after: dict | None) -> list[str]:
    if before is None:
        return ["added"]
    if after is None:
        return ["removed"]
    kinds = []
    if before["id"] != after["id"]:
        if before["id"] in ancestors(catalog, after["manifest_sha256"]):
            kinds.append("corrected")
        elif after["id"] in ancestors(catalog, before["manifest_sha256"]):
            kinds.append("reverted")
        else:
            kinds.append("replaced")
    if before["status"] != after["status"]:
        kinds.append(after["status"])
    elif after["status"] == "quarantined" and before["issues"] != after["issues"]:
        kinds.append("reasons_changed")
    elif after["status"] == "validated" and before["split"] != after["split"]:
        kinds.append("split_changed")
    return kinds


def describe(kinds: list[str], before: dict | None, after: dict | None) -> str:
    def status(side: dict) -> str:
        reasons = ", ".join(side["issues"])
        return side["status"] + (f" ({reasons})" if reasons else "")

    if before is None:
        return f"Added as {status(after)}"
    if after is None:
        return f"Removed (was {status(before)})"
    parts = []
    recording = {"corrected": "corrected recording", "reverted": "earlier recording", "replaced": "different recording"}
    parts += [recording[kind] for kind in kinds if kind in recording]
    if before["status"] != after["status"]:
        parts.append(f"{status(before)} → {status(after)}")
    if "reasons_changed" in kinds:
        parts.append(f"quarantine reasons {', '.join(before['issues'])} → {', '.join(after['issues'])}")
    if "split_changed" in kinds:
        parts.append(f"split {before['split']} → {after['split']}")
    text = "; ".join(parts)
    return text[:1].upper() + text[1:]


def compare(catalog: Catalog, old: str, new: str) -> dict:
    """Describe how version `new` differs from version `old`, matching recordings by source episode."""
    versions = (catalog.version(old), catalog.version(new))
    if versions[0]["dataset"] != versions[1]["dataset"]:
        raise CatalogError("Both versions must belong to the same dataset.")
    before, after = (members(catalog, manifest) for manifest in versions)
    counts = {kind: 0 for kind in LABELS} | {"unchanged": 0}
    changes = []
    for group in sorted(before.keys() | after.keys(),
                        key=lambda key: ((before.get(key) or after.get(key))["episode"], key)):
        first, second = before.get(group), after.get(group)
        kinds = change_kinds(catalog, first, second)
        if not kinds:
            counts["unchanged"] += 1
            continue
        for kind in kinds:
            counts[kind] += 1
        changes.append({
            "episode": (first or second)["episode"],
            "group": group,
            "kinds": kinds,
            "description": describe(kinds, first, second),
            "before": first,
            "after": second,
        })
    headline = " · ".join(
        f"{count} {LABELS.get(kind, kind)}" for kind, count in counts.items() if count
    ) or "No episodes"

    def side(identity: str, manifest: dict) -> dict:
        return {
            "id": identity,
            "rules_version": manifest["rules_version"],
            "validated": len(manifest["episodes"]),
            "quarantined": len(manifest["quarantined"]),
        }

    return {
        "dataset": versions[0]["dataset"],
        "from": side(old, versions[0]),
        "to": side(new, versions[1]),
        "counts": counts,
        "headline": headline,
        "changes": changes,
    }


def render(diff: dict) -> str:
    """Format a comparison for the terminal."""
    old, new = diff["from"], diff["to"]
    lines = [
        f"Dataset {diff['dataset']}: {old['id'][:12]} → {new['id'][:12]}",
        f"Rules v{old['rules_version']} → v{new['rules_version']} · "
        f"validated {old['validated']} → {new['validated']} · "
        f"quarantined {old['quarantined']} → {new['quarantined']}",
        diff["headline"],
    ]
    lines += [f"  Episode {change['episode']:04d}  {change['description']}" for change in diff["changes"]]
    return "\n".join(lines)
