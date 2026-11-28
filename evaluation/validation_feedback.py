"""Optional explicit explanation from a trusted local validator.

Legacy validators return bool. This object has the same truth value as its
valid flag, so the existing judge and other boolean callers keep their rules.
"""
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    reason: Optional[str] = None

    def __post_init__(self):
        if type(self.valid) is not bool:
            raise TypeError("valid must be bool")
        if self.reason is not None and not isinstance(self.reason, str):
            raise TypeError("reason must be text or None")

    def __bool__(self):
        return self.valid


def explicit_reason(value):
    """Only opt-in, explicit reasons; never infer a failed constraint."""
    if isinstance(value, ValidationResult) and not value.valid:
        return (value.reason or "").strip()[:240] or None
    return None
