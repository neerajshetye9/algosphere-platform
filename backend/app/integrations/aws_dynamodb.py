import boto3
from typing import Dict, Any, Optional
from botocore.exceptions import ClientError, NoCredentialsError
from backend.app.config import settings
from backend.app.core.logging import logger

class DynamoDBPortfolioAdapter:
    def __init__(self):
        self.table_name = settings.DYNAMODB_PORTFOLIO_TABLE
        self.region = settings.AWS_REGION
        self._table = None

    @property
    def table(self):
        if self._table is None and settings.USE_DYNAMODB_FOR_PORTFOLIO:
            try:
                dynamodb = boto3.resource("dynamodb", region_name=self.region)
                self._table = dynamodb.Table(self.table_name)
            except (NoCredentialsError, Exception) as e:
                logger.warning(f"DynamoDB initialization failed, falling back to relational store: {e}")
                self._table = None
        return self._table

    def sync_portfolio_state(self, user_id: str, portfolio_data: Dict[str, Any]) -> bool:
        if not self.table:
            return False
        try:
            item = {
                "user_id": user_id,
                "initial_capital": str(portfolio_data.get("initial_capital")),
                "available_cash": str(portfolio_data.get("available_cash")),
                "invested_amount": str(portfolio_data.get("invested_amount")),
                "realized_pnl": str(portfolio_data.get("realized_pnl")),
                "unrealized_pnl": str(portfolio_data.get("unrealized_pnl")),
                "updated_at": str(portfolio_data.get("updated_at"))
            }
            self.table.put_item(Item=item)
            return True
        except ClientError as e:
            logger.error(f"Failed to sync portfolio to DynamoDB: {e}")
            return False
