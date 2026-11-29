import os
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"
    SECRET_KEY: str = "algosphere_super_secret_jwt_key_change_in_production_32char"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    # Database
    DATABASE_URL: str = "sqlite:///./algosphere.db"

    # AWS
    AWS_REGION: str = "ap-south-1"
    S3_MARKET_DATA_BUCKET: str = "algosphere-market-data"
    LOCAL_PARQUET_DIR: str = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "../../../data-pipelines/sample_data")
    )
    DYNAMODB_PORTFOLIO_TABLE: str = "algosphere-portfolios"
    USE_DYNAMODB_FOR_PORTFOLIO: bool = False
    SQS_MARKET_DATA_QUEUE_URL: str = ""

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


settings = Settings()
