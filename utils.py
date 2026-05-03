import re
import unicodedata
from typing import Optional


def normalize_text(text: str) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    return text.lower().strip()


def normalize_phone(phone: str) -> str:
    if not phone:
        return ""
    digits = re.sub(r"[^\d+]", "", phone)
    # Remove country code +55 if present for local comparison
    digits = re.sub(r"^\+55", "", digits)
    return digits


def lead_identity_key(lead: dict) -> str:
    """Build the same identity key used for in-memory and DB duplicate checks."""
    name_key = normalize_text(lead.get("nome", ""))
    phone_key = normalize_phone(lead.get("telefone", ""))
    addr_key = normalize_text(lead.get("endereco", ""))
    return f"{name_key}|{phone_key or addr_key}" if name_key else ""


_SOCIAL_PATTERNS = re.compile(
    r"(instagram\.com|facebook\.com|fb\.com|@[\w.]+)",
    re.IGNORECASE,
)
_WEBSITE_SKIP = re.compile(
    r"(google\.com|maps\.google|goo\.gl|maps\.app\.goo)",
    re.IGNORECASE,
)


def detect_social_media(page_text: str, website: Optional[str]) -> bool:
    """Return True if any digital presence (website or social) was detected."""
    if website and not _WEBSITE_SKIP.search(website):
        return True
    if page_text and _SOCIAL_PATTERNS.search(page_text):
        return True
    return False


def deduplicate(leads: list[dict]) -> list[dict]:
    """Remove duplicates keyed by normalized (nome + telefone) or (nome + endereco)."""
    seen: set[str] = set()
    unique: list[dict] = []
    for lead in leads:
        key = lead_identity_key(lead)
        if key and key not in seen:
            seen.add(key)
            unique.append(lead)
    return unique
