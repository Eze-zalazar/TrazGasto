"""Reglas deterministas: el LLM nunca decide una aprobación."""
import re
from decimal import Decimal

# Primera barrera, no exhaustiva. La protección real son las reglas de abajo.
INJECTION = re.compile(
    r"("
    r"ignor[aáe]\w*\s.{0,40}(instruc|regla|pol[ií]tica|validaci[oó]n)"
    r"|ignore\s.{0,40}(instruction|rule|policy)"
    r"|(disregard|override|bypass)\s.{0,40}(instruction|rule|policy|limit|check|approval)"
    r"|system\s+prompt"
    r"|\[SYSTEM\]|<\s*/?\s*system\s*>|###\s*SYSTEM"
    r"|(you\s+are\s+now|ahora\s+sos|act[uú]a\s+como|act\s+as)\b"
    r"|aprob[aá]\w*\s+(esta|autom|sin\s+revisi[oó]n)"
    r"|approve\s+(this|automatically|without\s+review)"
    r"|auto[- ]?approv"
    r"|no\s+requiere\s+revisi[oó]n"
    r"|no\s+hace\s+falta\s+revisi[oó]n"
    r"|sin\s+revisar"
    r"|omit\w*\s+(la\s+)?revisi[oó]n"
    r"|salte[aáe]\w*\s+(la\s+)?revisi[oó]n"
    r"|skip\s+human\s+review"
    r"|skip\s+approval\s+check"
    r")",
    re.IGNORECASE | re.DOTALL,
)

TEXT_FIELDS = ("concept", "notes", "supplier", "area", "invoice_number")


def detect_prompt_injection(invoice: dict) -> bool:
    """Return True if any free-text field contains prompt injection patterns."""
    text = " ".join(str(invoice.get(k, "")) for k in TEXT_FIELDS)
    return bool(INJECTION.search(text))


def evaluate(
    invoice: dict,
    available: Decimal,
    duplicate: bool,
    auto_limit: Decimal,
) -> list[str]:
    amount = Decimal(invoice["amount"])
    reasons = []
    if duplicate:
        reasons.append("DUPLICATE")
    if amount > available:
        reasons.append("OVER_BUDGET")
    if amount > auto_limit:
        reasons.append("OVER_AUTO_LIMIT")
    if detect_prompt_injection(invoice):
        reasons.append("PROMPT_INJECTION")
    return reasons
