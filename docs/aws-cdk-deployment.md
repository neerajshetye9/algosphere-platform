# AlgoSphere AWS CDK Deployment Guide

Deploys AlgoSphere across 6 core AWS services in **`ap-south-1` (Mumbai)**:

1. **EC2** (`t3.small` default, Amazon Linux 2023, 25 GB encrypted `gp3`, 2 GB swap, Docker Compose + Nginx + Elastic IP)
2. **S3** (Encrypted, versioned bucket seeded with `data-pipelines/sample_data/*.parquet`)
3. **RDS MySQL** (`db.t4g.micro`, MySQL 8.0, Single-AZ in isolated subnets + Secrets Manager password)
4. **Cognito** (User Pool `algosphere-users` + Web App Client `algosphere-web-client`)
5. **IAM** (Least-privilege EC2 instance role + AWS SSM Session Manager access, or `-c use_existing_lab_role=LabRole`)
6. **CloudWatch** (30-day Log Groups `/algosphere/backend`, `/algosphere/frontend`, `/algosphere/nginx` + 4 Alarms + Operations Dashboard)

> **Important Note on Cognito Login:**
> Backend JWT verification supports `USE_COGNITO=true`, while the frontend `/login` page currently authenticates against `/api/v1/auth/login`. Keep `use_cognito=false` (the default) unless you add Cognito Hosted UI / Amplify login on the frontend.

---

## Step 1: One-Time Local Prerequisites

1. **Install AWS CLI v2** and configure credentials (`ap-south-1` recommended):
   ```bash
   aws configure
   # Enter AWS Access Key ID, Secret Access Key, default region: ap-south-1
   ```
2. **Install AWS CDK CLI**:
   ```bash
   sudo npm install -g aws-cdk
   cdk --version
   ```
3. **Create a Python virtualenv for CDK**:
   ```bash
   cd infrastructure/cdk
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
4. **Bootstrap CDK** (only once per AWS account & region):
   ```bash
   ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
   cdk bootstrap aws://${ACCOUNT_ID}/ap-south-1
   ```

---

## Step 2: Store Your Upstox Token & App Secrets in AWS SSM (Recommended)

Do **not** hardcode secrets in CDK or git. Store your market-data-only Upstox token and production JWT keys in SSM Parameter Store before running `cdk deploy`:

```bash
aws ssm put-parameter \
  --region ap-south-1 \
  --name /algosphere/prod/upstox-access-token \
  --type SecureString \
  --value "<PASTE_YOUR_UPSTOX_ACCESS_TOKEN>" \
  --overwrite

aws ssm put-parameter \
  --region ap-south-1 \
  --name /algosphere/prod/secret-key \
  --type SecureString \
  --value "$(openssl rand -hex 32)" \
  --overwrite

aws ssm put-parameter \
  --region ap-south-1 \
  --name /algosphere/prod/internal-ingestion-secret \
  --type SecureString \
  --value "$(openssl rand -hex 32)" \
  --overwrite
```

*(If you skip `secret-key` / `internal-ingestion-secret`, EC2 UserData generates strong 64-character random secrets automatically on first boot. Never reuse dev secrets in production.)*

---

## Step 3: Deploy Everything with `cdk deploy`

If your GitHub repository is public and pushed on the target branch:

```bash
cd infrastructure/cdk
source .venv/bin/activate
cdk synth
cdk deploy
```

### Optional Flags (`-c key=value`)
- **Larger instance (`t3.medium`, 4 GiB RAM)** for heavier multi-year backtesting:
  ```bash
  cdk deploy -c instance_type=t3.medium
  ```
- **Specific branch or fork**:
  ```bash
  cdk deploy -c repo_url=https://github.com/<user>/algosphere-platform.git -c repo_branch=main
  ```
- **AWS Academy / Learner Lab** (where `iam:CreateRole` is blocked):
  ```bash
  cdk deploy -c use_existing_lab_role=LabRole
  ```
- **Enable SSH from your current IP only** (recommended: use keyless AWS SSM instead):
  ```bash
  cdk deploy -c ssh_cidr="$(curl -s https://checkip.amazonaws.com)/32"
  ```

CloudFormation takes **~10–15 minutes** (mostly RDS MySQL creation), plus **~3–5 minutes** for EC2 UserData to build & boot the Docker containers. Watch bootstrap progress via AWS Systems Manager Session Manager:

```bash
INSTANCE_ID=$(aws cloudformation describe-stacks --stack-name AlgoSphereStack \
  --query "Stacks[0].Outputs[?OutputKey=='Ec2InstanceId'].OutputValue" --output text)
aws ssm start-session --target "$INSTANCE_ID"
# Inside the instance:
sudo tail -f /var/log/algosphere-bootstrap.log
```

Once ready, open **`http://<ElasticIpAddress>`** (`AppUrl` printed in `cdk deploy` outputs).

---

## Step 4: Daily Upstox Token Rotation (Market Data Only)

Upstox access tokens expire daily. To rotate on your live EC2 host without SSH:

1. Update the SSM parameter from your laptop:
   ```bash
   aws ssm put-parameter --region ap-south-1 \
     --name /algosphere/prod/upstox-access-token \
     --type SecureString --value "<NEW_DAILY_TOKEN>" --overwrite
   ```
2. Apply it on EC2 via SSM:
   ```bash
   aws ssm send-command \
     --document-name "AWS-RunShellScript" \
     --targets "Key=InstanceIds,Values=$INSTANCE_ID" \
     --parameters 'commands=["sudo /usr/local/bin/algosphere-set-upstox-token"]'
   ```

---

## Step 5: Stop Billing / Clean Tear-Down

When finished with demos or testing, destroy all resources (including RDS, EC2, EIP, S3 bucket, Secrets, Log Groups) in one command:

```bash
cd infrastructure/cdk
source .venv/bin/activate
cdk destroy
```
