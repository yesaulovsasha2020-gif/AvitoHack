"""Warm-run latency benchmark for the current sandbox backend."""
import json
from statistics import median
from time import perf_counter

from . import Sandbox


def main():
    code = "#include <iostream>\nint main(){std::cout<<42;}"
    with Sandbox() as pool:
        for language, source in [("cpp", code), ("python", "print(42)")]:
            warm = pool.run(source, language)
            assert warm["status"] == "OK", warm
            samples = []
            for _ in range(20):
                start = perf_counter()
                result = pool.run(source, language)
                samples.append(perf_counter() - start)
                assert result["status"] == "OK" and result["stdout"].strip() == "42", result
            print(json.dumps({"language": language, "runs": len(samples),
                              "median_ms": round(median(samples) * 1000, 2),
                              "total_s": round(sum(samples), 3)}))


if __name__ == "__main__":
    main()
