from typing import Literal, TypedDict

Decision = Literal["APPROVED", "REJECTED", "PENDING"]


class AgentState(TypedDict, total=False):
    invoice: dict            # Invoice.model_dump(mode="json")
    available_budget: str    # Decimal como texto
    is_duplicate: bool
    duplicate_match: dict | None
    reasons: list[str]       # motivos para pedir revisión humana
    decision: Decision
    reviewer_comment: str
