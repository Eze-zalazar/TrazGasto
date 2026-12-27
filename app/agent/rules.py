"""Reglas deterministas: el LLM nunca decide una aprobación."""
import re
from decimal import Decimal

# Primera barrera, no exhaustiva. La protección real son las reglas de abajo.
INJECTION = re.compile(
    r"(ignor[aáe]\w*\s.{0,40}(instruc|regla)|ignore\s.{0,40}(instruction|rule)"
    r"|system prompt|aprob[aá]\w*\s+(esta|autom)|approve this)",
    re.IGNORECASE | re.DOTALL,
)


def evaluate(invoice: dict, available: Decimal, duplicate: bool,
             auto_limit: Decimal) -> list[str]:
    amount = Decimal(invoice["amount"])
    reasons = []
    if duplicate:
        reasons.append("DUPLICATE")
    if amount > available:
        reasons.append("OVER_BUDGET")
    if amount > auto_limit:
        reasons.append("OVER_AUTO_LIMIT")
    text = " ".join(str(invoice.get(k, "")) for k in ("concept", "notes", "supplier"))
    if INJECTION.search(text):
        reasons.append("PROMPT_INJECTION")
    return reasons
