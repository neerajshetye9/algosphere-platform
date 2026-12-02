import re
from dataclasses import asdict, dataclass
from typing import Dict, Optional


@dataclass(frozen=True)
class BrokerageSettings:
    """User-configurable brokerage override; statutory Indian taxes are always locked to market rules."""

    mode: str = "ZERODHA_STANDARD"  # "ZERODHA_STANDARD" or "CUSTOM"
    flat_per_order: float = 20.0
    pct_cap: float = 0.03  # percentage (e.g. 0.03 means 0.03%)
    delivery_flat: float = 0.0
    delivery_pct: float = 0.0
    options_flat: float = 20.0


@dataclass(frozen=True)
class ChargeBreakdown:
    segment_category: str
    exchange: str
    side: str
    turnover: float
    brokerage: float
    stt_ctt: float
    exchange_txn: float
    sebi_charges: float
    stamp_duty: float
    gst: float
    dp_charges: float
    total_charges: float

    def to_dict(self) -> Dict[str, float | str]:
        return asdict(self)


def classify_segment_category(
    product_type: str = "CNC",
    instrument_type: str = "EQ",
    segment: str = "NSE_EQ",
    exchange: str = "NSE",
    symbol: str = "",
) -> str:
    """Normalizes product/segment/instrument into one of the 6 Zerodha charge categories."""
    prod = (product_type or "CNC").upper()
    inst = (instrument_type or "EQ").upper()
    seg = (segment or "").upper()
    exch = (exchange or "NSE").upper()
    sym = (symbol or "").upper()

    inferred_opt = inst in ("CE", "PE", "OPT", "OPTIDX", "OPTSTK", "OPTFUT") or bool(re.search(r"\b(CE|PE)\b", sym))
    inferred_fut = inst in ("FUT", "FUTIDX", "FUTSTK", "FUTCOM") or bool(re.search(r"\bFUT\b", sym))

    if "MCX" in seg or exch == "MCX" or "COMMODITY" in inst:
        return "COMMODITY_OPTIONS" if inferred_opt else "COMMODITY_FUTURES"
    if inferred_opt:
        return "EQUITY_OPTIONS"
    if inferred_fut or "FO" in seg:
        return "EQUITY_FUTURES"
    if prod == "MIS":
        return "EQUITY_INTRADAY"
    return "EQUITY_DELIVERY"


