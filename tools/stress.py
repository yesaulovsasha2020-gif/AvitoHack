"""Small reusable stress loop; generators yield stdin strings."""
from itertools import islice


def stress_test(tests, try_test, *, max_tests=1000):
    for test_input in islice(tests, max_tests):
        result = try_test(test_input)
        if result["status"] in ("verified", "budget_exceeded"):
            return result
    return {"status": "not_found"}
