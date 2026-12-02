#!/usr/bin/env python3
"""
Local-PC-to-AWS Secure Upstox Token Updater.

Prompts interactively without echoing input (never passed on CLI args or shell history),
stores the encrypted payload in AWS SSM Parameter Store (SecureString), optionally triggers
a controlled credential reload on the running EC2 host via AWS SSM Session/RunCommand or
authenticated Admin API, and verifies feed health without printing the secret.

Prerequisites:
  - AWS CLI credentials configured (`aws configure` or SSO/IAM role) with permissions:
      ssm:PutParameter on arn:aws:ssm:<region>:<account>:parameter/algosphere/prod/upstox-access-token
      ssm:SendCommand on EC2 instance (if using --ec2-instance-id)
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys
import urllib.error
import urllib.request

import boto3


def main() -> int:
    parser = argparse.ArgumentParser(description="Securely update Upstox token in AWS SSM & reload AlgoSphere feed.")
    parser.add_argument("--region", default="ap-south-1", help="AWS region (default: ap-south-1)")
    parser.add_argument(
        "--param-name",
        default="/algosphere/prod/upstox-access-token",
        help="Canonical AWS SSM SecureString parameter path",
    )
    parser.add_argument(
        "--token-type",
        choices=["standard", "analytics"],
        default="standard",
        help="Upstox token category (standard daily vs long-lived analytics read-only token)",
    )
    parser.add_argument("--expires-at", default="", help="Optional ISO timestamp for operator expiry tracking")
    parser.add_argument("--ec2-instance-id", default="", help="Optional EC2 instance ID to trigger SSM reload")
    parser.add_argument("--api-url", default="", help="Optional AlgoSphere base URL (e.g. https://app.example.com)")
    args = parser.parse_args()

    token = getpass.getpass("Enter Upstox Access/Analytics Token (hidden input): ").strip()
    if not token or len(token) < 16:
        print("ERROR: Token must be a non-empty valid credential string.", file=sys.stderr)
        return 1

    payload = json.dumps(
        {
            "access_token": token,
            "token_type": args.token_type,
            "expires_at": args.expires_at.strip(),
        },
        separators=(",", ":"),
    )

    ssm = boto3.client("ssm", region_name=args.region)
    ssm.put_parameter(
        Name=args.param_name,
        Value=payload,
        Type="SecureString",
        Overwrite=True,
    )
    print(f"OK: Stored encrypted SecureString in AWS SSM parameter '{args.param_name}' (region={args.region}).")

    if args.ec2_instance_id:
        resp = ssm.send_command(
            InstanceIds=[args.ec2_instance_id],
            DocumentName="AWS-RunShellScript",
            Parameters={"commands": ["sudo /usr/local/bin/algosphere-set-upstox-token"]},
            Comment="AlgoSphere Upstox credential reload from local CLI",
        )
        cmd_id = resp["Command"]["CommandId"]
        print(f"OK: Triggered controlled reload on EC2 instance {args.ec2_instance_id} (CommandId={cmd_id}).")

    if args.api_url:
        base = args.api_url.rstrip("/")
        health_url = f"{base}/health"
        try:
            with urllib.request.urlopen(health_url, timeout=10) as r:
                print(f"Health probe {health_url} -> HTTP {r.status}")
        except urllib.error.URLError as exc:
            print(f"WARNING: Could not reach {health_url}: {exc}", file=sys.stderr)
            return 2

    print("Done. Token value was never logged or persisted to disk.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
