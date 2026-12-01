"""Offline, in-memory projection of a complete three-system outline.

This is not a registry migration, historical deletion, source authentication, or
BKT approval. Callers must independently audit the exact input and output hashes.
"""
import hashlib
import json

POLICY_VERSION = "xkw-active-outline-v1"
MAX_INPUT_BYTES = 20_000_000
MAX_OUTPUT_BYTES = 20_000_000
MAX_NODES = 50_000
MAX_DEPTH = 100
_ALLOWED = ("初中数学", "五四制小学衔接")
_EXCLUDED = "竞赛数学"


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError("non-finite JSON number")


def _json_bytes(obj):
    try:
        return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("invalid or excessively nested JSON") from exc


def project_outline(outline_bytes):
    """Return (UTF-8 JSON bytes, audit manifest), never read or write storage.

    Input must contain all three exact roots, including the excluded root. Values
    outside the three filtering arrays are preserved, as are the retained array
    members and their order. JSON formatting is not preserved.
    """
    if not isinstance(outline_bytes, bytes) or not 0 < len(outline_bytes) <= MAX_INPUT_BYTES:
        raise ValueError("invalid input bytes or size")
    try:
        doc = json.loads(outline_bytes.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_invalid_constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ValueError("invalid UTF-8 JSON") from exc
    if not isinstance(doc, dict) or "version" not in doc or "source_name" not in doc:
        raise ValueError("original outline metadata required")
    systems, nodes, leaves = (doc.get(key) for key in ("systems", "nodes", "leaf_points"))
    if not all(isinstance(x, list) for x in (systems, nodes, leaves)) or not nodes or len(nodes) > MAX_NODES or len(leaves) > MAX_NODES or len(systems) != 3:
        raise ValueError("invalid outline arrays or size")
    roots = {}
    for root in systems:
        if not isinstance(root, dict) or root.get("title") not in (*_ALLOWED, _EXCLUDED) or root["title"] in roots:
            raise ValueError("unknown or duplicate root")
        roots[root["title"]] = root
    if set(roots) != {*_ALLOWED, _EXCLUDED}:
        raise ValueError("all original roots required")
    by_id, by_path, by_text = {}, {}, set()
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError("invalid node")
        ident, path = node.get("id"), node.get("path")
        if not isinstance(ident, str) or not ident.startswith("kp-") or len(ident) <= 3:
            raise ValueError("invalid node ID")
        if not isinstance(path, list) or not 1 <= len(path) <= MAX_DEPTH or any(not isinstance(x, str) or not x or x != x.strip() for x in path):
            raise ValueError("invalid node path")
        path = tuple(path)
        text = " / ".join(path)
        if path[0] not in roots or node.get("title") != path[-1] or node.get("system") != path[0] or node.get("path_text") != text or type(node.get("level")) is not int or node["level"] != len(path) or type(node.get("is_leaf")) is not bool:
            raise ValueError("inconsistent node metadata")
        if ident in by_id or path in by_path or text in by_text:
            raise ValueError("duplicate node identity or path")
        by_id[ident], by_path[path] = node, node
        by_text.add(text)
    for path, node in by_path.items():
        parent = by_path.get(path[:-1]) if len(path) > 1 else None
        if (len(path) > 1 and parent is None) or node.get("parent_id") != (parent["id"] if parent else ""):
            raise ValueError("inconsistent parent")
    seen = set()
    stack = [(root, ()) for root in reversed(systems)]
    while stack:
        item, parent_path = stack.pop()
        if not isinstance(item, dict) or not isinstance(item.get("title"), str) or not isinstance(item.get("children"), list):
            raise ValueError("invalid tree node")
        path = (*parent_path, item["title"])
        node = by_path.get(path)
        if node is None or node["id"] in seen or item.get("id") != node["id"] or node["is_leaf"] != (not item["children"]):
            raise ValueError("tree and node index differ")
        # Tree levels are source heading levels, unlike index path depth.
        for key in ("path", "path_text", "is_leaf", "system", "parent_id"):
            if key in item and item[key] != node[key]:
                raise ValueError("tree metadata differs from index")
        if len(path) > 1 and any(key not in item for key in ("path", "path_text", "is_leaf", "level")):
            raise ValueError("incomplete decorated tree")
        if "level" in item and (type(item["level"]) is not int or item["level"] < 1):
            raise ValueError("invalid tree heading level")
        seen.add(node["id"])
        stack.extend((child, path) for child in reversed(item["children"]))
    if seen != set(by_id):
        raise ValueError("tree does not cover node index")
    leaf_ids = set()
    for leaf in leaves:
        if not isinstance(leaf, dict) or not isinstance(leaf.get("id"), str):
            raise ValueError("invalid leaf")
        ident = leaf["id"]
        node = by_id.get(ident)
        if node is None or ident in leaf_ids or not node["is_leaf"]:
            raise ValueError("invalid leaf identity")
        for key in ("id", "system", "title", "path", "path_text", "level", "is_leaf"):
            if key not in leaf or leaf[key] != node[key] or type(leaf[key]) is not type(node[key]):
                raise ValueError("leaf metadata differs from node index")
        if "parent_id" in leaf and leaf["parent_id"] != node["parent_id"]:
            raise ValueError("leaf parent differs")
        leaf_ids.add(ident)
    if leaf_ids != {n["id"] for n in nodes if n["is_leaf"]}:
        raise ValueError("leaf index incomplete")
    excluded = [n for n in nodes if n["system"] == _EXCLUDED]
    counts = {}
    for system in (*_ALLOWED, _EXCLUDED):
        entries = [n for n in nodes if n["system"] == system]
        n, l = len(entries), sum(x["is_leaf"] for x in entries)
        counts[system] = {"excluded_nodes": n if system == _EXCLUDED else 0, "excluded_leaves": l if system == _EXCLUDED else 0, "retained_nodes": 0 if system == _EXCLUDED else n, "retained_leaves": 0 if system == _EXCLUDED else l}
    total = {key: sum(c[key] for c in counts.values()) for key in next(iter(counts.values()))}
    # Canonical JSON pairs in original index order, documented for reproducibility.
    excluded_identity = [[n["id"], n["path"]] for n in excluded]
    projected = dict(doc)
    projected["systems"] = [root for root in systems if root["title"] in _ALLOWED]
    projected["nodes"] = [node for node in nodes if node["system"] in _ALLOWED]
    projected["leaf_points"] = [leaf for leaf in leaves if leaf["system"] in _ALLOWED]
    output = _json_bytes(projected)
    if len(output) > MAX_OUTPUT_BYTES:
        raise ValueError("output size limit exceeded")
    manifest = {"policy_version": POLICY_VERSION, "input_sha256": hashlib.sha256(outline_bytes).hexdigest(), "output_sha256": hashlib.sha256(output).hexdigest(), "original_outline_version": doc["version"], "systems": counts, "total": total, "excluded_node_id_path_sha256": hashlib.sha256(_json_bytes(excluded_identity)).hexdigest(), "excluded_digest_format": "UTF-8 compact JSON array of [node_id,path] pairs in original nodes order", "artifact": "derived_active_catalog", "historical_registry_deletion_authorized": False, "bkt_approved": False}
    return output, manifest
