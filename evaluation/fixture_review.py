"""Independent, offline review of explicitly supplied, labelled fixtures.

No execution, generation, automatic inference of judging rules, score
promotion or archive export. Callers must supply the independently reviewed
input validator and output comparison policy; missing evidence stays unknown.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import math
import re
from typing import Callable, Optional, Sequence

MAX_TEXT = 4_000_000
_NUMERIC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


class UnsupportedNumeric(ValueError):
    """A numeric representation outside the reviewer's resource limits."""


def _number(token):
    """Bound parsing costs; distinguish unsupported from malformed numbers."""
    if len(token) > 256:
        raise UnsupportedNumeric("numeric token exceeds review limit")
    if not _NUMERIC.fullmatch(token):
        raise ValueError("invalid numeric token")
    try:
        value = Decimal(token)
    except InvalidOperation as exc:
        raise ValueError("invalid decimal") from exc
    if not value.is_finite():
        raise ValueError("nonfinite decimal")
    if abs(value.as_tuple().exponent) > 1000:
        raise UnsupportedNumeric("decimal exponent exceeds review limit")
    return Fraction(value)


@dataclass(frozen=True)
class ComparisonPolicy:
    mode: str = "unknown"
    abs_tol: Optional[str] = None
    rel_tol: Optional[str] = None
    checker: Optional[Callable] = None

    def __post_init__(self):
        if self.mode not in ("unknown", "tokens", "numeric", "semantic"):
            raise ValueError("unknown comparison policy")
        if self.mode == "numeric":
            if self.abs_tol is None and self.rel_tol is None:
                raise ValueError("numeric comparison needs an explicit tolerance")
            for tol in (self.abs_tol, self.rel_tol):
                if tol is not None and (not isinstance(tol, str) or _number(tol) < 0):
                    raise ValueError("tolerance must be a nonnegative decimal string")
        elif self.abs_tol is not None or self.rel_tol is not None:
            raise ValueError("tolerances are only for numeric output")
        if self.mode == "semantic":
            if not callable(self.checker):
                raise ValueError("semantic comparison needs an independent checker")
        elif self.checker is not None:
            raise ValueError("checker is only for semantic output")


def _bounded_text(value):
    return isinstance(value, str) and len(value) <= MAX_TEXT


def compare_output(stdin, expected, actual, policy):
    """Return correct, incorrect or unknown, never infer from token differences.

    Numeric mode is for all-numeric output only; mixed structured output must
    use its own independently supplied semantic checker.
    """
    if not _bounded_text(stdin) or not _bounded_text(actual):
        return "unknown"
    if expected is not None and not _bounded_text(expected):
        return "unknown"
    if policy.mode == "unknown":
        return "unknown"
    if policy.mode == "semantic":
        try:
            # A broken checker or an invalid reference is not proof of failure.
            if expected is not None and policy.checker(stdin, expected, expected) is not True:
                return "unknown"
            accepted = policy.checker(stdin, expected, actual)
        except Exception:
            return "unknown"
        return "correct" if accepted is True else "incorrect" if accepted is False else "unknown"
    if expected is None:
        return "unknown"
    a, b = actual.split(), expected.split()
    if policy.mode == "tokens":
        return "correct" if a == b else "incorrect"
    try:
        ref = [_number(x) for x in b]
    except ValueError:
        return "unknown"
    if len(a) != len(b):
        return "incorrect"
    absolute = _number(policy.abs_tol or "0")
    relative = _number(policy.rel_tol or "0")
    try:
        for token, value in zip(a, ref):
            candidate = _number(token)
            if abs(candidate-value) > max(absolute, relative*abs(value)):
                return "incorrect"
    except UnsupportedNumeric:
        return "unknown"
    except ValueError:
        return "incorrect"
    return "correct"


@dataclass(frozen=True)
class FixtureReview:
    input_validity: str
    output_results: tuple
    repeatability: str


def review_fixture(stdin, expected, outputs: Sequence, *, validator=None,
                   policy=ComparisonPolicy()):
    """Review recorded outputs, not programs. Validity is an independent axis.

    Each output must belong to a separately recorded execution of this fixture.
    The caller is responsible for matching the input and execution identities.
    """
    valid = None
    if _bounded_text(stdin) and callable(validator):
        try:
            valid = validator(stdin)
        except Exception:
            pass
    validity = "valid" if valid is True else "invalid" if valid is False else "unknown"
    if validity != "valid":
        return FixtureReview(validity, tuple("unknown" for _ in outputs), "insufficient")
    results = tuple(compare_output(stdin, expected, output, policy) for output in outputs)
    if "correct" in results and "incorrect" in results:
        repeatability = "mixed"
    elif len(results) >= 2 and "unknown" not in results:
        repeatability = "consistent"
    else:
        repeatability = "insufficient"
    return FixtureReview(validity, results, repeatability)


def review_cpu_times(cpu_seconds, limit_seconds):
    """Classify independently recorded CPU measurements; never use wall time.

    None means missing or unusable CPU evidence. At least two measurements
    are required before making a consistent timing classification.
    """
    def finite_nonnegative(v):
        return (type(v) is int and v >= 0) or (type(v) is float and math.isfinite(v) and v >= 0)
    if not finite_nonnegative(limit_seconds) or limit_seconds <= 0:
        raise ValueError("positive finite CPU limit required")
    times = tuple(cpu_seconds)
    if len(times) < 2 or not all(finite_nonnegative(v) for v in times):
        return "insufficient"
    exceeded = tuple(t > limit_seconds for t in times)
    if all(exceeded):
        return "consistently_over"
    if any(exceeded):
        return "mixed"
    return "consistently_within"
