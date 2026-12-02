#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import aws_cdk as cdk
from algosphere_stack import AlgoSphereStack


def _load_file_context() -> dict:
    cfg_path = os.path.join(os.path.dirname(__file__), "cdk.json")
    if os.path.exists(cfg_path):
        with open(cfg_path, "r", encoding="utf-8") as fh:
            return json.load(fh).get("context", {}) or {}
    return {}


def main() -> None:
    app = cdk.App()
    file_ctx = _load_file_context()

    def ctx(key: str, default: str = "") -> str:
        val = app.node.try_get_context(key)
        if val is not None:
            return str(val)
        file_val = file_ctx.get(key)
        return str(file_val) if file_val is not None else default

    region = ctx("region") or os.getenv("CDK_DEFAULT_REGION") or "ap-south-1"
    account = ctx("account") or os.getenv("CDK_DEFAULT_ACCOUNT") or None

    env_name = ctx("environment") or os.getenv("ENVIRONMENT") or "production"
    instance_type = ctx("instance_type", "m7i-flex.large")
    db_instance_type = ctx("db_instance_type", "t4g.micro")
    repo_url = ctx("repo_url", "https://github.com/neerajshetye9/algosphere-platform.git")
    repo_branch = ctx("repo_branch", "feat/aws-production-hardening")
    ssh_cidr = ctx("ssh_cidr", "")
    use_existing_lab_role = ctx("use_existing_lab_role", "")
    use_cognito = ctx("use_cognito", "true").lower() == "true"
    enable_live_feed = ctx("enable_live_feed", "false").lower() == "true"
    distribution_authorized = ctx("distribution_authorized", "false").lower() == "true"
    market_data_provider = ctx("market_data_provider", "synthetic")
    historical_s3_prefix = ctx("historical_s3_prefix", "historical/nifty")
    domain_name = ctx("domain_name", "")
    # Protect user data and S3 archives by default; pass -c retain_data=false only for ephemeral teardown
    retain_data = ctx("retain_data", "true").lower() == "true"

    cdk_env = cdk.Environment(account=account, region=region) if account else cdk.Environment(region=region)

    AlgoSphereStack(
        app,
        "AlgoSphereStack",
        env=cdk_env,
        env_name=env_name,
        instance_type_str=instance_type,
        db_instance_type_str=db_instance_type,
        repo_url=repo_url,
        repo_branch=repo_branch,
        ssh_cidr=ssh_cidr,
        use_existing_lab_role=use_existing_lab_role,
        use_cognito=use_cognito,
        enable_live_feed=enable_live_feed,
        distribution_authorized=distribution_authorized,
        market_data_provider=market_data_provider,
        historical_s3_prefix=historical_s3_prefix,
        domain_name=domain_name,
        retain_data=retain_data,
        description="AlgoSphere Paper Trading Platform on AWS (EC2, S3, RDS MySQL, Cognito, IAM, CloudWatch)",
    )

    app.synth()


if __name__ == "__main__":
    main()
