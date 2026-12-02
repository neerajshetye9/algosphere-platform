#!/usr/bin/env python3
from __future__ import annotations

import os
import aws_cdk as cdk
from algosphere_stack import AlgoSphereStack


def main() -> None:
    app = cdk.App()

    region = app.node.try_get_context("region") or os.getenv("CDK_DEFAULT_REGION") or "ap-south-1"
    account = app.node.try_get_context("account") or os.getenv("CDK_DEFAULT_ACCOUNT")

    env_name = app.node.try_get_context("environment") or os.getenv("ENVIRONMENT") or "production"
    instance_type = app.node.try_get_context("instance_type") or "t3.medium"
    db_instance_type = app.node.try_get_context("db_instance_type") or "t4g.micro"
    repo_url = (
        app.node.try_get_context("repo_url")
        or "https://github.com/neerajshetye9/algosphere-platform.git"
    )
    repo_branch = app.node.try_get_context("repo_branch") or "feat/aws-production-hardening"
    ssh_cidr = app.node.try_get_context("ssh_cidr") or ""
    use_existing_lab_role = app.node.try_get_context("use_existing_lab_role") or ""
    use_cognito = str(app.node.try_get_context("use_cognito") or "true").lower() == "true"
    enable_live_feed = str(app.node.try_get_context("enable_live_feed") or "false").lower() == "true"
    distribution_authorized = str(app.node.try_get_context("distribution_authorized") or "false").lower() == "true"
    market_data_provider = app.node.try_get_context("market_data_provider") or "synthetic"
    historical_s3_prefix = app.node.try_get_context("historical_s3_prefix") or "historical/nifty"
    domain_name = app.node.try_get_context("domain_name") or ""
    # Protect user data and S3 archives by default; pass -c retain_data=false only for ephemeral teardown
    retain_data = str(app.node.try_get_context("retain_data") or "true").lower() == "true"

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
