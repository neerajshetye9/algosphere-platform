from __future__ import annotations

import os
from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    aws_cloudwatch as cloudwatch,
    aws_cognito as cognito,
    aws_ec2 as ec2,
    aws_iam as iam,
    aws_logs as logs,
    aws_rds as rds,
    aws_s3 as s3,
    aws_secretsmanager as secretsmanager,
)
from constructs import Construct


class AlgoSphereStack(Stack):
    """
    Production/Demo AWS deployment stack for AlgoSphere using 6 core services:
      1. EC2 (Amazon Linux 2023 + Docker Compose + Nginx reverse proxy + Elastic IP)
      2. S3 (Encrypted, versioned historical market data bucket)
      3. RDS MySQL (Single-AZ db.t4g.micro in isolated subnets + Secrets Manager)
      4. Cognito (User Pool + SPA App Client)
      5. IAM (Least-privilege EC2 Instance Role + SSM Session Manager support)
      6. CloudWatch (Log groups, retention, metrics, alarms, and operations dashboard)
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        env_name: str = "production",
        instance_type_str: str = "m7i-flex.large",
        db_instance_type_str: str = "t4g.micro",
        repo_url: str = "https://github.com/neerajshetye9/algosphere-platform.git",
        repo_branch: str = "feat/aws-production-hardening",
        ssh_cidr: str = "",
        use_existing_lab_role: str = "",
        use_cognito: bool = True,
        enable_live_feed: bool = False,
        distribution_authorized: bool = False,
        market_data_provider: str = "synthetic",
        historical_s3_prefix: str = "historical/nifty",
        domain_name: str = "",
        retain_data: bool = True,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        removal_policy = RemovalPolicy.RETAIN if retain_data else RemovalPolicy.DESTROY

        # ------------------------------------------------------------------
        # Networking: VPC with nat_gateways=0 (avoids ~$41-$82/mo NAT Gateway cost)
        # EC2 sits in PUBLIC subnet with Security Group; RDS sits in PRIVATE_ISOLATED.
        # ------------------------------------------------------------------
        vpc = ec2.Vpc(
            self,
            "AlgoSphereVpc",
            max_azs=2,
            nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="PublicWeb",
                    subnet_type=ec2.SubnetType.PUBLIC,
                    cidr_mask=24,
                ),
                ec2.SubnetConfiguration(
                    name="PrivateDatabase",
                    subnet_type=ec2.SubnetType.PRIVATE_ISOLATED,
                    cidr_mask=24,
                ),
            ],
        )

        # Security Group 1: EC2 Web + API + WebSocket (via Nginx HTTP/HTTPS)
        ec2_sg = ec2.SecurityGroup(
            self,
            "Ec2WebSecurityGroup",
            vpc=vpc,
            description="Allow HTTP/HTTPS ingress to AlgoSphere Nginx reverse proxy (and optional SSH)",
            allow_all_outbound=True,
        )
        ec2_sg.add_ingress_rule(ec2.Peer.any_ipv4(), ec2.Port.tcp(80), "HTTP web and WebSocket traffic")
        ec2_sg.add_ingress_rule(ec2.Peer.any_ipv4(), ec2.Port.tcp(443), "HTTPS traffic")
        if ssh_cidr.strip():
            ec2_sg.add_ingress_rule(ec2.Peer.ipv4(ssh_cidr.strip()), ec2.Port.tcp(22), "Restricted SSH access")

        # Security Group 2: RDS MySQL accessible ONLY from EC2 Security Group on port 3306
        db_sg = ec2.SecurityGroup(
            self,
            "RdsMySqlSecurityGroup",
            vpc=vpc,
            description="Allow MySQL port 3306 strictly from AlgoSphere EC2 host",
            allow_all_outbound=False,
        )
        db_sg.add_ingress_rule(ec2_sg, ec2.Port.tcp(3306), "MySQL access from EC2 backend")

        # ------------------------------------------------------------------
        # Service 2: Amazon S3 (Encrypted, versioned historical market data)
        # ------------------------------------------------------------------
        market_data_bucket = s3.Bucket(
            self,
            "MarketDataBucket",
            bucket_name=f"algosphere-market-data-{self.account}-{self.region}",
            encryption=s3.BucketEncryption.S3_MANAGED,
            versioned=True,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            lifecycle_rules=[
                s3.LifecycleRule(
                    id="ExpireOldParquetVersions",
                    enabled=True,
                    noncurrent_version_expiration=Duration.days(30),
                )
            ],
            removal_policy=removal_policy,
            auto_delete_objects=not retain_data,
        )

        # ------------------------------------------------------------------
        # Service 3: Amazon RDS MySQL + Secrets Manager Credentials
        # ------------------------------------------------------------------
        db_secret = secretsmanager.Secret(
            self,
            "DatabaseCredentialsSecret",
            secret_name="algosphere/database/credentials",
            description="RDS MySQL master credentials for AlgoSphere backend",
            generate_secret_string=secretsmanager.SecretStringGenerator(
                secret_string_template='{"username": "admin"}',
                generate_string_key="password",
                password_length=20,
                exclude_punctuation=True,
            ),
            removal_policy=removal_policy,
        )

        # Persistent application signing secrets (never regenerated on EC2 replacement)
        app_secrets = secretsmanager.Secret(
            self,
            "AppSigningSecrets",
            secret_name="algosphere/prod/app-secrets",
            description="Persistent JWT SECRET_KEY and INTERNAL_INGESTION_SECRET for AlgoSphere",
            generate_secret_string=secretsmanager.SecretStringGenerator(
                secret_string_template="{}",
                generate_string_key="SECRET_KEY",
                password_length=64,
                exclude_punctuation=True,
            ),
            removal_policy=removal_policy,
        )

        internal_ingestion_secret = secretsmanager.Secret(
            self,
            "InternalIngestionSecret",
            secret_name="algosphere/prod/internal-ingestion-secret",
            description="Persistent internal ingestion worker HMAC/bearer token",
            generate_secret_string=secretsmanager.SecretStringGenerator(
                password_length=64,
                exclude_punctuation=True,
            ),
            removal_policy=removal_policy,
        )

        db_instance = rds.DatabaseInstance(
            self,
            "AlgoSphereMySqlDb",
            database_name="algosphere",
            engine=rds.DatabaseInstanceEngine.mysql(version=rds.MysqlEngineVersion.VER_8_0),
            instance_type=ec2.InstanceType(db_instance_type_str),
            credentials=rds.Credentials.from_secret(db_secret),
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            security_groups=[db_sg],
            allocated_storage=20,
            max_allocated_storage=50,
            storage_type=rds.StorageType.GP3,
            storage_encrypted=True,
            multi_az=False,
            publicly_accessible=False,
            backup_retention=Duration.days(1),
            deletion_protection=retain_data,
            removal_policy=RemovalPolicy.SNAPSHOT if retain_data else RemovalPolicy.DESTROY,
        )

        # ------------------------------------------------------------------
        # Service 4: Amazon Cognito (User Pool + App Client)
        # ------------------------------------------------------------------
        user_pool = cognito.UserPool(
            self,
            "AlgoSphereUserPool",
            user_pool_name="algosphere-users",
            self_sign_up_enabled=True,
            sign_in_aliases=cognito.SignInAliases(email=True),
            auto_verify=cognito.AutoVerifiedAttrs(email=True),
            standard_attributes=cognito.StandardAttributes(
                email=cognito.StandardAttribute(required=True, mutable=True),
                fullname=cognito.StandardAttribute(required=False, mutable=True),
            ),
            password_policy=cognito.PasswordPolicy(
                min_length=8,
                require_lowercase=True,
                require_uppercase=True,
                require_digits=True,
                require_symbols=False,
            ),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
            removal_policy=removal_policy,
        )

        app_client = user_pool.add_client(
            "AlgoSphereWebClient",
            user_pool_client_name="algosphere-web-client",
            generate_secret=False,
            auth_flows=cognito.AuthFlow(
                user_password=True,
                user_srp=True,
            ),
            prevent_user_existence_errors=True,
        )

        # ------------------------------------------------------------------
        # Service 6 (Part A): CloudWatch Log Groups & Retention
        # ------------------------------------------------------------------
        backend_log_group = logs.LogGroup(
            self,
            "BackendLogGroup",
            log_group_name="/algosphere/backend",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=removal_policy,
        )
        frontend_log_group = logs.LogGroup(
            self,
            "FrontendLogGroup",
            log_group_name="/algosphere/frontend",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=removal_policy,
        )
        nginx_log_group = logs.LogGroup(
            self,
            "NginxLogGroup",
            log_group_name="/algosphere/nginx",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=removal_policy,
        )

        # ------------------------------------------------------------------
        # Service 5: IAM EC2 Instance Role (Least-Privilege Policies)
        # ------------------------------------------------------------------
        if use_existing_lab_role.strip():
            ec2_role = iam.Role.from_role_name(
                self,
                "ExistingLabRole",
                use_existing_lab_role.strip(),
                mutable=False,
            )
        else:
            ec2_role = iam.Role(
                self,
                "Ec2BackendInstanceRole",
                role_name=f"algosphere-ec2-role-{self.region}",
                assumed_by=iam.ServicePrincipal("ec2.amazonaws.com"),
                description="Least-privilege role for AlgoSphere EC2 Docker host (S3, Secrets Manager, CloudWatch, SSM)",
                managed_policies=[
                    iam.ManagedPolicy.from_aws_managed_policy_name("AmazonSSMManagedInstanceCore"),
                ],
            )
            market_data_bucket.grant_read_write(ec2_role)
            db_secret.grant_read(ec2_role)
            app_secrets.grant_read(ec2_role)
            internal_ingestion_secret.grant_read(ec2_role)
            backend_log_group.grant_write(ec2_role)
            frontend_log_group.grant_write(ec2_role)
            nginx_log_group.grant_write(ec2_role)

            ec2_role.add_to_policy(
                iam.PolicyStatement(
                    sid="AllowCloudWatchAgentAndDockerAwsLogs",
                    actions=[
                        "logs:CreateLogGroup",
                        "logs:CreateLogStream",
                        "logs:DescribeLogStreams",
                        "logs:PutLogEvents",
                    ],
                    resources=[
                        f"arn:aws:logs:{self.region}:{self.account}:log-group:/algosphere/*",
                        f"arn:aws:logs:{self.region}:{self.account}:log-group:/algosphere/*:*",
                    ],
                )
            )
            ec2_role.add_to_policy(
                iam.PolicyStatement(
                    sid="AllowCustomNamespaceMetrics",
                    actions=["cloudwatch:PutMetricData"],
                    resources=["*"],
                    conditions={"StringEquals": {"cloudwatch:namespace": "AlgoSphere"}},
                )
            )
            ec2_role.add_to_policy(
                iam.PolicyStatement(
                    sid="AllowReadOptionalAppRuntimeParameters",
                    actions=["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"],
                    resources=[f"arn:aws:ssm:{self.region}:{self.account}:parameter/algosphere/*"],
                )
            )

        # ------------------------------------------------------------------
        # Service 1: EC2 Instance + EBS gp3 + Nginx + Docker Compose Bootstrap
        # ------------------------------------------------------------------
        user_data = ec2.UserData.for_linux()
        user_data.add_commands(
            "set -euxo pipefail",
            "exec > >(tee /var/log/algosphere-bootstrap.log | logger -t algosphere-init -s 2>/dev/console) 2>&1",
            "",
            "# 1. Create 2 GiB swap so Next.js Docker builds and Polars never OOM on t3.small",
            "if [ ! -f /swapfile ]; then",
            "  dd if=/dev/zero of=/swapfile bs=128M count=16",
            "  chmod 600 /swapfile",
            "  mkswap /swapfile",
            "  swapon /swapfile",
            "  echo '/swapfile swap swap defaults 0 0' >> /etc/fstab",
            "fi",
            "",
            "# 2. Install Docker, Docker Compose v2, Git, Nginx, jq, AWS CLI, CloudWatch Agent",
            "dnf update -y",
            "dnf install -y docker git jq nginx amazon-cloudwatch-agent awscli openssl",
            "systemctl enable --now docker",
            "ARCH=$(uname -m)",
            "case \"$ARCH\" in x86_64) BARCH=amd64 ;; aarch64) BARCH=arm64 ;; *) BARCH=$ARCH ;; esac",
            "mkdir -p /usr/local/lib/docker/cli-plugins",
            "curl -fsSL \"https://github.com/docker/compose/releases/latest/download/docker-compose-linux-${ARCH}\" -o /usr/local/lib/docker/cli-plugins/docker-compose",
            "BUILDX_VER=$(curl -fsSL https://api.github.com/repos/docker/buildx/releases/latest | jq -r .tag_name)",
            "curl -fsSL \"https://github.com/docker/buildx/releases/download/${BUILDX_VER}/buildx-${BUILDX_VER}.linux-${BARCH}\" -o /usr/local/lib/docker/cli-plugins/docker-buildx",
            "chmod +x /usr/local/lib/docker/cli-plugins/docker-compose /usr/local/lib/docker/cli-plugins/docker-buildx",
            "",
            "# 3. Configure Nginx reverse proxy for Next.js (:3000), FastAPI (:8000), and WebSockets (/ws/)",
            "cat << 'NGINX_EOF' > /etc/nginx/conf.d/algosphere.conf",
            "server {",
            "    listen 80 default_server;",
            "    listen [::]:80 default_server;",
            "    server_name _;",
            "    client_max_body_size 25m;",
            "",
            "    location /api/ {",
            "        proxy_pass http://127.0.0.1:8000/api/;",
            "        proxy_http_version 1.1;",
            "        proxy_set_header Host $host;",
            "        proxy_set_header X-Real-IP $remote_addr;",
            "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
            "        proxy_set_header X-Forwarded-Proto $scheme;",
            "    }",
            "",
            "    location /ws/ {",
            "        proxy_pass http://127.0.0.1:8000/ws/;",
            "        proxy_http_version 1.1;",
            "        proxy_set_header Upgrade $http_upgrade;",
            '        proxy_set_header Connection "upgrade";',
            "        proxy_set_header Host $host;",
            "        proxy_read_timeout 3600s;",
            "        proxy_send_timeout 3600s;",
            "    }",
            "",
            "    location /health {",
            "        proxy_pass http://127.0.0.1:8000/health;",
            "        proxy_set_header Host $host;",
            "    }",
            "",
            "    location / {",
            "        proxy_pass http://127.0.0.1:3000/;",
            "        proxy_http_version 1.1;",
            "        proxy_set_header Host $host;",
            "        proxy_set_header Upgrade $http_upgrade;",
            '        proxy_set_header Connection "upgrade";',
            "        proxy_set_header X-Real-IP $remote_addr;",
            "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
            "        proxy_set_header X-Forwarded-Proto $scheme;",
            "    }",
            "}",
            "NGINX_EOF",
            "rm -f /etc/nginx/conf.d/default.conf || true",
            "nginx -t",
            "systemctl enable --now nginx",
            "",
            "# 4. Configure CloudWatch Agent for host memory/disk metrics + Nginx logs",
            "cat << 'CW_EOF' > /opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json",
            "{",
            '  "metrics": {',
            '    "namespace": "AlgoSphere",',
            '    "metrics_collected": {',
            '      "mem": { "measurement": ["mem_used_percent"], "metrics_collection_interval": 60 },',
            '      "disk": { "measurement": ["used_percent"], "resources": ["/"], "metrics_collection_interval": 60 }',
            "    }",
            "  },",
            '  "logs": {',
            '    "logs_collected": {',
            '      "files": {',
            '        "collect_list": [',
            "          {",
            '            "file_path": "/var/log/nginx/access.log",',
            f'            "log_group_name": "{nginx_log_group.log_group_name}",',
            '            "log_stream_name": "nginx-access"',
            "          },",
            "          {",
            '            "file_path": "/var/log/nginx/error.log",',
            f'            "log_group_name": "{nginx_log_group.log_group_name}",',
            '            "log_stream_name": "nginx-error"',
            "          }",
            "        ]",
            "      }",
            "    }",
            "  }",
            "}",
            "CW_EOF",
            "/opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl -a fetch-config -m ec2 -s -c file:/opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json",
            "",
            "# 5. Clone AlgoSphere application repository",
            f"REPO_URL=\"{repo_url}\"",
            f"REPO_BRANCH=\"{repo_branch}\"",
            "if [ ! -d /opt/algosphere/.git ]; then",
            "  git clone --branch \"$REPO_BRANCH\" --depth 1 \"$REPO_URL\" /opt/algosphere",
            "else",
            "  git -C /opt/algosphere fetch origin && git -C /opt/algosphere checkout \"$REPO_BRANCH\" && git -C /opt/algosphere pull",
            "fi",
            "mkdir -p /opt/algosphere/backend_data/upstox_historical /opt/algosphere/backend_data/instruments",
            "",
            "# 6. Resolve persistent DB + app signing secrets from Secrets Manager (never regenerated on EC2 replacement)",
            f"AWS_REGION=\"{self.region}\"",
            f"DB_SECRET_JSON=$(aws secretsmanager get-secret-value --region \"$AWS_REGION\" --secret-id \"{db_secret.secret_arn}\" --query SecretString --output text)",
            "DB_USER=$(echo \"$DB_SECRET_JSON\" | jq -r '.username')",
            "DB_PASS=$(echo \"$DB_SECRET_JSON\" | jq -r '.password')",
            f"DB_HOST=\"{db_instance.db_instance_endpoint_address}\"",
            "DATABASE_URL=\"mysql+pymysql://${DB_USER}:${DB_PASS}@${DB_HOST}:3306/algosphere\"",
            "",
            f"SECRET_KEY=$(aws secretsmanager get-secret-value --region \"$AWS_REGION\" --secret-id \"{app_secrets.secret_arn}\" --query SecretString --output text | jq -r '.SECRET_KEY')",
            f"INTERNAL_SECRET=$(aws secretsmanager get-secret-value --region \"$AWS_REGION\" --secret-id \"{internal_ingestion_secret.secret_arn}\" --query SecretString --output text)",
            "UPSTOX_TOKEN=$(aws ssm get-parameter --region \"$AWS_REGION\" --name /algosphere/prod/upstox-access-token --with-decryption --query Parameter.Value --output text 2>/dev/null || echo '')",
            "UPSTOX_ACCESS_VAL=\"\"",
            "UPSTOX_TYPE_VAL=\"standard\"",
            "if echo \"$UPSTOX_TOKEN\" | jq -e . >/dev/null 2>&1; then",
            "  UPSTOX_ACCESS_VAL=$(echo \"$UPSTOX_TOKEN\" | jq -r '.access_token // empty')",
            "  UPSTOX_TYPE_VAL=$(echo \"$UPSTOX_TOKEN\" | jq -r '.token_type // \"standard\"')",
            "else",
            "  UPSTOX_ACCESS_VAL=\"$UPSTOX_TOKEN\"",
            "fi",
            "",
            "# Wait until MySQL endpoint accepts connections before starting backend",
            "for i in $(seq 1 30); do",
            "  if (echo >/dev/tcp/\"$DB_HOST\"/3306) >/dev/null 2>&1; then break; fi",
            "  echo \"Waiting for RDS MySQL ($DB_HOST:3306)... ($i/30)\"",
            "  sleep 10",
            "done",
            "",
            "# 7. Write production .env (never checked into git; historical dataset sync runs separately via CLI)",
            "IMDS_TOKEN=$(curl -s -X PUT 'http://169.254.169.254/latest/api/token' -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' || true)",
            "PUBLIC_IP=$(curl -s -H \"X-aws-ec2-metadata-token: $IMDS_TOKEN\" http://169.254.169.254/latest/meta-data/public-ipv4 || echo '127.0.0.1')",
            f"HIST_ROOT=\"s3://{market_data_bucket.bucket_name}/{historical_s3_prefix.strip('/')}\"" if historical_s3_prefix.strip() else "HIST_ROOT=\"\"",
            f"DOMAIN_ORIGIN=\"https://{domain_name.strip()}\"" if domain_name.strip() else "DOMAIN_ORIGIN=\"http://${PUBLIC_IP}\"",
            "cat << ENV_EOF > /opt/algosphere/.env",
            f"ENVIRONMENT={env_name}",
            "LOG_LEVEL=INFO",
            "AUTO_RUN_CREATE_ALL=false",
            "RUN_MIGRATIONS=true",
            "UVICORN_WORKERS=2",
            "AWS_LOAD_RUNTIME_SECRETS=true",
            f"AWS_SECRETS_APP_CONFIG_ID={app_secrets.secret_name}",
            "AWS_SSM_UPSTOX_TOKEN_PARAM=/algosphere/prod/upstox-access-token",
            "SECRET_KEY=${SECRET_KEY}",
            "INTERNAL_INGESTION_SECRET=${INTERNAL_SECRET}",
            "DATABASE_URL=${DATABASE_URL}",
            "STORAGE_BACKEND=s3",
            f"S3_DATASET_PREFIX={historical_s3_prefix.strip('/')}",
            "HISTORICAL_DATA_ROOT=${HIST_ROOT}",
            f"AWS_REGION={self.region}",
            f"S3_MARKET_DATA_BUCKET={market_data_bucket.bucket_name}",
            f"COGNITO_USER_POOL_ID={user_pool.user_pool_id}",
            f"COGNITO_APP_CLIENT_ID={app_client.user_pool_client_id}",
            f"COGNITO_REGION={self.region}",
            f"USE_COGNITO={'true' if use_cognito else 'false'}",
            f"MARKET_DATA_DISTRIBUTION_AUTHORIZED={'true' if distribution_authorized else 'false'}",
            f"MARKET_DATA_PROVIDER={market_data_provider}",
            "UPSTOX_ACCESS_TOKEN=${UPSTOX_ACCESS_VAL}",
            "UPSTOX_TOKEN_TYPE=${UPSTOX_TYPE_VAL}",
            f"UPSTOX_LIVE_FEED_ENABLED={'true' if enable_live_feed else 'false'}",
            "UPSTOX_MARKET_DATA_MODE=ltpc",
            "NEXT_PUBLIC_API_URL=/api/v1",
            "NEXT_PUBLIC_WS_URL=/ws/market",
            f"CW_BACKEND_LOG_GROUP={backend_log_group.log_group_name}",
            f"CW_FRONTEND_LOG_GROUP={frontend_log_group.log_group_name}",
            "CORS_ORIGINS=[\"${DOMAIN_ORIGIN}\",\"http://${PUBLIC_IP}\",\"https://${PUBLIC_IP}\"]",
            "ENV_EOF",
            "chmod 600 /opt/algosphere/.env",
            "",
            "# 8. Helper command to rotate Upstox token from SSM & reload backend without regenerating app secrets",
            "cat << 'ROTATE_EOF' > /usr/local/bin/algosphere-set-upstox-token",
            "#!/usr/bin/env bash",
            "set -euo pipefail",
            "RAW_PARAM=\"${1:-}\"",
            "if [ -z \"$RAW_PARAM\" ]; then",
            "  RAW_PARAM=$(aws ssm get-parameter --region " + self.region + " --name /algosphere/prod/upstox-access-token --with-decryption --query Parameter.Value --output text)",
            "fi",
            "if echo \"$RAW_PARAM\" | jq -e . >/dev/null 2>&1; then",
            "  NEW_TOKEN=$(echo \"$RAW_PARAM\" | jq -r '.access_token')",
            "  NEW_TYPE=$(echo \"$RAW_PARAM\" | jq -r '.token_type // \"standard\"')",
            "else",
            "  NEW_TOKEN=\"$RAW_PARAM\"",
            "  NEW_TYPE=\"standard\"",
            "fi",
            "sed -i \"s|^UPSTOX_ACCESS_TOKEN=.*|UPSTOX_ACCESS_TOKEN=${NEW_TOKEN}|\" /opt/algosphere/.env",
            "sed -i \"s|^UPSTOX_TOKEN_TYPE=.*|UPSTOX_TOKEN_TYPE=${NEW_TYPE}|\" /opt/algosphere/.env",
            "cd /opt/algosphere && docker compose -f docker-compose.yml -f docker-compose.aws.yml up -d backend",
            "ROTATE_EOF",
            "chmod +x /usr/local/bin/algosphere-set-upstox-token",
            "",
            "# 9. Launch Redis + FastAPI Backend (with Alembic upgrade + 2 workers) + Next.js Frontend containers",
            "cd /opt/algosphere",
            "docker compose -f docker-compose.yml -f docker-compose.aws.yml up -d --build",
        )

        ec2_instance = ec2.Instance(
            self,
            "AlgoSphereEc2Host",
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
            instance_type=ec2.InstanceType(instance_type_str),
            machine_image=ec2.MachineImage.latest_amazon_linux2023(),
            security_group=ec2_sg,
            role=ec2_role,
            user_data=user_data,
            require_imdsv2=True,
            block_devices=[
                ec2.BlockDevice(
                    device_name="/dev/xvda",
                    volume=ec2.BlockDeviceVolume.ebs(
                        volume_size=25,
                        volume_type=ec2.EbsDeviceVolumeType.GP3,
                        encrypted=True,
                        delete_on_termination=True,
                    ),
                )
            ],
        )
        ec2_instance.node.add_dependency(db_instance)

        eip = ec2.CfnEIP(
            self,
            "AlgoSphereElasticIp",
            domain="vpc",
            instance_id=ec2_instance.instance_id,
        )

        # ------------------------------------------------------------------
        # Service 6 (Part B): CloudWatch Alarms & Operations Dashboard
        # ------------------------------------------------------------------
        ec2_high_cpu_alarm = cloudwatch.Alarm(
            self,
            "Ec2HighCpuAlarm",
            alarm_name="algosphere-ec2-high-cpu",
            alarm_description="AlgoSphere EC2 CPU utilization exceeded 80% for 10 minutes",
            metric=cloudwatch.Metric(
                namespace="AWS/EC2",
                metric_name="CPUUtilization",
                dimensions_map={"InstanceId": ec2_instance.instance_id},
                period=Duration.minutes(5),
                statistic="Average",
            ),
            threshold=80,
            evaluation_periods=2,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        )

        ec2_status_alarm = cloudwatch.Alarm(
            self,
            "Ec2StatusCheckAlarm",
            alarm_name="algosphere-ec2-status-check-failed",
            alarm_description="AlgoSphere EC2 instance or system status check failed",
            metric=cloudwatch.Metric(
                namespace="AWS/EC2",
                metric_name="StatusCheckFailed",
                dimensions_map={"InstanceId": ec2_instance.instance_id},
                period=Duration.minutes(1),
                statistic="Maximum",
            ),
            threshold=1,
            evaluation_periods=2,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        )

        rds_high_cpu_alarm = cloudwatch.Alarm(
            self,
            "RdsHighCpuAlarm",
            alarm_name="algosphere-rds-high-cpu",
            alarm_description="AlgoSphere RDS MySQL CPU utilization exceeded 80%",
            metric=db_instance.metric_cpu_utilization(period=Duration.minutes(5)),
            threshold=80,
            evaluation_periods=2,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        )

        rds_low_storage_alarm = cloudwatch.Alarm(
            self,
            "RdsLowStorageAlarm",
            alarm_name="algosphere-rds-low-free-storage",
            alarm_description="AlgoSphere RDS MySQL free storage below 2 GiB",
            metric=db_instance.metric_free_storage_space(period=Duration.minutes(5)),
            threshold=2 * 1024 * 1024 * 1024,
            evaluation_periods=2,
            comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
        )

        dashboard = cloudwatch.Dashboard(
            self,
            "AlgoSphereOpsDashboard",
            dashboard_name=f"AlgoSphere-Operations-{self.region}",
        )
        dashboard.add_widgets(
            cloudwatch.GraphWidget(
                title="EC2 CPU Utilization (%)",
                left=[
                    cloudwatch.Metric(
                        namespace="AWS/EC2",
                        metric_name="CPUUtilization",
                        dimensions_map={"InstanceId": ec2_instance.instance_id},
                    )
                ],
            ),
            cloudwatch.GraphWidget(
                title="RDS MySQL CPU & Connections",
                left=[db_instance.metric_cpu_utilization()],
                right=[db_instance.metric_database_connections()],
            ),
            cloudwatch.AlarmStatusWidget(
                title="Infrastructure Alarm Health",
                alarms=[ec2_high_cpu_alarm, ec2_status_alarm, rds_high_cpu_alarm, rds_low_storage_alarm],
            ),
        )

        # ------------------------------------------------------------------
        # Stack Outputs
        # ------------------------------------------------------------------
        CfnOutput(
            self,
            "AppUrl",
            value=f"https://{domain_name.strip()}" if domain_name.strip() else f"http://{eip.ref}",
            description="AlgoSphere Web Terminal URL (HTTP-only without domain/TLS is for demonstration only)",
        )
        CfnOutput(self, "ConfiguredDeployBranch", value=repo_branch)
        CfnOutput(self, "RetentionProtection", value="RETAIN_AND_SNAPSHOT" if retain_data else "EPHEMERAL_DESTROY")
        CfnOutput(self, "Ec2InstanceId", value=ec2_instance.instance_id, description="EC2 host ID (connect via AWS SSM)")
        CfnOutput(self, "ElasticIpAddress", value=eip.ref)
        CfnOutput(self, "RdsEndpoint", value=db_instance.db_instance_endpoint_address)
        CfnOutput(self, "DatabaseSecretArn", value=db_secret.secret_arn)
        CfnOutput(self, "AppSecretsArn", value=app_secrets.secret_arn)
        CfnOutput(self, "MarketDataBucketName", value=market_data_bucket.bucket_name)
        CfnOutput(self, "CognitoUserPoolId", value=user_pool.user_pool_id)
        CfnOutput(self, "CognitoAppClientId", value=app_client.user_pool_client_id)
        CfnOutput(self, "BackendLogGroupName", value=backend_log_group.log_group_name)
        CfnOutput(
            self,
            "CloudWatchAlarmNotice",
            value="Alarms monitor EC2 CPU/StatusCheck and RDS CPU/Storage. Attach an SNS email subscription in AWS Console if email alerts are required.",
        )
