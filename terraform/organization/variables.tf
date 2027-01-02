variable "aws_region" {
  description = "The one project region (config/aws-region)."
  type        = string
  default     = "eu-west-2"
}

variable "organization_id" {
  description = "Id of the Organization the operator created in this account; the sitting scripts read it live."
  type        = string
}

variable "sit_account_id" {
  description = "Id of the SIT account while it is a member; the sitting scripts read it live, and empty means not a member."
  type        = string
  default     = ""
}

variable "alerts_email" {
  description = "Company alerts address; read from the tfvars SecureString the CloudShell blocks fetch."
  type        = string
  sensitive   = true
}

variable "sit_account_email" {
  description = "Root e-mail of the SIT member account; ForceNew, so it is written once to the tfvars SecureString in lowercase."
  type        = string
  sensitive   = true

  validation {
    condition     = var.sit_account_email == lower(var.sit_account_email)
    error_message = "sit_account_email must be lowercase: a case mismatch with AWS's stored value would plan a replace."
  }
}

variable "monthly_budget_usd" {
  description = "Monthly budget in US dollars for every account together; read from the tfvars SecureString, never committed."
  type        = number
  sensitive   = true

  validation {
    condition     = var.monthly_budget_usd > 0
    error_message = "monthly_budget_usd must be above zero."
  }
}
