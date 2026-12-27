"""Stands in for WalletService where a test does not look at the wallet balances."""
from decimal import Decimal

from centermanager.core.wallet import Wallet
from centermanager.dto.wallet_dto import WalletBalanceDTO, WalletPeriodSummaryDTO


class NoOpening:
    def get_opening(self, period_start):
        return None

    def get_period_position(self, *, period_start, period_end):
        cash, bank = (
            WalletBalanceDTO(wallet, None, Decimal("0"), Decimal("0"), None) for wallet in Wallet
        )
        return WalletPeriodSummaryDTO(period_start, period_end, cash, bank)
