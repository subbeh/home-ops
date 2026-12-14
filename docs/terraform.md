---
covers:
  - terraform/mod.just
  - terraform/tfe-admin/main.tf
---
# Terraform

Each directory in `terraform/` is a stack with its state in Terraform Cloud (org `sbbh-cloud`, one workspace per stack, named after it). [terraform-stacks.md](terraform-stacks.md) lists them.

## How stacks run

- **VCS-driven stacks** run in TFC from `main`, on changes to their own directory or to `ansible/group_vars/all/network.yaml`, which both read. PRs get speculative plans, which post their own PR checks; merging applies.
  - `cloudflare` applies automatically.
  - `tailscale` waits for a manual confirm in the TFC UI, since a bad policy can cut off the tailnet.
- **`tfe-admin`** creates those workspaces and their sensitive env vars, and the deploy and merge-renovate workflows' GitHub secrets. It runs on the laptop (execution mode Local, state in TFC):

  ```sh
  just tf::apply tfe-admin
  ```

  The recipe sets `TF_TOKEN_app_terraform_io` and `TFE_TOKEN` from Bitwarden's `TFC_API_TOKEN` (so no `terraform login`), `BW_ACCESS_TOKEN` and `BW_ORGANIZATION_ID` for the Bitwarden provider from your `BWS_ACCESS_TOKEN`, and `GITHUB_TOKEN` from `gh auth token`. `just tf::init <stack>` sets only the TFC token. The one-time bootstrap is in [runbooks/manual-setup.md](runbooks/manual-setup.md).

## Secrets

Workspaces read provider credentials from env vars that `tfe-admin` copies from Bitwarden Secrets Manager. The mapping is the `env` map in `locals.workspaces`, from variable name to Bitwarden key. To rotate a secret, change it in Bitwarden, then run `just tf::apply tfe-admin`.

GitHub secrets come from Bitwarden too, except the Tailscale CI client: the `tailscale` stack creates it and `tfe-admin` reads it from that workspace's outputs. Until `tailscale` has applied once, `tfe-admin` skips those two secrets, so run it again afterwards.

## Adding a stack

1. Create `terraform/<name>/main.tf` with a `cloud` block, org `sbbh-cloud`, workspace `<name>`.
2. Add `<name>` to `locals.workspaces` in `terraform/tfe-admin/main.tf`, with `auto_apply` and its `env` secrets.
3. Run `just tf::apply tfe-admin`, then push. The workspace runs nothing until a push touches the stack (`queue_all_runs = false`).
4. Run `just docs`.
