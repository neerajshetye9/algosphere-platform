import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from backend.app.main import app
from backend.app.database import Base, get_db

test_engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool
)
Base.metadata.create_all(bind=test_engine)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()

client = TestClient(app)


@pytest.fixture(autouse=True)
def _bind_test_db():
    Base.metadata.create_all(bind=test_engine)
    prev = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    yield
    if prev is not None:
        app.dependency_overrides[get_db] = prev
    else:
        app.dependency_overrides.pop(get_db, None)
    Base.metadata.drop_all(bind=test_engine)

def test_user_registration_and_isolation():
    # Register User A
    res_a = client.post("/api/v1/auth/register", json={
        "email": "userA@algosphere.io",
        "password": "Password123!",
        "full_name": "Trader Alice"
    })
    assert res_a.status_code == 200
    token_a = res_a.json()["access_token"]
    headers_a = {"Authorization": f"Bearer {token_a}"}

    # Register User B
    res_b = client.post("/api/v1/auth/register", json={
        "email": "userB@algosphere.io",
        "password": "Password123!",
        "full_name": "Trader Bob"
    })
    assert res_b.status_code == 200
    token_b = res_b.json()["access_token"]
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # User A creates a strategy
    strat_payload = {
        "name": "Alice Exclusive Momentum",
        "description": "Private strategy for Alice",
        "instrument": "RELIANCE",
        "exchange": "NSE",
        "timeframe": "5m",
        "entry_conditions": {
            "logic": "AND",
            "conditions": [
                {
                    "indicator": "RSI",
                    "params": {"period": 14},
                    "operator": "GREATER_THAN",
                    "compare_to": "VALUE",
                    "compare_value": 60.0
                }
            ]
        },
        "exit_conditions": {
            "logic": "OR",
            "conditions": [
                {
                    "indicator": "RSI",
                    "params": {"period": 14},
                    "operator": "LESS_THAN",
                    "compare_to": "VALUE",
                    "compare_value": 40.0
                }
            ]
        },
        "stop_loss_pct": 2.0,
        "target_pct": 4.0,
        "position_size": 15
    }
    create_res = client.post("/api/v1/strategies", json=strat_payload, headers=headers_a)
    assert create_res.status_code == 200
    strategy_a_id = create_res.json()["id"]

    # Verify User A can view their strategy
    get_res_a = client.get(f"/api/v1/strategies/{strategy_a_id}", headers=headers_a)
    assert get_res_a.status_code == 200
    assert get_res_a.json()["name"] == "Alice Exclusive Momentum"

    # Multi-user data isolation test: User B must NOT be able to access User A's strategy!
    get_res_b = client.get(f"/api/v1/strategies/{strategy_a_id}", headers=headers_b)
    assert get_res_b.status_code == 404

    # Portfolio isolation test: User A places order, User B's portfolio remains untouched
    order_res = client.post("/api/v1/orders", json={
        "symbol": "RELIANCE",
        "side": "BUY",
        "order_type": "MARKET",
        "quantity": 5
    }, headers=headers_a)
    assert order_res.status_code == 200

    port_a = client.get("/api/v1/portfolio", headers=headers_a).json()
    port_b = client.get("/api/v1/portfolio", headers=headers_b).json()

    assert len(port_a["positions"]) == 1
    assert len(port_b["positions"]) == 0
    assert port_b["available_cash"] == 1000000.0  # completely isolated
