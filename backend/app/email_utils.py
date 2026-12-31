"""Email identity normalization (Phase 1D).

Application identity policy (unchanged from prior behavior): surrounding
whitespace is stripped and the address is lowercased. No provider
aliasing — no Gmail dot/plus-address collapsing and no additional Unicode
case folding.

Kept as a tiny pure module (no imports from ``app.*``) so both the service
layer and the repository layer can share one definition without a
repository→service import or any circular dependency.
"""

__all__ = ["normalize_email"]


def normalize_email(email: str) -> str:
    """Return the canonical form of an email address: ``strip().lower()``."""
    return email.strip().lower()
