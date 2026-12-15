"""fizbench — capability, telemetry, and calibration benchmarks for LLM endpoints.

Quick start:

    from fizbench.areas import ds4_eval
    from fizbench.runner import run_case

    cases = ds4_eval.load_ds4_eval_cases()
    rows = [run_case(url="http://localhost:8080", case=c, model="default")
            for c in cases]

Or via CLI:

    fizbench --url http://localhost:8080 --areas ds4-eval --model default

The package vendors evaluation fixtures from upstream MIT-licensed
projects (antirez/ds4, openai/human-eval, antoinezambelli/forge). See
NOTICE for attribution.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("fizbench")
except PackageNotFoundError:
    __version__ = "0.3.0"
