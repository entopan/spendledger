from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ProviderAccount:
    provider_account_id: str
    name: str
    mask: str
    type: str       # "credit" | "depository"
    subtype: str    # "credit card" | "checking"
    current_balance: float


@dataclass
class ProviderInstitution:
    provider_institution_id: str
    name: str
    tagline: str
    accent_color: str
    accounts: list[ProviderAccount]


@dataclass
class ProviderTransaction:
    provider_tx_id: str
    provider_account_id: str
    date: str
    posted_date: str | None
    merchant_name: str
    raw_description: str
    amount: float                       # Positive = outflow (Plaid convention)
    payment_channel: str                # "card" | "zelle" | "venmo" | "check" | "ach" | "other"
    suggested_category: str             # Category name hint (e.g., "Groceries")
    bank_category_code: str = ""        # Original bank MCC / code (e.g., "5411", "ZELLE", "CHK")
    bank_category_label: str = ""       # Original bank/Plaid category label (e.g., "FOOD_AND_DRINK_GROCERIES")
    initial_confidence: int | None = None  # Optional 0..100 reliability hint from provider
    is_pending: bool = False
    is_transfer: bool = False
    pending_transaction_id: str | None = None


@dataclass
class ProviderSyncBatch:
    added: list[ProviderTransaction] = field(default_factory=list)
    modified: list[ProviderTransaction] = field(default_factory=list)
    removed_ids: list[str] = field(default_factory=list)
    next_cursor: str = ""
    updated_balances: dict[str, float] = field(default_factory=dict)


class BankSyncProvider(ABC):
    """Plaid-shaped bank sync abstraction."""

    provider_type: str = "mock"

    @abstractmethod
    def list_available_institutions(self) -> list[ProviderInstitution]:
        """Return institutions available to connect."""

    @abstractmethod
    def get_institution(self, provider_institution_id: str) -> ProviderInstitution | None:
        """Look up a single institution by provider ID."""

    @abstractmethod
    def sync_transactions(
        self,
        provider_institution_id: str,
        selected_account_ids: list[str],
        cursor: str | None,
    ) -> ProviderSyncBatch:
        """Fetch added, modified, and removed transactions since cursor."""
