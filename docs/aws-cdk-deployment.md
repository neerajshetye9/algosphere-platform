# AlgoSphere AWS CDK Deployment & Operations Guide

Production-structured deployment guide across 6 core AWS services in **`ap-south-1` (Mumbai)**:

1. **EC2** (`m7i-flex.large` default, 8 GiB RAM, 2 vCPU, Free Tier eligible in `ap-south-1`, Amazon Linux 2023, 25 GB encrypted `gp3`, 2 GiB swap, Nginx reverse proxy, Elastic IP, Docker Compose running Redis + Next.js + 2 FastAPI workers)
2. **S3** (Encrypted, versioned bucket storing the multi-year partitioned historical Parquet archive)
3. **RDS MySQL** (`db.t4g.micro`, MySQL 8.0, Single-AZ in isolated subnets, DeletionProtection enabled, 1-day Free Tier automated backups, Secrets Manager credentials)
4. **Cognito** (User Pool `algosphere-users` + Web App Client `algosphere-web-client`)
5. **IAM** (Least-privilege EC2 instance role + AWS SSM Session Manager access, or `-c use_existing_lab_role=LabRole`)
6. **CloudWatch** (30-day Log Groups `/algosphere/backend`, `/algosphere/frontend`, `/algosphere/nginx` + CloudWatch Agent host metrics + 4 Alarms + Operations Dashboard)

> **Security & Deployment Notice:**
> - **HTTP-only deployment is for academic/internal demonstration only.** For internet-facing multi-user use, attach a DNS domain + TLS certificate (Nginx/Certbot or ACM/CloudFront).
> - **Authorized Upstox Deployment Configured in `infrastructure/cdk/cdk.json`:** Code-level fallbacks (`backend/app/config.py`, `AlgoSphereStack`) remain fail-closed (`false`), while `infrastructure/cdk/cdk.json` sets `"distribution_authorized": "true"`, `"market_data_provider": "upstox"`, and `"enable_live_feed": "true"` for your authorized deployment. Pass `-c distribution_authorized=false -c market_data_provider=synthetic -c enable_live_feed=false` to revert to synthetic demo mode.

---

## 1. Environment Variable & Credential Classification

| Variable | Classification | Secret? | Source / Purpose |
|---|---|---|---|
| `ENVIRONMENT` | Required | No | Set `production` in AWS |
| `SECRET_KEY` | Required, AWS CDK-Generated | **Yes** | AWS Secrets Manager `algosphere/prod/app-secrets` (persists across EC2 replacements) |
| `INTERNAL_INGESTION_SECRET` | Required, AWS CDK-Generated | **Yes** | AWS Secrets Manager `algosphere/prod/internal-ingestion-secret` |
| `DATABASE_URL` | Required | **Yes** | Local: `sqlite:///./algosphere.db`; AWS: `mysql+pymysql://...` from `algosphere/database/credentials` |
| `AUTO_RUN_CREATE_ALL` | Optional | No | `true` locally, **`false` in AWS** (Alembic handles schema migrations) |
| `AWS_LOAD_RUNTIME_SECRETS` | AWS-Only | No | `true` in EC2 so backend loads SSM/Secrets Manager via IAM Role |
| `STORAGE_BACKEND` | Required | No | `local` locally, `s3` in AWS |
| `S3_MARKET_DATA_BUCKET` | AWS CDK-Generated | No | `algosphere-market-data-<account>-<region>` |
| `HISTORICAL_DATA_ROOT` | Optional | No | Local dataset root or `s3://<bucket>/historical/nifty` |
| `MARKET_DATA_DISTRIBUTION_AUTHORIZED` | Required | No | **Default `false`**. Set `true` only with written provider/exchange authorization |
| `MARKET_DATA_PROVIDER` | Optional | No | `synthetic` (multi-user safe demo) or `upstox` (private feed) |
| `MARKET_DATA_FEED_OWNER_EMAIL` | Optional | No | Account-owner email allowed private Upstox data while distribution is `false` |
| `UPSTOX_ACCESS_TOKEN` | Optional | **Yes** | Canonical SSM SecureString `/algosphere/prod/upstox-access-token` |
| `UPSTOX_TOKEN_TYPE` | Optional | No | `standard` (daily 03:30 IST expiry) or `analytics` (1-year read-only) |
| `UPSTOX_API_KEY` / `UPSTOX_API_SECRET` | Optional | **API Secret = Yes** | Required only for OAuth exchange or notifier webhook verification |
| `UPSTOX_LIVE_FEED_ENABLED` | Optional | No | **Default `false`**; never auto-enabled solely because a token exists |
| `UPSTOX_NOTIFIER_WEBHOOK_ENABLED` / `UPSTOX_WEBHOOK_SECRET` | Optional | **Secret = Yes** | Approval-assisted webhook receiver (disabled by default) |
| `USE_COGNITO` / `COGNITO_USER_POOL_ID` / `COGNITO_APP_CLIENT_ID` | AWS CDK-Generated | No | Cognito User Pool authentication |

---

## 2. Analytics Token vs. Standard Daily Access Token

| Feature | Upstox Analytics Token | Standard Daily Access Token |
|---|---|---|
| Generation | Generated once in Upstox Developer Console (Analytics tab) | Daily OAuth login or approval-assisted Access Token Request + Notifier Webhook |
| Validity | **1 year** | Expires at **03:30 AM IST** next trading day |
| Permissions | **Strictly read-only (`GET`)**: Market Data Feed V3 (`wss`), Historical V3, Option Chain/Quotes | Full account scope (still market-data-only inside AlgoSphere) |
| Account Limit | 1 active Analytics Token per Upstox account | Up to app token limits |

