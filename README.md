# Local Package Inventory and Ansible Manifest Workflow

This repo provides an agent-friendly workflow to migrate only meaningful packages to a new machine.

## Quickstart (Agent-Driven)

1. Ask the agent to refresh inventory:

```bash
./scripts/collect_inventory.py
```

2. Ask the agent to build migration-ready review files:

```bash
./scripts/prune_packages_for_migration.py
```

3. Review `inventory/packages-review.csv` and set marks:
- `selected=yes` for packages to install explicitly.
- `selected=no` for packages to skip.
- Keep reasons in `notes` (English).

4. Generate Ansible manifest:

```bash
./scripts/generate_ansible_from_csv.py
```

5. Configure external repositories if needed (conditional by selected packages):

```bash
ansible-playbook -i <inventory> ansible/playbooks/repos.yml
```

6. Run full install on the target host:

```bash
ansible-playbook -i <inventory> ansible/playbooks/bootstrap.yml
```

Shortcut: `bootstrap.yml` already runs repository setup before package install.

## Vendor Bootstrap (Third-Party Package Enablement)

Use this phase when selected packages are not available in default distro repositories.

- `ansible/playbooks/repos.yml` adds vendor repositories and signing keys (keyring + `signed-by`).
- Repository setup is conditional and only activates for selected package names.
- `ansible/playbooks/bootstrap.yml` runs Vendor Bootstrap first, then package installation.
- Packages without stable APT repositories should be handled as manual installers (`.deb`) or marked `selected=no`.

## Recommended Agent Prompts

- `Refresh package inventory and rebuild migration review files.`
- `Mark non-essential OS packages as selected=no and explain in notes.`
- `Regenerate Ansible manifests after CSV updates.`
- `Show what changed and current selected count.`

## Generated Files

- `inventory/packages.json` - raw package inventory snapshot.
- `inventory/packages-review.csv` - actionable list for manual marking.
- `inventory/packages-apt-dependencies.csv` - APT dependency-only entries (informational).
- `inventory/packages-excluded.csv` - excluded packages with reasons.
- `inventory/packages-review-tree.md` - hierarchy view (`group -> parent -> dependencies`).
- `ansible/vars/packages.yml` - generated variables for package install.
- `ansible/vars/repos.yml` - external repository definitions.
- `ansible/playbooks/repos.yml` - conditional repository/key setup.
- `ansible/playbooks/bootstrap.yml` - combined run (`repos.yml` -> `packages.yml`).
- `ansible/playbooks/packages.yml` - generated playbook.

## Collection Details

Collectors used by `collect_inventory.py`:

- `dpkg-query` (apt/dpkg)
- `snap list`
- `flatpak list`
- `pipx list --json`
- `python3 -m pip list --user --format=json`
- `npm list -g --depth=0 --json`
- `cargo install --list`

Notes:

- Collection is read-only and writes under `inventory/`.
- Missing commands/timeouts do not stop the run.
- Increase timeout if needed:

```bash
PACKAGE_COLLECT_TIMEOUT=60 ./scripts/collect_inventory.py
```

## Manifest Rules

- For APT, only root entries (`level=0`) are installed explicitly.
- APT dependencies are expected to be resolved automatically by package manager.
- `pip_user` entries marked `selected=yes` are installed via `pip3 --user`.
- Snap rows are installed via `community.general.snap`.
- Unsupported managers remain visible in vars as informational/manual handling entries.

## External Repositories (If Needed)

- Some selected packages may require vendor repositories not present on a clean target system.
- Repository setup is handled by `ansible/playbooks/repos.yml` using keyring-based `signed-by` APT entries.
- Repositories are added only when related selected package names are present in `ansible/vars/packages.yml`.
- Recommended run order:
1. `repos.yml`
2. `packages.yml`
- Or run once via `bootstrap.yml` (recommended).

Install `community.general` collection if needed:

```bash
ansible-galaxy collection install community.general
```
