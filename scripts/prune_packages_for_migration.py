#!/usr/bin/env python3
import csv
import json
import re
import shutil
import subprocess
from collections import defaultdict, deque
from pathlib import Path
from typing import DefaultDict, Dict, List, Set, Tuple

import importlib.metadata as ilm

BASE_DIR = Path(__file__).resolve().parent.parent
INVENTORY_DIR = BASE_DIR / "inventory"
PACKAGES_JSON_PATH = INVENTORY_DIR / "packages.json"
REVIEW_CSV_PATH = INVENTORY_DIR / "packages-review.csv"
EXCLUDED_CSV_PATH = INVENTORY_DIR / "packages-excluded.csv"
TREE_PATH = INVENTORY_DIR / "packages-review-tree.md"
APT_DEPS_CSV_PATH = INVENTORY_DIR / "packages-apt-dependencies.csv"

REVIEW_COLUMNS = [
    "manager",
    "name",
    "version",
    "group",
    "parent",
    "level",
    "selected",
    "pin_version",
    "recommendation",
    "description",
    "notes",
]
EXCLUDED_COLUMNS = ["manager", "name", "version", "description", "recommendation", "reason"]
APT_DEPS_COLUMNS = ["name", "version", "parent", "level", "description", "recommendation", "reason"]

SYSTEM_APT_PATTERNS = [
    r"^linux-(image|headers|modules|tools)",
    r"^linux-firmware$",
    r"^grub",
    r"^shim",
    r"^os-prober$",
    r"^ubuntu-(desktop|minimal|standard|release-upgrader-core)",
    r"^xserver-xorg",
    r"^nvidia-",
    r"^(amd64|intel)-microcode$",
    r"^network-manager",
    r"^systemd",
]

ALWAYS_INCLUDE_MANAGERS = {"pip_user", "pipx", "npm_global", "cargo", "snap", "flatpak"}


def run_command(cmd: List[str]) -> str:
    if not shutil.which(cmd[0]):
        return ""
    try:
        result = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=20)
    except (subprocess.SubprocessError, OSError):
        return ""
    return result.stdout


def get_manual_apt_packages() -> Set[str]:
    output = run_command(["apt-mark", "showmanual"])
    return {line.strip() for line in output.splitlines() if line.strip()}


def get_apt_summaries() -> Dict[str, str]:
    output = run_command(["dpkg-query", "-W", "-f=${Package}\t${binary:Summary}\n"])
    summaries: Dict[str, str] = {}
    for line in output.splitlines():
        if "\t" not in line:
            continue
        name, summary = line.split("\t", 1)
        name = name.strip()
        summary = summary.strip()
        if name and summary:
            summaries[name] = summary
    return summaries


def get_python_summaries() -> Dict[str, str]:
    summaries: Dict[str, str] = {}
    for dist in ilm.distributions():
        try:
            name = (dist.metadata.get("Name") or "").strip()
            summary = (dist.metadata.get("Summary") or "").strip()
        except Exception:
            continue
        if name and summary:
            summaries[name.lower()] = summary
    return summaries


