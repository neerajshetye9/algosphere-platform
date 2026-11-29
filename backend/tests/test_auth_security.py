import pytest
from datetime import datetime, timedelta, timezone
from jose import jwt
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.database import Base, get_db
from backend.app.models.entities import User, VirtualPortfolio, Order
from backend.app.main import app
from backend.app.core.security import verify_cognito_token, create_access_token
from backend.app.core.exceptions import UnauthorizedException
from backend.app.config import settings

# Test DB Setup with in-memory SQLite and StaticPool
TEST_DB_URL = "sqlite:///:memory:"
engine = create_engine(TEST_DB_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()

client = TestClient(app)

@pytest.fixture(autouse=True)
def setup_db():
    Base.metadata.create_all(bind=engine)
    app.dependency_overrides[get_db] = override_get_db
    yield
    app.dependency_overrides.pop(get_db, None)
    Base.metadata.drop_all(bind=engine)


def test_cognito_token_forged_and_invalid():
    # Attempting to verify a completely forged or random token should fail
    with pytest.raises(UnauthorizedException):
        verify_cognito_token("invalid.token.signature")

    with pytest.raises(UnauthorizedException):
        # Unsigned or badly formatted token
        verify_cognito_token("eyJhbGciOiJub25lIn0.eyJzdWIiOiIxMjM0In0.")


def test_cross_user_isolation_and_scoped_idempotency():
    db = TestingSessionLocal()
    # Create User A and User B
    user_a = User(id="user_a_id", email="usera@example.com", full_name="User A", hashed_password="pw")
    user_b = User(id="user_b_id", email="userb@example.com", full_name="User B", hashed_password="pw")
    db.add_all([user_a, user_b])
    db.commit()

    # User A order
    order_a = Order(
        user_id="user_a_id",
        symbol="NIFTY50",
        side="BUY",
        order_type="MARKET",
        quantity=50,
        limit_price=24000.0,
        status="PENDING",
        idempotency_key="shared_idempotency_key"
    )
    # User B order with SAME idempotency key (verifying per-user scoping)
    order_b = Order(
        user_id="user_b_id",
        symbol="NIFTY50",
        side="BUY",
        order_type="MARKET",
        quantity=50,
        limit_price=24000.0,
        status="PENDING",
        idempotency_key="shared_idempotency_key"
    )
    db.add(order_a)
    db.commit()
    db.refresh(order_a)

    # Scoped idempotency: Adding order_b with same idempotency key for user_b MUST succeed!
    db.add(order_b)
    db.commit()
    db.refresh(order_b)

    assert order_a.id != order_b.id
    assert order_a.idempotency_key == order_b.idempotency_key

    # Test token authentication for User A
    token_a = create_access_token({"sub": "user_a_id"})
    headers_a = {"Authorization": f"Bearer {token_a}"}

    # User A cancels their order -> should succeed
    res_cancel_a = client.delete(f"/api/v1/orders/{order_a.id}", headers=headers_a)
    assert res_cancel_a.status_code == 200
    assert res_cancel_a.json()["status"] == "CANCELLED"

    # User A attempts to cancel User B's order -> must fail with 404 (ownership isolation)
    res_cross_cancel = client.delete(f"/api/v1/orders/{order_b.id}", headers=headers_a)
    assert res_cross_cancel.status_code == 404

    # User B order must still remain PENDING
    db.refresh(order_b)
    assert order_b.status == "PENDING"
    db.close()
