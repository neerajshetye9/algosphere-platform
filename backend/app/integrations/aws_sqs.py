import json
import boto3
from typing import Dict, Any, Optional
from botocore.exceptions import ClientError, NoCredentialsError
from backend.app.config import settings
from backend.app.core.logging import logger

class SQSIngestionAdapter:
    def __init__(self):
        self.queue_url = settings.SQS_MARKET_DATA_QUEUE_URL
        self.region = settings.AWS_REGION
        self._sqs_client = None

    @property
    def client(self):
        if self._sqs_client is None and self.queue_url:
            try:
                self._sqs_client = boto3.client("sqs", region_name=self.region)
            except (NoCredentialsError, Exception) as e:
                logger.warning(f"SQS client initialization failed: {e}")
                self._sqs_client = None
        return self._sqs_client

    def send_market_tick(self, tick: Dict[str, Any]) -> bool:
        if not self.client or not self.queue_url:
            return False
        try:
            self.client.send_message(
                QueueUrl=self.queue_url,
                MessageBody=json.dumps(tick)
            )
            return True
        except ClientError as e:
            logger.error(f"Failed to send tick to SQS: {e}")
            return False