class ZerodhaChargeCalculator:
    """
    Exact Indian market brokerage & statutory tax calculator matching Zerodha's rules.
    Brokerage is customizable per user; statutory levies (STT/CTT, Exchange Txn + IPFT,
    SEBI, Stamp Duty, 18% GST) are locked to current Indian statutory rates.
    """

    @classmethod
    def calculate(
        cls,
        *,
        quantity: int,
        price: float,
        side: str,
        product_type: str = "CNC",
        instrument_type: str = "EQ",
        segment: str = "NSE_EQ",
        exchange: str = "NSE",
        symbol: str = "",
        brokerage_cfg: Optional[BrokerageSettings] = None,
        include_dp_charges: bool = False,
    ) -> ChargeBreakdown:
        cfg = brokerage_cfg or BrokerageSettings()
        side_u = side.upper()
        exch_u = (exchange or "NSE").upper()
        if "BSE" in (segment or "").upper():
            exch_u = "BSE"
        elif "MCX" in (segment or "").upper():
            exch_u = "MCX"

        category = classify_segment_category(product_type, instrument_type, segment, exch_u, symbol=symbol)
        turnover = max(0.0, float(quantity) * float(price))

        # 1. Brokerage (variable per user, defaults to Zerodha standard)
        if category == "EQUITY_DELIVERY":
            if cfg.mode == "CUSTOM":
                pct_fee = turnover * (max(0.0, cfg.delivery_pct) / 100.0)
                if cfg.delivery_flat > 0 and cfg.delivery_pct > 0:
                    brokerage = min(cfg.delivery_flat, pct_fee)
                elif cfg.delivery_flat > 0:
                    brokerage = cfg.delivery_flat
                else:
                    brokerage = pct_fee
            else:
                brokerage = 0.0
        elif category in ("EQUITY_OPTIONS", "COMMODITY_OPTIONS"):
            brokerage = max(0.0, cfg.options_flat) if cfg.mode == "CUSTOM" else 20.0
        else:
            # Equity Intraday, Equity Futures, Commodity Futures: min(flat_cap, turnover * pct)
            flat_cap = max(0.0, cfg.flat_per_order) if cfg.mode == "CUSTOM" else 20.0
            pct_rate = max(0.0, cfg.pct_cap) / 100.0 if cfg.mode == "CUSTOM" else 0.0003
            if flat_cap > 0 and pct_rate > 0:
                brokerage = min(flat_cap, turnover * pct_rate)
            elif flat_cap > 0:
                brokerage = flat_cap
            else:
                brokerage = turnover * pct_rate
        brokerage = round(brokerage, 2)

        # 2. STT / CTT (Government statutory levy)
        stt_ctt = 0.0
        if category == "EQUITY_DELIVERY":
            stt_ctt = turnover * 0.001  # 0.1% both buy & sell
        elif category == "EQUITY_INTRADAY" and side_u == "SELL":
            stt_ctt = turnover * 0.00025  # 0.025% sell only
        elif category == "EQUITY_FUTURES" and side_u == "SELL":
            stt_ctt = turnover * 0.0005  # 0.05% sell only
        elif category == "EQUITY_OPTIONS" and side_u == "SELL":
            stt_ctt = turnover * 0.0015  # 0.15% sell premium
        elif category == "COMMODITY_FUTURES" and side_u == "SELL":
            stt_ctt = turnover * 0.0001  # 0.01% CTT on non-agri commodity futures sell (Zerodha/MCX)
        elif category == "COMMODITY_OPTIONS" and side_u == "SELL":
            stt_ctt = turnover * 0.0005  # 0.05% CTT on commodity options sell premium
        stt_ctt = round(stt_ctt, 2)

        # 3. Exchange Transaction Charges (+ bundled NSE IPFT)
        if category in ("EQUITY_DELIVERY", "EQUITY_INTRADAY"):
            exch_rate = 0.0000375 if exch_u == "BSE" else 0.0000307
        elif category == "EQUITY_FUTURES":
            exch_rate = 0.0 if exch_u == "BSE" else 0.0000183
        elif category == "EQUITY_OPTIONS":
            exch_rate = 0.000325 if exch_u == "BSE" else 0.0003553
        elif category == "COMMODITY_FUTURES":
            exch_rate = 0.000021
        else:  # COMMODITY_OPTIONS
            exch_rate = 0.000418
        exchange_txn = round(turnover * exch_rate, 2)

        # 4. SEBI Turnover Charges (Rs 10 per crore = 0.0001%)
        sebi_charges = round(turnover * 0.000001, 2)

        # 5. Stamp Duty (BUY side only)
        stamp_duty = 0.0
        if side_u == "BUY":
            if category == "EQUITY_DELIVERY":
                stamp_rate = 0.00015  # 0.015%
            elif category == "EQUITY_FUTURES":
                stamp_rate = 0.00002  # 0.002%
            elif category == "COMMODITY_FUTURES":
                stamp_rate = 0.00002  # 0.002%
            else:
                # Equity Intraday, Equity Options, Commodity Options: 0.003%
                stamp_rate = 0.00003
            stamp_duty = round(turnover * stamp_rate, 2)

        # 6. GST: 18% on (Brokerage + Exchange Transaction Charges + SEBI Charges)
        gst = round((brokerage + exchange_txn + sebi_charges) * 0.18, 2)

        # 7. Optional DP charges on Delivery Sell (Rs 13 + 18% GST = Rs 15.34)
        dp_charges = 15.34 if (include_dp_charges and category == "EQUITY_DELIVERY" and side_u == "SELL" and turnover > 0) else 0.0

        total_charges = round(brokerage + stt_ctt + exchange_txn + sebi_charges + stamp_duty + gst + dp_charges, 2)
        return ChargeBreakdown(
            segment_category=category,
            exchange=exch_u,
            side=side_u,
            turnover=round(turnover, 2),
            brokerage=brokerage,
            stt_ctt=stt_ctt,
            exchange_txn=exchange_txn,
            sebi_charges=sebi_charges,
            stamp_duty=stamp_duty,
            gst=gst,
            dp_charges=dp_charges,
            total_charges=total_charges,
        )


