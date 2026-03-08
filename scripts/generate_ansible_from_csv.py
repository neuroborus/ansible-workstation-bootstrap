#!/usr/bin/env python3
import csv
from pathlib import Path
from typing import Any, Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent
CSV_PATH = BASE_DIR / "inventory" / "packages-review.csv"
VARS_PATH = BASE_DIR / "ansible" / "vars" / "packages.yml"
PLAYBOOK_PATH = BASE_DIR / "ansible" / "playbooks" / "packages.yml"

TRUTHY = {"1", "true", "yes", "y", "selected", "on"}
APT_MANAGERS = {"apt", "dpkg"}
PIP_MANAGERS = {"pip_user", "pip"}
SNAP_MANAGERS = {"snap"}


def is_true(value: str) -> bool:
    return value.strip().lower() in TRUTHY


def quote_yaml(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    text = str(value)
    if text == "":
        return '""'
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def to_yaml(value: Any, indent: int = 0) -> List[str]:
    pad = " " * indent
    lines: List[str] = []

    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, list) and not item:
                lines.append(f"{pad}{key}: []")
            elif isinstance(item, dict) and not item:
                lines.append(f"{pad}{key}: {{}}")
            elif isinstance(item, (dict, list)):
                lines.append(f"{pad}{key}:")
                lines.extend(to_yaml(item, indent + 2))
            else:
                lines.append(f"{pad}{key}: {quote_yaml(item)}")
        return lines

    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                lines.append(f"{pad}-")
                lines.extend(to_yaml(item, indent + 2))
            elif isinstance(item, list):
                lines.append(f"{pad}-")
                lines.extend(to_yaml(item, indent + 2))
            else:
                lines.append(f"{pad}- {quote_yaml(item)}")
        return lines

    lines.append(f"{pad}{quote_yaml(value)}")
    return lines


def load_selected_rows() -> List[Dict[str, str]]:
    if not CSV_PATH.exists():
        raise FileNotFoundError(f"CSV not found: {CSV_PATH}")

    selected_rows: List[Dict[str, str]] = []
    with CSV_PATH.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if not is_true(row.get("selected", "")):
                continue
            selected_rows.append(
                {
                    "manager": row.get("manager", "").strip(),
                    "name": row.get("name", "").strip(),
                    "version": row.get("version", "").strip(),
                    "level": row.get("level", "").strip(),
                    "pin_version": "true" if is_true(row.get("pin_version", "")) else "false",
                    "notes": row.get("notes", "").strip(),
                }
            )
    return selected_rows


def build_manifest(rows: List[Dict[str, str]]) -> Dict[str, Any]:
    apt_packages: List[Dict[str, str]] = []
    pip_packages: List[Dict[str, str]] = []
    snap_packages: List[Dict[str, str]] = []
    unsupported_selected: List[Dict[str, str]] = []

    for row in rows:
        manager = row["manager"].lower()
        level_raw = row.get("level", "").strip()
        try:
            level = int(level_raw) if level_raw else 0
        except ValueError:
            level = 0

        # Install only root apt packages (level=0); apt will resolve dependencies.
        if manager in APT_MANAGERS and level != 0:
            continue

        item = {
            "name": row["name"],
            "version": row["version"],
            "pin_version": row["pin_version"] == "true",
            "notes": row["notes"],
        }

        if manager in APT_MANAGERS:
            apt_packages.append(item)
        elif manager in PIP_MANAGERS:
            pip_packages.append(item)
        elif manager in SNAP_MANAGERS:
            snap_packages.append(item)
        else:
            unsupported_selected.append({"manager": row["manager"], **item})

    apt_packages.sort(key=lambda x: x["name"])
    pip_packages.sort(key=lambda x: x["name"])
    snap_packages.sort(key=lambda x: x["name"])
    unsupported_selected.sort(key=lambda x: (x["manager"], x["name"]))

    return {
        "package_manifest": {
            "apt_packages": apt_packages,
            "pip_packages": pip_packages,
            "snap_packages": snap_packages,
            "unsupported_selected": unsupported_selected,
        }
    }


def write_vars_file(manifest: Dict[str, Any]) -> None:
    VARS_PATH.parent.mkdir(parents=True, exist_ok=True)
    lines = ["---"]
    lines.extend(to_yaml(manifest))
    VARS_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_playbook_file() -> None:
    PLAYBOOK_PATH.parent.mkdir(parents=True, exist_ok=True)
    content = """---
- name: Install selected packages
  hosts: all
  become: true
  vars_files:
    - ../vars/packages.yml
  tasks:
    - name: Install unpinned apt packages
      ansible.builtin.apt:
        name: "{{ item.name }}"
        state: present
        update_cache: false
      loop: "{{ package_manifest.apt_packages | rejectattr('pin_version', 'equalto', true) | list }}"
      when: package_manifest.apt_packages | length > 0

    - name: Install pinned apt packages
      ansible.builtin.apt:
        name: "{{ item.name }}={{ item.version }}"
        state: present
        update_cache: false
      loop: "{{ package_manifest.apt_packages | selectattr('pin_version', 'equalto', true) | list }}"
      when: package_manifest.apt_packages | length > 0

    - name: Install unpinned pip user packages
      ansible.builtin.pip:
        name: "{{ item.name }}"
        state: present
        executable: pip3
        extra_args: --user
      loop: "{{ package_manifest.pip_packages | rejectattr('pin_version', 'equalto', true) | list }}"
      when: package_manifest.pip_packages | length > 0

    - name: Install pinned pip user packages
      ansible.builtin.pip:
        name: "{{ item.name }}=={{ item.version }}"
        state: present
        executable: pip3
        extra_args: --user
      loop: "{{ package_manifest.pip_packages | selectattr('pin_version', 'equalto', true) | list }}"
      when: package_manifest.pip_packages | length > 0

    - name: Install snap packages
      community.general.snap:
        name: "{{ item.name }}"
        state: present
      loop: "{{ package_manifest.snap_packages }}"
      when: package_manifest.snap_packages | length > 0
"""
    PLAYBOOK_PATH.write_text(content, encoding="utf-8")


def main() -> None:
    selected_rows = load_selected_rows()
    manifest = build_manifest(selected_rows)
    write_vars_file(manifest)
    write_playbook_file()

    print(f"Wrote {VARS_PATH}")
    print(f"Wrote {PLAYBOOK_PATH}")
    print(f"Selected packages: {len(selected_rows)}")


if __name__ == "__main__":
    main()
