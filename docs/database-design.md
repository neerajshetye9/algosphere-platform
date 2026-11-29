# AlgoSphere — Database Design & Data Schemas

## 1. Relational Database (Amazon Aurora MySQL / SQLite)

### Tables & Relationships
- **`users`**:
  - `id` (VARCHAR 36, UUID PK)
  - `email` (VARCHAR 255, Unique, Indexed)
  - `hashed_password` (VARCHAR 255)
  - `full_name` (VARCHAR 255)
  - `is_active` (BOOLEAN)
  - `created_at` (DATETIME)

- **`user_preferences`**:
  - `id` (UUID PK)
  - `user_id` (FK -> users.id, Unique)
  - `default_timeframe` (VARCHAR 10)
  - `theme` (VARCHAR 20)
  - `initial_capital` (FLOAT)

- **`instruments`**:
  - `id` (UUID PK)
  - `symbol` (VARCHAR 50, Unique, Indexed)
  - `name` (VARCHAR 255)
  - `exchange` (VARCHAR 20)
  - `asset_class` (VARCHAR 20)
  - `tick_size` (FLOAT)
  - `lot_size` (INT)
  - `is_active` (BOOLEAN)

- **`strategies`**:
  - `id` (UUID PK)
  - `user_id` (FK -> users.id, Indexed)
  - `name` (VARCHAR 100)
  - `instrument` (VARCHAR 50)
  - `timeframe` (VARCHAR 10)
  - `entry_conditions` (JSON)
  - `exit_conditions` (JSON)
  - `stop_loss_pct` (FLOAT)
  - `target_pct` (FLOAT)
  - `position_size` (INT)

- **`backtest_jobs` & `backtest_results` & `backtest_trades`**:
  - Stores complete execution metadata, metrics (return, win rate, max DD, Sharpe ratio), equity curve JSON, and trade logs.

- **`orders` & `trades`**:
  - Simulated paper orders (Market, Limit, StopLoss) and filled executions with idempotent keys.

- **`virtual_portfolios` & `positions`**:
  - Isolated balance tracking (`initial_capital`, `available_cash`, `invested_amount`, `realized_pnl`, `unrealized_pnl`) and holdings.

---

## 2. NoSQL High-Frequency Store (Amazon DynamoDB)
- **Table Name:** `algosphere-portfolios`
- **Partition Key:** `user_id` (String)
- **Attributes:** `initial_capital`, `available_cash`, `invested_amount`, `realized_pnl`, `unrealized_pnl`, `updated_at`.
