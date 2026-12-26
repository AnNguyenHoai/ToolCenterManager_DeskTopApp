"""Stands in for WalletService where a test does not look at the opening balance."""


class NoOpening:
    def get_opening(self, period_start):
        return None
