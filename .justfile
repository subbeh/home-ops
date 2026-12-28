#!/usr/bin/env -S just --justfile

set default-list
set default-script
set lazy
set quiet
set script-interpreter := ['bash', '-euo', 'pipefail']
set shell := ['bash', '-euo', 'pipefail', '-c']

# Ansible Recipes
[group('ansible')]
mod ansible "ansible"

# Terraform Recipes
[group('tf')]
mod tf "terraform"

[private]
log lvl msg *args:
    gum log -t rfc3339 -s -l "{{ lvl }}" "{{ msg }}" {{ args }}

# Install the git hooks and Ansible collections, once per clone
[group('docs')]
setup:
    pre-commit install
    ansible-galaxy collection install -r {{ justfile_directory() }}/requirements.yml

# Regenerate the generated pages in docs/, and render the diagrams to SVG
[group('docs')]
docs:
    ansible-playbook {{ justfile_directory() }}/ansible/playbooks/docs.yaml
    # Not in the playbook: the PR check runs it without d2 and compares only the .d2 sources,
    # since a d2 Version Bump changes the SVG bytes. For the same reason only a changed .d2 is rendered.
    # shortcut: a d2 Version Bump's styling shows up only once a diagram changes; to re-render all, delete the SVGs first.
    for f in {{ justfile_directory() }}/docs/diagrams/*.d2; do
      if [[ -f "${f%.d2}.svg" ]] && git diff --quiet HEAD -- "$f"; then continue; fi
      d2 --omit-version "$f" "${f%.d2}.svg" 2>/dev/null || d2 --omit-version "$f" "${f%.d2}.svg"
    done

# Run the PR check's Ansible steps as CI does, without the mise env
[group('docs')]
check:
    # The mise shim re-adds ANSIBLE_PLAYBOOK_DIR, which moves relative include_vars paths; call the real binaries.
    bin=$(dirname "$(mise which ansible)")
    cd {{ justfile_directory() }}
    ci() { env -u ANSIBLE_PLAYBOOK_DIR ANSIBLE_CONFIG=ansible/ansible.cfg "$bin/$@"; }
    ci ansible-playbook --syntax-check ansible/playbooks/services.yaml ansible/playbooks/pve.yaml ansible/playbooks/hosts.yaml ansible/playbooks/hosts-update.yaml ansible/playbooks/host-fix.yaml
    # Its success output is every Service definition, so print it only on failure.
    out=$(ci ansible localhost -m ansible.builtin.include_vars \
      -a '{"dir": "ansible/services", "files_matching": "\\.ya?ml$", "depth": 1}' 2>&1) || { echo "$out"; exit 1; }

# Self-test the docs-covers and worktree-setup hooks, the network filters, the hermes plugins and scripts and qBittorrent's
[group('docs')]
docs-test:
    {{ justfile_directory() }}/scripts/docs-covers.test.sh
    {{ justfile_directory() }}/scripts/worktree-setup.test.sh
    python3 -I {{ justfile_directory() }}/scripts/network.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-homelab.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-googlehealth.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-crawl4ai.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-profile-io.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-homelab-incidents.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-hosts-update-results.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-quota-alerts.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-go-usage.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-go-models.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-github-updates.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-kanban-board.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-service-releases.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-weekly-releases.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-actions-failures.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-renovate-reviews.test.py
    python3 -I {{ justfile_directory() }}/scripts/hermes-renovate-cards.test.py
    python3 -I {{ justfile_directory() }}/scripts/qbittorrent-port-forward.test.py
