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
    instance_type = app.node.try_get_context("instance_type") or "t3.small"
    db_instance_type = app.node.try_get_context("db_instance_type") or "t4g.micro"
    repo_url = (
        app.node.try_get_context("repo_url")
        or "https://github.com/neerajshetye9/algosphere-platform.git"
    )
    repo_branch = app.node.try_get_context("repo_branch") or "main"
    ssh_cidr = app.node.try_get_context("ssh_cidr") or ""
    use_existing_lab_role = app.node.try_get_context("use_existing_lab_role") or ""
    use_cognito = str(app.node.try_get_context("use_cognito") or "false").lower() == "true"
    retain_data = str(app.node.try_get_context("retain_data") or "false").lower() == "true"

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
        retain_data=retain_data,
        description="AlgoSphere Paper Trading Platform on AWS (EC2, S3, RDS MySQL, Cognito, IAM, CloudWatch)",
    )

    app.synth()


if __name__ == "__main__":
    main()
