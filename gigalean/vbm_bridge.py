"""Layer 3: Verified Block Model (VBM) persistent verified-lemma store & upstream retraction cascade bridge."""

from .clm_bridge import (
    CLMVerifiedStore,
    DEFAULT_LEAN_TOOLCHAIN,
    HOSTED_AUTHORITY_POLICY,
    VBMVerifiedStore,
    anonymize_lean_statement,
    extract_structural_signature,
    structural_signature_hash,
)

__all__ = [
    "VBMVerifiedStore",
    "CLMVerifiedStore",
    "DEFAULT_LEAN_TOOLCHAIN",
    "HOSTED_AUTHORITY_POLICY",
    "anonymize_lean_statement",
    "extract_structural_signature",
    "structural_signature_hash",
]
