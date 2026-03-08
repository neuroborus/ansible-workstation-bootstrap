#!/usr/bin/env python3
import csv
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent
INVENTORY_DIR = BASE_DIR / "inventory"
JSON_PATH = INVENTORY_DIR / "packages.json"
CSV_PATH = INVENTORY_DIR / "packages-review.csv"

CSV_COLUMNS = ["manager", "name", "version", "selected", "pin_version", "notes"]
COMMAND_TIMEOUT_SECONDS = int(os.environ.get("PACKAGE_COLLECT_TIMEOUT", "15"))


def run_command(cmd: List[str], timeout_seconds: int = COMMAND_TIMEOUT_SECONDS) -> str:
    if not shutil.which(cmd[0]):
        return ""
    try:
        result = subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
        return result.stdout
    except subprocess.TimeoutExpired:
        print(f"Timed out: {' '.join(cmd)}", file=sys.stderr)
        return ""
    except (subprocess.CalledProcessError, OSError):
        return ""


def collect_dpkg() -> List[Dict[str, str]]:
    output = run_command(["dpkg-query", "-W", "-f=${Package}\t${Version}\n"])
    packages: List[Dict[str, str]] = []
    for line in output.splitlines():
        if not line.strip() or "\t" not in line:
            continue
        name, version = line.split("\t", 1)
        packages.append({"manager": "apt", "name": name.strip(), "version": version.strip()})
    return packages


def collect_snap() -> List[Dict[str, str]]:
    output = run_command(["snap", "list"])
    packages: List[Dict[str, str]] = []
    lines = output.splitlines()
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        packages.append({"manager": "snap", "name": parts[0].strip(), "version": parts[1].strip()})
    return packages


def collect_flatpak() -> List[Dict[str, str]]:
    output = run_command(["flatpak", "list", "--columns=application,version"])
    packages: List[Dict[str, str]] = []
    for line in output.splitlines():
        if not line.strip() or "\t" not in line:
            continue
        name, version = line.split("\t", 1)
        packages.append({"manager": "flatpak", "name": name.strip(), "version": version.strip()})
    return packages


def collect_pipx() -> List[Dict[str, str]]:
    output = run_command(["pipx", "list", "--json"])
    if not output.strip():
        return []

    packages: List[Dict[str, str]] = []
    try:
        parsed = json.loads(output)
    except json.JSONDecodeError:
        return packages

    venvs = parsed.get("venvs", {})
    if isinstance(venvs, dict):
        for name, info in venvs.items():
            metadata = info.get("metadata", {}) if isinstance(info, dict) else {}
            main_package = metadata.get("main_package", {}) if isinstance(metadata, dict) else {}
            version = ""
            if isinstance(main_package, dict):
                version = str(main_package.get("package_version", "")).strip()
            packages.append({"manager": "pipx", "name": str(name).strip(), "version": version})
    return packages


def collect_pip_user() -> List[Dict[str, str]]:
    output = run_command(["python3", "-m", "pip", "list", "--user", "--format=json"])
    if not output.strip():
        return []

    packages: List[Dict[str, str]] = []
    try:
        parsed = json.loads(output)
    except json.JSONDecodeError:
        return packages

    if isinstance(parsed, list):
        for item in parsed:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "")).strip()
            version = str(item.get("version", "")).strip()
            if name:
                packages.append({"manager": "pip_user", "name": name, "version": version})
    return packages


def collect_npm_global() -> List[Dict[str, str]]:
    output = run_command(["npm", "list", "-g", "--depth=0", "--json"])
    if not output.strip():
        return []

    packages: List[Dict[str, str]] = []
    try:
        parsed = json.loads(output)
    except json.JSONDecodeError:
        return packages

    deps = parsed.get("dependencies", {}) if isinstance(parsed, dict) else {}
    if isinstance(deps, dict):
        for name, info in deps.items():
            version = ""
            if isinstance(info, dict):
                version = str(info.get("version", "")).strip()
            packages.append({"manager": "npm_global", "name": str(name).strip(), "version": version})
    return packages


def collect_cargo() -> List[Dict[str, str]]:
    output = run_command(["cargo", "install", "--list"])
    packages: List[Dict[str, str]] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped or not stripped.endswith(":"):
            continue
        # Example line: ripgrep v14.1.1:
        base = stripped[:-1]
        if " v" not in base:
            continue
        name, version = base.rsplit(" v", 1)
        packages.append({"manager": "cargo", "name": name.strip(), "version": version.strip()})
    return packages


def dedupe_and_sort(rows: List[Dict[str, str]]) -> List[Dict[str, str]]:
    seen = set()
    result = []
    for row in rows:
        key = (row.get("manager", ""), row.get("name", ""), row.get("version", ""))
        if key in seen:
            continue
        seen.add(key)
        result.append(
            {
                "manager": row.get("manager", ""),
                "name": row.get("name", ""),
                "version": row.get("version", ""),
            }
        )
    result.sort(key=lambda x: (x["manager"], x["name"]))
    return result


def write_json(rows: List[Dict[str, str]]) -> None:
    payload: Dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_packages": len(rows),
        "packages": rows,
    }
    JSON_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def write_csv(rows: List[Dict[str, str]]) -> None:
    with CSV_PATH.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "manager": row["manager"],
                    "name": row["name"],
                    "version": row["version"],
                    "selected": "",
                    "pin_version": "",
                    "notes": "",
                }
            )


def main() -> None:
    INVENTORY_DIR.mkdir(parents=True, exist_ok=True)

    rows: List[Dict[str, str]] = []
    rows.extend(collect_dpkg())
    rows.extend(collect_snap())
    rows.extend(collect_flatpak())
    rows.extend(collect_pipx())
    rows.extend(collect_pip_user())
    rows.extend(collect_npm_global())
    rows.extend(collect_cargo())

    normalized = dedupe_and_sort(rows)
    write_json(normalized)
    write_csv(normalized)

    print(f"Wrote {JSON_PATH}")
    print(f"Wrote {CSV_PATH}")
    print(f"Detected {len(normalized)} packages.")


if __name__ == "__main__":
    main()
