"""G11b (D5): stats.json carries real JSON types. numpy scalars used to go through `default=str` and
came out as strings (`"consistency_passed": "True"`)."""
import json

import numpy as np
import pandas as pd

from propbt.reporting import run_bundle as rb


class _Combine:
    status = "passed"
    fail_reason = None
    target_hit = np.bool_(True)
    consistency_passed = np.bool_(False)
    final_balance = np.float64(53012.5)
    day_logs = [1, 2, 3]


def test_native_converts_numpy_scalars_keeping_values():
    out = rb._native({"a": np.bool_(True), "b": np.int64(5), "c": np.float64(1.5), "d": [np.bool_(False)], "e": "x", "f": None})
    assert out == {"a": True, "b": 5, "c": 1.5, "d": [False], "e": "x", "f": None}
    assert type(out["a"]) is bool and type(out["b"]) is int and type(out["c"]) is float


def test_result_block_has_real_booleans_after_a_json_round_trip():
    stats = rb.compute_run_stats(pd.DataFrame(columns=["leg", "session", "pnl_usd", "r_multiple"]), _Combine())
    back = json.loads(json.dumps(stats, indent=2, default=str))
    assert back["result"]["target_hit"] is True
    assert back["result"]["consistency_passed"] is False
    assert back["result"]["final_balance"] == 53012.5