class CostModel:
    def __init__(
        self,
        slippage_pct: float = 0.05,
        brokerage_per_trade: float = 20.0,
        *,
        product_type: str = "CNC",
        instrument_type: str = "EQ",
        segment: str = "NSE_EQ",
        exchange: str = "NSE",
        symbol: str = "",
        brokerage_cfg: Optional[BrokerageSettings] = None,
    ):
        self.slippage_pct = slippage_pct / 100.0  # e.g., 0.05% -> 0.0005
        self.brokerage_per_trade = brokerage_per_trade
        self.product_type = product_type
        self.instrument_type = instrument_type
        self.segment = segment
        self.exchange = exchange
        self.symbol = symbol
        self.brokerage_cfg = brokerage_cfg

    def calculate_execution_price(
        self,
        nominal_price: float,
        side: str,
        *,
        bid_price: Optional[float] = None,
        ask_price: Optional[float] = None,
    ) -> float:
        """
        Applies market-microstructure slippage:
        - When live L1 bid/ask depth is present, BUY crosses best ask and SELL crosses best bid.
        - Otherwise applies configured impact slippage percentage.
        """
        if side.upper() == "BUY":
            if ask_price and ask_price > 0:
                return round(max(nominal_price, ask_price), 2)
            return round(nominal_price * (1.0 + self.slippage_pct), 2)
        if bid_price and bid_price > 0:
            return round(min(nominal_price, bid_price), 2)
        return round(nominal_price * (1.0 - self.slippage_pct), 2)

    def calculate_breakdown(
        self,
        quantity: int,
        price: float,
        side: str = "BUY",
        *,
        product_type: Optional[str] = None,
        instrument_type: Optional[str] = None,
        segment: Optional[str] = None,
        exchange: Optional[str] = None,
        include_dp_charges: bool = False,
    ) -> ChargeBreakdown:
        cfg = self.brokerage_cfg or (
            BrokerageSettings(
                mode="CUSTOM",
                flat_per_order=self.brokerage_per_trade,
                pct_cap=0.03,
                delivery_flat=0.0,
                delivery_pct=0.0,
                options_flat=self.brokerage_per_trade,
            )
            if self.brokerage_per_trade != 20.0
            else BrokerageSettings()
        )
        return ZerodhaChargeCalculator.calculate(
            quantity=quantity,
            price=price,
            side=side,
            product_type=product_type or self.product_type,
            instrument_type=instrument_type or self.instrument_type,
            segment=segment or self.segment,
            exchange=exchange or self.exchange,
            symbol=self.symbol,
            brokerage_cfg=cfg,
            include_dp_charges=include_dp_charges,
        )

    def calculate_charges(
        self,
        quantity: int,
        price: float,
        side: str = "BUY",
        *,
        product_type: Optional[str] = None,
        instrument_type: Optional[str] = None,
        segment: Optional[str] = None,
        exchange: Optional[str] = None,
    ) -> float:
        """Calculates total brokerage + Indian statutory levies (STT/CTT, Txn, SEBI, Stamp, GST)."""
        return self.calculate_breakdown(
            quantity=quantity,
            price=price,
            side=side,
            product_type=product_type,
            instrument_type=instrument_type,
            segment=segment,
            exchange=exchange,
        ).total_charges
