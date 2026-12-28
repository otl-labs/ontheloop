# The agent machine account's Write grant (Decision 307 cl.1 and cl.3; never maintain or admin). The persona-verdict
# allowlist admits it by gates.agent_user.id, not by this login. Created by an approved terraform-github-apply.yml
# dispatch naming it in gate_change; GitHub then sends the account an invitation to accept.
resource "github_repository_collaborator" "agent" {
  repository = github_repository.this.name
  username   = "otl-labs-agent"
  permission = "push"
}
