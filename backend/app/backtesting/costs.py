class CostModel:
    def __init__(self, slippage_pct: float = 0.05, brokerage_per_trade: float = 20.0):
        self.slippage_pct = slippage_pct / 100.0  # e.g., 0.05% -> 0.0005
        self.brokerage_per_trade = brokerage_per_trade

    def calculate_execution_price(self, nominal_price: float, side: str) -> float:
        """
        Applies slippage:
        BUY pays slightly higher: nominal * (1 + slippage)
        SELL receives slightly lower: nominal * (1 - slippage)
        """
        if side.upper() == "BUY":
            return round(nominal_price * (1.0 + self.slippage_pct), 2)
        else:
            return round(nominal_price * (1.0 - self.slippage_pct), 2)

    def calculate_charges(self, quantity: int, price: float) -> float:
        """
        Calculates flat brokerage + statutory exchange turnover fees (0.003%)
        """
        turnover = quantity * price
        turnover_fees = turnover * 0.00003
        return round(self.brokerage_per_trade + turnover_fees, 2)
