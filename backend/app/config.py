import os
from typing import List, Optional
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"
    SECRET_KEY: str = "algosphere_dev_default_key_only_for_local_testing_32ch"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    # Storage Backend ("local" or "s3")
    STORAGE_BACKEND: str = "local"
    S3_DATASET_PREFIX: str = "historical/1m"

    # Internal Service Credentials
    INTERNAL_INGESTION_SECRET: str = "algosphere_dev_internal_ingestion_key_32char"

    # Database
    DATABASE_URL: str = "sqlite:///./algosphere.db"

    # AWS
    AWS_REGION: str = "ap-south-1"
    S3_MARKET_DATA_BUCKET: str = "algosphere-market-data"
    LOCAL_PARQUET_DIR: str = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "../../../data-pipelines/sample_data")
    )
    # Historical Multi-Asset Dataset Root (e.g. NIFTY / BANKNIFTY / SENSEX partitioned options/futures/spot)
    HISTORICAL_DATA_ROOT: Optional[str] = None
    DYNAMODB_PORTFOLIO_TABLE: str = "algosphere-portfolios"
    USE_DYNAMODB_FOR_PORTFOLIO: bool = False
    SQS_MARKET_DATA_QUEUE_URL: str = ""

    # Upstox is a market-data-only provider. Never use this token for orders.
    UPSTOX_ACCESS_TOKEN: str = ""
    UPSTOX_LIVE_FEED_ENABLED: bool = False
    UPSTOX_MARKET_DATA_INSTRUMENT_KEYS: str = ""
    UPSTOX_MARKET_DATA_MODE: str = "ltpc"
    UPSTOX_MARKET_DATA_SYMBOL_MAP: str = ""
    UPSTOX_HISTORICAL_CACHE_DIR: str = os.path.abspath("./backend_data/upstox_historical")
    UPSTOX_INSTRUMENT_CACHE_DIR: str = os.path.abspath("./backend_data/instruments")
    UPSTOX_INSTRUMENT_MASTER_URL: str = "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz"
    REDIS_URL: str = ""

    # Cognito
    COGNITO_USER_POOL_ID: str = ""
    COGNITO_APP_CLIENT_ID: str = ""
    COGNITO_REGION: str = "ap-south-1"
    USE_COGNITO: bool = False

    # CORS
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://localhost:8000",
        "http://localhost:8080",
        "capacitor://localhost",
        "ionic://localhost",
    ]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        is_prod = self.ENVIRONMENT.lower() in ["production", "prod"]
        insecure_jwt_defaults = [
            "algosphere_super_secret_jwt_key_change_in_production_32char",
            "algosphere_dev_secret_key_please_override_in_production",
            "algosphere_dev_default_key_only_for_local_testing_32ch",
            "default", "secret", "changeme", "admin"
        ]
        insecure_ingestion_defaults = [
            "algosphere_internal_ingestion_key_do_not_expose",
            "algosphere_internal_ingest_secret_change_in_production",
            "algosphere_dev_internal_ingestion_key_32char",
            "default", "secret", "internal", "changeme"
        ]

        if is_prod:
            # 1. Validate JWT Secret Key
            if (
                not self.SECRET_KEY
                or self.SECRET_KEY.strip() in insecure_jwt_defaults
                or len(self.SECRET_KEY.strip()) < 32
            ):
                raise ValueError(
                    "Production configuration error: SECRET_KEY must be a cryptographically secure "
                    "string of at least 32 characters provided via environment variable. Default or weak secrets are rejected."
                )

            # 2. Validate Internal Ingestion Secret
            if (
                not self.INTERNAL_INGESTION_SECRET
                or self.INTERNAL_INGESTION_SECRET.strip() in insecure_ingestion_defaults
                or len(self.INTERNAL_INGESTION_SECRET.strip()) < 32
            ):
                raise ValueError(
                    "Production configuration error: INTERNAL_INGESTION_SECRET must be a cryptographically "
                    "secure string of at least 32 characters provided via environment variable or AWS Secrets Manager. "
                    "Default or weak secrets are strictly rejected."
                )

        return self


settings = Settings()
