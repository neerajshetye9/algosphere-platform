import os
import sys

import pytest

cdk_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if cdk_dir not in sys.path:
    sys.path.insert(0, cdk_dir)

aws_cdk = pytest.importorskip("aws_cdk")
from aws_cdk import assertions  # noqa: E402
from algosphere_stack import AlgoSphereStack  # noqa: E402


def _synth_template(**kwargs):
    app = aws_cdk.App()
    stack = AlgoSphereStack(
        app,
        "TestAlgoSphereStack",
        env=aws_cdk.Environment(account="123456789012", region="ap-south-1"),
        **kwargs,
    )
    return assertions.Template.from_stack(stack)


def test_cdk_stack_creates_all_six_services_without_nat_gateway():
    template = _synth_template()

    # 1. VPC & EC2 (cost-safe: 0 NAT Gateways, gp3 encrypted storage, EIP, IMDSv2 LaunchTemplate)
    template.resource_count_is("AWS::EC2::NatGateway", 0)
    template.has_resource_properties(
        "AWS::EC2::Instance",
        {
            "InstanceType": "t3.small",
        },
    )
    template.has_resource_properties(
        "AWS::EC2::LaunchTemplate",
        {
            "LaunchTemplateData": {
                "MetadataOptions": {"HttpTokens": "required"},
            }
        },
    )
    template.resource_count_is("AWS::EC2::EIP", 1)

    # 2. S3 (AES256, versioning, public access blocked)
    template.has_resource_properties(
        "AWS::S3::Bucket",
        {
            "VersioningConfiguration": {"Status": "Enabled"},
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "BlockPublicPolicy": True,
                "IgnorePublicAcls": True,
                "RestrictPublicBuckets": True,
            },
        },
    )

    # 3. RDS MySQL (Single-AZ MySQL 8.0, gp3, isolated subnets)
    template.has_resource_properties(
        "AWS::RDS::DBInstance",
        {
            "Engine": "mysql",
            "DBInstanceClass": "db.t4g.micro",
            "DBName": "algosphere",
            "PubliclyAccessible": False,
            "MultiAZ": False,
            "StorageEncrypted": True,
        },
    )
    template.resource_count_is("AWS::SecretsManager::Secret", 1)

    # 4. Cognito UserPool + Client
    template.has_resource_properties(
        "AWS::Cognito::UserPool",
        {
            "UserPoolName": "algosphere-users",
            "UsernameAttributes": ["email"],
        },
    )
    template.has_resource_properties(
        "AWS::Cognito::UserPoolClient",
        {
            "ClientName": "algosphere-web-client",
            "GenerateSecret": False,
        },
    )

    # 5. IAM EC2 Role + InstanceProfile
    template.has_resource_properties(
        "AWS::IAM::Role",
        {
            "AssumeRolePolicyDocument": {
                "Statement": assertions.Match.array_with(
                    [
                        assertions.Match.object_like(
                            {
                                "Action": "sts:AssumeRole",
                                "Principal": {"Service": "ec2.amazonaws.com"},
                            }
                        )
                    ]
                )
            }
        },
    )

    # 6. CloudWatch Log Groups, Alarms & Dashboard
    template.has_resource_properties(
        "AWS::Logs::LogGroup",
        {"LogGroupName": "/algosphere/backend", "RetentionInDays": 30},
    )
    template.has_resource_properties(
        "AWS::Logs::LogGroup",
        {"LogGroupName": "/algosphere/frontend", "RetentionInDays": 30},
    )
    template.has_resource_properties(
        "AWS::Logs::LogGroup",
        {"LogGroupName": "/algosphere/nginx", "RetentionInDays": 30},
    )
    template.resource_count_is("AWS::CloudWatch::Alarm", 4)
    template.resource_count_is("AWS::CloudWatch::Dashboard", 1)


def test_cdk_stack_supports_existing_lab_role():
    template = _synth_template(use_existing_lab_role="LabRole")
    template.has_resource_properties(
        "AWS::IAM::InstanceProfile",
        {"Roles": ["LabRole"]},
    )
