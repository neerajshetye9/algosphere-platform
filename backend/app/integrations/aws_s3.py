import os
import boto3
from typing import Optional
from botocore.exceptions import ClientError, NoCredentialsError
from backend.app.config import settings
from backend.app.core.logging import logger

class S3MarketDataAdapter:
    def __init__(self):
        self.bucket = settings.S3_MARKET_DATA_BUCKET
        self.region = settings.AWS_REGION
        self._s3_client = None

    @property
    def client(self):
        if self._s3_client is None:
            try:
                self._s3_client = boto3.client("s3", region_name=self.region)
            except (NoCredentialsError, Exception) as e:
                logger.warning(f"AWS S3 credentials not found, using local storage mode: {e}")
                self._s3_client = None
        return self._s3_client

    def download_parquet(self, symbol: str, target_local_path: str) -> bool:
        if not self.client:
            return False
        try:
            key = f"historical/{symbol}_1m.parquet"
            self.client.download_file(self.bucket, key, target_local_path)
            logger.info(f"Downloaded {key} from s3://{self.bucket}")
            return True
        except ClientError as e:
            logger.warning(f"S3 download failed for {symbol}: {e}")
            return False

    def upload_dataset(self, local_path: str, s3_key: str) -> bool:
        if not self.client:
            return False
        try:
            self.client.upload_file(local_path, self.bucket, s3_key)
            logger.info(f"Uploaded {local_path} to s3://{self.bucket}/{s3_key}")
            return True
        except ClientError as e:
            logger.error(f"S3 upload failed: {e}")
            return False
