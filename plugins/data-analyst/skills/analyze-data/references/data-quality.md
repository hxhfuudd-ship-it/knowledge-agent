# Data Quality Checks

Run the checks that could change the answer; do not produce a generic checklist dump.

| Risk | Check | Required response |
|---|---|---|
| Missing records | Compare expected and observed coverage by period or group | Disclose gaps; avoid extrapolation unless requested |
| Null values | Count nulls in metric, key, dimension, and date fields | Define whether nulls are excluded, zero-filled, or unknown |
| Duplicates | Test the declared grain or business key | Deduplicate only with an explicit rule |
| Join inflation | Compare row count and control totals before and after joins | Fix the join or aggregate before joining |
| Partial periods | Compare cutoff and completeness across periods | Exclude or label incomplete periods |
| Outliers | Inspect extreme values and source validity | Keep valid extremes; separate data errors |
| Small samples | Report denominator with rates and averages | Avoid strong conclusions from unstable groups |
| Unit mismatch | Check currencies, percentages, and time zones | Normalize or report separately |

Treat a failed quality check as a limitation or stop condition, not as permission to invent a correction.
