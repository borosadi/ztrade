"""Transport policy for the pinned alpaca-py clients."""

from alpaca.data.historical import NewsClient, StockHistoricalDataClient
from alpaca.trading.client import TradingClient


class _RequestPolicy:
    def _one_request(self, method, url, opts, retry):
        # Only GETs may use SDK transient retries. Mutations recover by client order ID.
        return super()._one_request(
            method, url, {**opts, "timeout": (5, 20)}, retry if method.upper() == "GET" else 0
        )


class StockClient(_RequestPolicy, StockHistoricalDataClient):
    pass


class EquityNewsClient(_RequestPolicy, NewsClient):
    pass


class PaperTradingClient(_RequestPolicy, TradingClient):
    pass
