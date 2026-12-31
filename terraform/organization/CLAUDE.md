# terraform/organization -- directory-scoped rules

Loaded automatically in this directory; `terraform/CLAUDE.md` and the repo-root rules still apply. This root declares the
company AWS Organization (OUs, SCPs, root features) and its management account's admin lane, trail and alarms
(rec-5026, Decision 252 cl.7). `docs/contracts/deploy-paths.yaml` `admin_out_of_band.organization_provisioning` names it.

## Operator lane only (Decision 256 cl.3)
- Never auto-apply, never CI-apply, never run by an agent. No agent environment, key, profile or CI role holds a
  management-account identity. The operator signs in to the management account's console with MFA as the IAM user
  org-admin-operator, switches role to OrganizationAdmin, opens AWS CloudShell in that role and pastes a block an agent
  prepared. An agent plans and reviews; the operator's paste is the direction.
- Announce each sitting in the thread first: the role switch, the apply's policy writes and the seed alarm by design.
- A root-only task in a member account runs as a centralized root session from this account, never with root credentials.
- Emergency detach: `detach_policy.sh`, then a PR to match. Never edit a template to match a hand edit.

## Acts outside Terraform (Decision 252)
The list changes only by operator-approved wording.
- Scripts here, as OrganizationAdmin: `seed.sh`'s user, group and role (as root); the state bucket; a tfvars value; an
  emergency detach; SIT's invitation or its cancellation. rec-5065 adds PROD's.
- Scripts for SIT's move only: in PROD's account, as OrganizationAdmin, moving SIT out of the first Organization's sit OU or
  back; in SIT, making role AccountAdmin (as OrganizationAccountAccessRole, entered once from PROD's account as
  user/platform-breakglass), then, as AccountAdmin, accepting and deleting the old role.
- The operator alone, in the console: sign up, remove or close an account; create an Organization or the tfvars parameter;
  set the user's password and MFA; accept PROD's invitation as user/platform-breakglass.

## Sitting order
This root on main is the new management account's. The first Organization's root, in PROD's account, stays as applied at
db1aa0ec; its next change after SIT's move (rec-7723 or rec-7726) first takes SIT out of its state.
1. `preplan.sh`, pre-merge: root hygiene, plan counts, metric filters checked live.
2. `apply.sh`, after merge: applies only a plan whose PLAN_DIGEST, ROOT_TREE and TFVARS_VERSION equal step 1's.
3. SIT's move: `sit_way_in.sh`, `sit_check.sh`, `sit_release.sh out`, `sit_invite.sh send`, `sit_accept.sh`, steps 1 and 2
   again for the import, then `sit_close_old_way.sh`.
- Stop rules: any line other than a block's expected ones, a delete or replace in a plan, or a refused verb is STOP and report;
  never widen a grant or attach a managed policy inline.

## Block conventions
- A pasted block only fetches the public repo at a full commit sha into a temporary folder and runs one `sittings/` script.
- Every write comes after a check in sittings/account_check.sh that the caller is in the account the script names.
- Every placeholder is filled by the agent before posting; an unfilled block prints BLOCK_NOT_FILLED and is never worked around.
- A role-session block prints `caller-arn check: ADMIN_CHAIN_OK`, the marker validate_admin_root_premerge_gate reads.
- Never print or commit an account id, e-mail, key or rendered policy.
