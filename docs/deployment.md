# AlgoSphere — Deployment & Operations Guide

## 1. Quick Local Start (Docker Compose)
To run the entire full-stack application (Backend + Frontend + SQLite / Aurora):

```bash
# Start all services
docker-compose up --build -d

# Check running containers
docker-compose ps

# Access Frontend Web Terminal: http://localhost:3000
# Access Backend OpenAPI Docs: http://localhost:8000/docs
```

---

## 2. Manual Development Setup

### Backend
```bash
# 1. Activate Python virtual environment
source .venv/bin/activate

# 2. Install dependencies
pip install -r backend/requirements.txt

# 3. Generate sample historical Parquet data (if not already generated)
python data-pipelines/generate_sample_parquet.py

# 4. Start FastAPI server
uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --reload
```

### Frontend
```bash
# 1. Navigate to frontend
cd frontend

# 2. Install npm packages
npm install

# 3. Start development server
npm run dev
```

---

## 3. Running Automated Tests
```bash
source .venv/bin/activate
PYTHONPATH=. pytest backend/tests/ -v
```

---

## 4. AWS Cloud Deployment (EC2 + Aurora + S3 + Cognito)
1. Deploy the CloudFormation stack in `infrastructure/aws/cloudformation_lab.yaml`.
2. Connect EC2 instance to Aurora MySQL cluster using credentials stored in Secrets Manager.
3. Upload Parquet datasets to the provisioned S3 bucket:
   ```bash
   aws s3 sync data-pipelines/sample_data/ s3://algosphere-market-data-<account-id>/historical/
   ```
4. Set `.env` values on EC2:
   - `DATABASE_URL=mysql+pymysql://admin:<secret>@<aurora-cluster-endpoint>:3306/algosphere`
   - `USE_COGNITO=true`
   - `USE_DYNAMODB_FOR_PORTFOLIO=true`
5. Start backend under systemd / supervisor on EC2.