Validate your active token's actual supported capabilities cleanly via `POST /api/v1/upstox/admin/validate-token` (superuser-only).

---

## 3. Deployment Steps (In Execution Order)

### Step A: Local Prerequisites & CDK Bootstrap
```bash
aws configure
sudo npm install -g aws-cdk
cd infrastructure/cdk
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
cdk bootstrap aws://${ACCOUNT_ID}/ap-south-1
```

### Step B: Upload Historical Parquet Dataset to S3 (Separate From EC2 Boot)
Preserve the exact directory hierarchy (`spot/`, `futures/`, `options/underlying=.../year=.../month=.../part.parquet`, `_manifest.json`) — never flatten or modify local Parquet files:
```bash
# Dry-run first
PYTHONPATH=. python3 scripts/sync_historical_dataset_to_s3.py \
  --source /path/to/Dataset \
  --bucket algosphere-market-data-${ACCOUNT_ID}-ap-south-1 \
  --prefix historical/nifty \
  --dry-run

# Resumable upload + object count & byte-size verification
PYTHONPATH=. python3 scripts/sync_historical_dataset_to_s3.py \
  --source /path/to/Dataset \
  --bucket algosphere-market-data-${ACCOUNT_ID}-ap-south-1 \
  --prefix historical/nifty
```

### Step C: Deploy the 6-Service CDK Stack
```bash
cd infrastructure/cdk && source .venv/bin/activate
cdk synth
cdk deploy -c repo_branch=feat/aws-production-hardening
```
*Optional flags:*
- Enable TLS URL metadata: `-c domain_name=app.yourdomain.com`
- Enable private Upstox feed: `-c enable_live_feed=true -c market_data_provider=upstox`
- AWS Academy Learner Lab: `-c use_existing_lab_role=LabRole`
- Ephemeral teardown stack (non-prod only): `-c retain_data=false`

Wait ~10–15 min for RDS + EC2 UserData bootstrap. Verify health:
```bash
INSTANCE_ID=$(aws cloudformation describe-stacks --stack-name AlgoSphereStack \
  --query "Stacks[0].Outputs[?OutputKey=='Ec2InstanceId'].OutputValue" --output text)
aws ssm start-session --target "$INSTANCE_ID"
sudo tail -n 50 /var/log/algosphere-bootstrap.log
curl -fsS http://127.0.0.1/health
```

---

## 4. Upstox Token Update Workflows

### Workflow A: Local-PC-to-AWS Secure Update
Interactive hidden prompt (never echoes token or leaves shell history):
```bash
PYTHONPATH=. python3 scripts/update_upstox_token.py \
  --region ap-south-1 \
  --token-type analytics \
  --ec2-instance-id "$INSTANCE_ID" \
  --api-url "https://app.yourdomain.com"
```
**Required IAM permissions on caller:** `ssm:PutParameter` on `arn:aws:ssm:ap-south-1:<account>:parameter/algosphere/prod/upstox-access-token` and `ssm:SendCommand` on the EC2 instance.

### Workflow B: AWS-Side Authenticated Admin Workflow
1. Create or promote a Cognito/DB admin (`users.is_superuser = True`).
2. Update token cleanly via authenticated admin endpoint (writes KMS-encrypted SSM parameter, triggers controlled feed leader reconnect, writes `audit_logs` entry with SHA-256 fingerprint only):
   - `POST /api/v1/upstox/admin/token`
   - or update `/algosphere/prod/upstox-access-token` in AWS Console and call `POST /api/v1/upstox/admin/reload`.

---

## 5. Database Migrations (RDS MySQL)
Inside the backend container (`backend/docker-entrypoint.sh`), `alembic upgrade head` runs automatically before starting Uvicorn. Manual commands:
```bash
alembic current
alembic upgrade head
alembic downgrade -1   # Rollback last revision if needed
```

---

## 6. CloudWatch Alarms & Troubleshooting
- **Alarm Notifications:** The 4 CloudWatch Alarms (`algosphere-ec2-high-cpu`, `algosphere-ec2-status-check-failed`, `algosphere-rds-high-cpu`, `algosphere-rds-low-free-storage`) are visible on dashboard `AlgoSphere-Operations-ap-south-1`. To receive email alerts, subscribe an email endpoint to an SNS Topic and attach it to each alarm's `AlarmActions` in the CloudWatch Console.
- **Expired Token / `AUTH_ERROR`:** Check `GET /api/v1/market/feed-health` (`auth_failure_count > 0`, `feed.status == "AUTH_ERROR"`). Rotate via Workflow A or B.
- **WebSocket Failures:** Verify Nginx `/ws/` `Upgrade` headers, Cognito `IdToken` expiration (frontend auto-refreshes via `REFRESH_TOKEN_AUTH`), and Redis connectivity (`docker compose logs backend redis`).
- **S3 Access Issues:** Verify EC2 IAM instance profile has `s3:ListBucket` / `s3:GetObject` on `MarketDataBucket` and `HISTORICAL_DATA_ROOT=s3://<bucket>/<prefix>`.
- **TLS HTTPS (Production):** With `-c domain_name=...`, point your DNS A-record to `ElasticIpAddress` and run `certbot --nginx -d app.yourdomain.com` on EC2 over SSM.
