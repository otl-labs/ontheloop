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
- Emergency detach: `aws organizations detach-policy` from a role session, after the account check, then a PR to match. Never
  edit a template to match a hand edit.

## Sitting order (PLAN-organization-in-its-own-account)
This root on main is the new, workload-free management account's. The first Organization's root, in PROD's account, stays as
applied at db1aa0ec: rec-7723, rec-7725 and rec-7726 change it from that commit, never from main.
1. Console acts: sign up the account (company root mailbox, root MFA, company payment), create its Organization with all
   features, and create the SecureString `/secret/agent-platform-terraform-organization-tfvars` (alerts_email and
   sit_account_email) in the project region, typed in the console.
2. `sittings/seed.sh`, once, as root with MFA. If CloudShell will not open for root, create the same entities in the IAM
   console from the head's templates. Then set the user's console password and a virtual MFA device.
3. `sittings/preplan.sh`, pre-merge, in the role session: root hygiene, the state bucket's one CLI write, the plan counts and
   every metric filter pattern checked live against tests/fixtures/organization_security_filter_events.json.
4. `sittings/apply.sh`, after merge: applies only a plan whose PLAN_DIGEST, ROOT_TREE and TFVARS_VERSION equal step 3's, then
   reads back. Confirm the SNS subscription, switch role for real, then run `sittings/alarm_proof.sh`.
- Stop rules: any line other than a block's expected ones, a delete or replace in a plan, or a refused verb is STOP and report;
  never widen a grant or attach a managed policy inline.

## Block conventions
- A pasted block only fetches the public repo at a full commit sha into a temporary folder and runs one `sittings/` script.
- Every write in this account, a later plan's included, comes after `require_management_account` (sittings/account_check.sh):
  the typed number is the caller's, the caller manages the Organization, and no PlatformAdmin role exists here.
- Every placeholder is filled by the agent before posting; an unfilled block prints BLOCK_NOT_FILLED and is never worked around.
- A role-session block prints `caller-arn check: ADMIN_CHAIN_OK`, the marker validate_admin_root_premerge_gate reads.
- Never print or commit an account id, e-mail, key or rendered policy.