def get_npm_summaries() -> Dict[str, str]:
    root = run_command(["npm", "root", "-g"]).strip()
    if not root:
        return {}

    base = Path(root)
    if not base.exists():
        return {}

    summaries: Dict[str, str] = {}
    for package_json in base.glob("*/package.json"):
        try:
            payload = json.loads(package_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        name = str(payload.get("name", "")).strip()
        desc = str(payload.get("description", "")).strip()
        if name and desc:
            summaries[name] = desc
    return summaries


def get_snap_summary(name: str) -> str:
    info = run_command(["snap", "info", name])
    for line in info.splitlines():
        if line.lower().startswith("summary:"):
            return line.split(":", 1)[1].strip()
    return ""


def get_flatpak_summary(name: str) -> str:
    info = run_command(["flatpak", "info", name])
    for line in info.splitlines():
        if line.lower().startswith("comment:"):
            return line.split(":", 1)[1].strip()
    return ""


def get_description(
    manager: str,
    name: str,
    apt_summaries: Dict[str, str],
    py_summaries: Dict[str, str],
    npm_summaries: Dict[str, str],
    snap_cache: Dict[str, str],
    flatpak_cache: Dict[str, str],
) -> str:
    manager = manager.lower()
    if manager in {"apt", "dpkg"}:
        return apt_summaries.get(name, "System package installed via APT.")
    if manager in {"pip_user", "pip", "pipx"}:
        return py_summaries.get(name.lower(), "Python package installed in user environment.")
    if manager == "npm_global":
        return npm_summaries.get(name, "Node.js global package/CLI tool.")
    if manager == "cargo":
        return "Rust CLI tool installed with cargo."
    if manager == "snap":
        if name not in snap_cache:
            snap_cache[name] = get_snap_summary(name)
        return snap_cache[name] or "Snap application."
    if manager == "flatpak":
        if name not in flatpak_cache:
            flatpak_cache[name] = get_flatpak_summary(name)
        return flatpak_cache[name] or "Flatpak application."
    return "Package description unavailable."


def get_direct_apt_dependencies(name: str) -> Set[str]:
    output = run_command(["apt-cache", "depends", name])
    deps: Set[str] = set()
    for line in output.splitlines():
        stripped = line.strip()
        if not (stripped.startswith("Depends:") or stripped.startswith("PreDepends:")):
            continue
        dep = stripped.split(":", 1)[1].strip()
        dep = dep.strip("<>")
        if dep and not dep.startswith("|"):
            deps.add(dep)
    return deps


def infer_group(name: str, manager: str) -> str:
    low = name.lower()
    if manager in {"snap", "flatpak"}:
        return "desktop-apps"
    if manager in {"pip_user", "pip", "pipx"}:
        return "python-tools"
    if manager == "npm_global":
        return "node-tools"
    if manager == "cargo":
        return "rust-tools"
    if any(
        token in low
        for token in [
            "android",
            "adb",
            "aapt",
            "aidl",
            "apktool",
            "apksigner",
            "gradle",
            "openjdk",
            "jdk",
        ]
    ):
        return "android-toolchain"
    if any(token in low for token in ["docker", "containerd", "podman"]):
        return "containers"
    if any(token in low for token in ["nginx", "apache", "caddy"]):
        return "web-stack"
    if any(token in low for token in ["gcc", "g++", "cmake", "make", "clang", "build-essential"]):
        return "build-toolchain"
    return "system-tools"


def build_apt_hierarchy(selected_apt_names: Set[str]) -> Tuple[Dict[str, str], Dict[str, int]]:
    if not selected_apt_names:
        return {}, {}

    dep_map: Dict[str, Set[str]] = {}
    reverse_map: DefaultDict[str, Set[str]] = defaultdict(set)

    for pkg in selected_apt_names:
        deps = get_direct_apt_dependencies(pkg)
        local = {d for d in deps if d in selected_apt_names}
        dep_map[pkg] = local
        for dep in local:
            reverse_map[dep].add(pkg)

    # Roots are packages that are not dependencies of other selected packages.
    roots = sorted(pkg for pkg in selected_apt_names if pkg not in reverse_map)
    if not roots:
        roots = sorted(selected_apt_names)

    parent: Dict[str, str] = {}
    level: Dict[str, int] = {}
    visited: Set[str] = set()
    queue = deque((root, 0) for root in roots)

    while queue:
        node, depth = queue.popleft()
        if node in visited:
            continue
        visited.add(node)
        level[node] = depth
        for dep in sorted(dep_map.get(node, set())):
            if dep not in parent:
                parent[dep] = node
            queue.append((dep, depth + 1))

    for pkg in selected_apt_names:
        if pkg not in level:
            level[pkg] = 0

    return parent, level


def is_system_apt_package(name: str) -> bool:
    return any(re.search(pattern, name) for pattern in SYSTEM_APT_PATTERNS)


def load_packages() -> List[Dict[str, str]]:
    payload = json.loads(PACKAGES_JSON_PATH.read_text(encoding="utf-8"))
    packages = payload.get("packages", [])
    rows: List[Dict[str, str]] = []
    for row in packages:
        if not isinstance(row, dict):
            continue
        rows.append(
            {
                "manager": str(row.get("manager", "")).strip(),
                "name": str(row.get("name", "")).strip(),
                "version": str(row.get("version", "")).strip(),
            }
        )
    return rows


def classify(
    rows: List[Dict[str, str]], manual_apt: Set[str]
) -> Tuple[List[Dict[str, str]], List[Dict[str, str]], List[Dict[str, str]]]:
    keep: List[Dict[str, str]] = []
    exclude: List[Dict[str, str]] = []
    apt_deps: List[Dict[str, str]] = []
    apt_summaries = get_apt_summaries()
    py_summaries = get_python_summaries()
    npm_summaries = get_npm_summaries()
    snap_cache: Dict[str, str] = {}
    flatpak_cache: Dict[str, str] = {}

    selected_apt_names: Set[str] = set()
    preselected_rows: List[Dict[str, str]] = []
    preexcluded_rows: List[Dict[str, str]] = []

    for row in rows:
        manager = row["manager"].lower()
        name = row["name"]
        description = get_description(
            manager,
            name,
            apt_summaries,
            py_summaries,
            npm_summaries,
            snap_cache,
            flatpak_cache,
        )

        if manager in ALWAYS_INCLUDE_MANAGERS:
            preselected_rows.append(
                {
                    **row,
                    "description": description,
                    "recommendation": "migrate",
                }
            )
            continue

        if manager in {"apt", "dpkg"}:
            if name not in manual_apt:
                preexcluded_rows.append(
                    {
                        **row,
                        "description": description,
                        "recommendation": "skip",
                        "reason": "APT auto-dependency; it will be reinstalled when primary packages are installed.",
                    }
                )
                continue
            if is_system_apt_package(name):
                preexcluded_rows.append(
                    {
                        **row,
                        "description": description,
                        "recommendation": "skip",
                        "reason": "System or hardware-specific package; better rely on defaults on the new OS.",
                    }
                )
                continue
            selected_apt_names.add(name)
            preselected_rows.append(
                {
                    **row,
                    "description": description,
                    "recommendation": "migrate",
                }
            )
            continue

        preexcluded_rows.append(
            {
                **row,
                "description": description,
                "recommendation": "skip",
                "reason": "Not classified for automatic migration; review manually.",
            }
        )

    apt_parent, apt_level = build_apt_hierarchy(selected_apt_names)

    for row in preselected_rows:
        manager = row["manager"].lower()
        name = row["name"]
        group = infer_group(name, manager)

        if manager in {"apt", "dpkg"}:
            parent = apt_parent.get(name, "")
            level = apt_level.get(name, 0)
        else:
            parent = ""
            level = 0

        note_parts = [row["description"], f"Recommendation: {row['recommendation']}."]
        if parent:
            note_parts.append(f"Likely pulled with parent package: {parent}.")

        keep.append(
            {
                "manager": row["manager"],
                "name": name,
                "version": row["version"],
                "group": group,
                "parent": parent,
                "level": str(level),
                "selected": "yes",
                "pin_version": "",
                "recommendation": row["recommendation"],
                "description": row["description"],
                "notes": " ".join(note_parts),
            }
        )

    for row in preexcluded_rows:
        exclude.append(
            {
                "manager": row["manager"],
                "name": row["name"],
                "version": row["version"],
                "description": row["description"],
                "recommendation": row["recommendation"],
                "reason": row["reason"],
            }
        )

    filtered_keep: List[Dict[str, str]] = []
    for row in keep:
        manager = row["manager"].lower()
        level = int(row["level"]) if row["level"] else 0
        if manager in {"apt", "dpkg"} and level > 0:
            apt_deps.append(
                {
                    "name": row["name"],
                    "version": row["version"],
                    "parent": row["parent"],
                    "level": row["level"],
                    "description": row["description"],
                    "recommendation": "inherit_parent",
                    "reason": "APT dependency; do not mark manually in packages-review.csv.",
                }
            )
            continue
        filtered_keep.append(row)

    keep = filtered_keep
    keep.sort(key=lambda x: (x["group"], x["manager"], x["name"]))
    exclude.sort(key=lambda x: (x["manager"], x["name"]))
    apt_deps.sort(key=lambda x: (int(x["level"]), x["parent"], x["name"]))
    return keep, exclude, apt_deps


def write_csv(path: Path, columns: List[str], rows: List[Dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in columns})


def write_tree(rows: List[Dict[str, str]]) -> None:
    grouped: DefaultDict[str, List[Dict[str, str]]] = defaultdict(list)
    children: DefaultDict[str, List[Dict[str, str]]] = defaultdict(list)
    roots: DefaultDict[str, List[Dict[str, str]]] = defaultdict(list)

    for row in rows:
        grouped[row["group"]].append(row)
        if row.get("parent"):
            children[row["parent"]].append(row)
        else:
            roots[row["group"]].append(row)

    for key in children:
        children[key].sort(key=lambda x: x["name"])
    for key in roots:
        roots[key].sort(key=lambda x: x["name"])

    lines = ["# Package Migration Tree", ""]
    for group in sorted(grouped.keys()):
        lines.append(f"## {group}")
        lines.append("")
        group_roots = roots[group]
        for root in group_roots:
            lines.append(f"- {root['name']} ({root['manager']}) - {root['description']}")
            stack = [(root["name"], 1)]
            while stack:
                parent_name, depth = stack.pop()
                direct_children = sorted(children.get(parent_name, []), key=lambda x: x["name"], reverse=True)
                for child in direct_children:
                    lines.append(
                        f"{'  ' * depth}- {child['name']} ({child['manager']}) - {child['description']}"
                    )
                    stack.append((child["name"], depth + 1))
        lines.append("")

    TREE_PATH.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def main() -> None:
    if not PACKAGES_JSON_PATH.exists():
        raise FileNotFoundError(f"Missing {PACKAGES_JSON_PATH}")

    rows = load_packages()
    manual_apt = get_manual_apt_packages()
    keep, exclude, apt_deps = classify(rows, manual_apt)

    write_csv(REVIEW_CSV_PATH, REVIEW_COLUMNS, keep)
    write_csv(EXCLUDED_CSV_PATH, EXCLUDED_COLUMNS, exclude)
    write_csv(APT_DEPS_CSV_PATH, APT_DEPS_COLUMNS, apt_deps)
    write_tree(keep)

    print(f"Updated {REVIEW_CSV_PATH} with {len(keep)} recommended packages")
    print(f"Wrote {EXCLUDED_CSV_PATH} with {len(exclude)} excluded packages")
    print(f"Wrote {APT_DEPS_CSV_PATH} with {len(apt_deps)} apt dependency packages")
    print(f"Wrote {TREE_PATH}")


if __name__ == "__main__":
    main()
