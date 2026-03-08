# AGENTS Guide: Package Migration Workflow

This document defines the shared rules for agents working in this repository.

## Scope
- Goal: migrate only meaningful user-level tooling to a new machine.
- Target context: moving from Ubuntu-like system to TUXEDO OS.
- Main principle: keep migration list minimal and explicit.

## Source of Truth
- Review list for manual decisions: `inventory/packages-review.csv`
- APT dependency-only list: `inventory/packages-apt-dependencies.csv`
- Excluded packages with reasons: `inventory/packages-excluded.csv`
- Hierarchical visualization: `inventory/packages-review-tree.md`
- Inventory snapshot: `inventory/packages.json`

## CSV Structure Rules
- `packages-review.csv` contains actionable packages only.
- For APT packages, only roots (`level=0`) should stay in `packages-review.csv`.
- APT dependencies (`level>0`) must be moved to `packages-apt-dependencies.csv`.
- `packages-review.csv` must include: `group`, `parent`, `level`, `recommendation`, `description`, `notes`.
- Descriptions must be in English.

## Selection Rules
- Use `selected=yes` only for packages intended for explicit installation.
- Use `selected=no` for packages that should be skipped on migration.
- Keep `recommendation` aligned with `selected`:
- `migrate` when `selected=yes`
- `skip` when `selected=no`
- Add a clear English reason in `notes` when excluding.

## Universal Exclusion Policy
- Exclude packages that are clearly base OS components (init/login/shell/core runtime/meta packages).
- Exclude distro-specific branding or meta packages when target distro differs from source distro.
- Exclude packages that are transitive dependencies of selected roots (do not migrate them explicitly).
- Exclude language/runtime dependency layers that are auto-restored by project setup (for example global dependency stacks), unless explicitly required by user.
- Exclude packages tied to an unused desktop environment or platform stack on the target machine.
- Exclude app/server stacks that are not actively used by the user (principle: explicit need required).
- For every exclusion, record a short, concrete reason in English.

## Hierarchy and Dependencies
- `level=0` means root package (explicit install candidate).
- `level>0` means dependency inferred from selected set.
- `parent` should point to the likely root that pulls the dependency.
- Hierarchy is heuristic (based on package dependency inspection), not a perfect system graph.

## Ansible Generation Rules
- Generate manifests from `packages-review.csv` only.
- For APT, install only root entries (`level=0`).
- Let APT resolve and install transitive dependencies automatically.
- Keep non-APT managers (`npm_global`, `flatpak`, etc.) explicit in review list.

## External Repository Step
- Before package installation, ensure required third-party APT repositories are configured.
- Use `ansible/playbooks/repos.yml` for repository keys and sources.
- Repository setup must be conditional: add a repo only when at least one related package is selected.
- Use keyring-based `signed-by` repository configuration (avoid legacy global key import patterns).
- After repository changes, refresh APT cache before package install.

## Standard Workflow for Agents
1. Refresh inventory with `./scripts/collect_inventory.py`.
2. Rebuild pruned/hierarchical review files with `./scripts/prune_packages_for_migration.py`.
3. Apply policy-based updates in `inventory/packages-review.csv`.
4. Regenerate Ansible output with `./scripts/generate_ansible_from_csv.py`.
5. Run repository preflight: `ansible/playbooks/repos.yml` (or `bootstrap.yml` for full run).
6. Verify counts (`selected=yes/no`) and spot-check key packages.

## Editing Discipline
- Do not re-add dependency-level APT packages into the main review file.
- Do not remove exclusion reasons from `notes`.
- Keep all recommendation and description text in English.
- Prefer reproducible script changes over manual bulk edits.

## Deliverables After Changes
- Updated CSV files under `inventory/`.
- Updated manifests:
- `ansible/vars/packages.yml`
- `ansible/vars/repos.yml`
- `ansible/playbooks/repos.yml`
- `ansible/playbooks/bootstrap.yml`
- `ansible/playbooks/packages.yml`
- Brief summary of what changed and current selected count.
