"""Caller-identity helper for cloud sessions behind the agent proxy.

In a cloud session the agent proxy holds the agent-platform-session key as an AWS network secret and signs every call to
its allowed hosts as that IAM user; the session holds no role. GetCallerIdentity is therefore a plain call from the
profile's own session (its configured region, the proxy-signed STS host) and reports the user.

Rule: no session code calls sts:AssumeRole, GetSessionToken, GetFederationToken or any other API that returns credentials
(Decision 256 cl.1); identity reads go through this helper; exit-code-only liveness probes and account-id reads stay
exempt (tests/test_sts_call_sites.py carries the classed allow-list and the no-minting census).

The CLI never prints the account ID: caller-arn masks it, so output keeps "user/<Name>" for greps.

profile-name prints the resolved profile name for bash callers (AWS_PROFILE, then clouds.aws.profile; an empty line
means the default chain); with --non-admin an admin name is refused.
"""

from __future__ import annotations

import argparse
import functools
import re
import sys
from typing import TYPE_CHECKING

from scripts.aws_profile import AdminProfileRefused, admin_profile_names, resolve_aws_profile
from scripts.ci.redaction_check import mask_account_ids

if TYPE_CHECKING:
    from botocore.config import Config

# Named module-level credential-unavailability classifier (Decision 155/170), mirroring
# scripts.ops_portal.reader_transient.is_reader_unavailable's isinstance-guarded-by-ImportError
# plus message-fallback shape. botocore's credential exception TYPES are not reliably importable
# at classify time (tests/validate/test_scaffold_gates.py stubs sys.modules["boto3"] with a bare
# MagicMock precisely because boto3 -- and transitively botocore -- may be absent there), so the
# isinstance tier degrades to nothing under that condition and the message-pattern tier carries
# the discrimination instead. Deliberately narrow: this classifier decides whether ONE exception
# means "credentials unavailable" -- it must never launder an unrelated bug (a real defect in
# profile resolution or the STS call) into a silent skip.
_CREDENTIAL_UNAVAILABLE_MESSAGE_RE = re.compile(
    r"(token (has )?expired|profile.*(not found|could not be found)|unable to locate credentials|"
    r"no credentials|unauthorized.*sso|token.*retriev|expiredtoken)",
    re.IGNORECASE,
)


@functools.cache
def _identity_config() -> Config:
    from botocore.config import Config  # noqa: PLC0415

    return Config(connect_timeout=5, read_timeout=10, retries={"max_attempts": 2})


def caller_arn(profile: str | None = None) -> str:
    """Return the caller ARN of the profile's own session (default chain when no profile applies)."""
    import boto3  # noqa: PLC0415 -- the full tier's DQ step imports this module where boto3 may be absent

    session = boto3.Session(profile_name=resolve_aws_profile(profile))
    if session.get_credentials() is None:
        raise RuntimeError("no AWS credentials resolved")
    client = session.client("sts", config=_identity_config())
    return client.get_caller_identity()["Arn"]


def probe_credentials() -> None:
    """Exit-code-only liveness: raise unless the resolved profile's credentials answer GetCallerIdentity."""
    import boto3  # noqa: PLC0415

    boto3.Session(profile_name=resolve_aws_profile()).client("sts", region_name="eu-west-2").get_caller_identity()


def is_credentials_unavailable(exc: BaseException) -> bool:
    """True iff `exc` indicates AWS credentials are unavailable (expired/missing SSO token, an
    unresolvable profile, or an STS ExpiredToken response) -- the Decision 57 auto-invoke's own
    stated precondition, never a genuine bug elsewhere in the credential-check path."""
    try:
        import botocore.exceptions as _botocore_exceptions  # noqa: PLC0415

        if isinstance(exc, _botocore_exceptions.ClientError):
            return exc.response.get("Error", {}).get("Code") == "ExpiredToken"
        credential_types = (
            _botocore_exceptions.NoCredentialsError,
            _botocore_exceptions.ProfileNotFound,
            _botocore_exceptions.UnauthorizedSSOTokenError,
            _botocore_exceptions.TokenRetrievalError,
        )
        if isinstance(exc, credential_types):
            return True
    except ImportError:
        pass
    return bool(_CREDENTIAL_UNAVAILABLE_MESSAGE_RE.search(str(exc)))


def profile_name(non_admin: bool = False) -> str:
    """Return the resolved profile name, or "" for the default chain; non_admin refuses an admin name."""
    name = resolve_aws_profile() or ""
    # A shell capture drops trailing newlines, so compare the name as the caller will receive it.
    if non_admin and name.strip() in admin_profile_names():
        raise AdminProfileRefused("the resolved profile is an admin profile")
    return name


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scripts.aws_identity")
    sub = parser.add_subparsers(dest="command", required=True)
    arn_parser = sub.add_parser("caller-arn", help="print the caller ARN with the account ID masked")
    arn_parser.add_argument("--profile", default=None)
    name_parser = sub.add_parser("profile-name", help="print the resolved profile name (empty: default chain)")
    name_parser.add_argument("--non-admin", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "profile-name":
        try:
            print(profile_name(args.non_admin))
        except Exception as exc:
            print(f"profile-name failed: {type(exc).__name__}", file=sys.stderr)
            return 1
        return 0
    try:
        print(mask_account_ids(caller_arn(args.profile)))
    except Exception as exc:
        detail = type(exc).__name__
        if isinstance(response := getattr(exc, "response", None), dict):
            detail = f"{detail} {response.get('Error', {}).get('Code', '')}".strip()
        print(f"caller-arn failed: {detail}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
