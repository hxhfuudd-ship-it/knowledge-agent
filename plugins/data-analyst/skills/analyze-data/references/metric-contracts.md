# Metric Contracts

Define every decision-critical metric with this compact contract:

```text
Metric name:
Business question:
Numerator:
Denominator:
Population and filters:
Time field and time zone:
Grain:
Unit:
Source:
Known exclusions:
```

## Comparison contract

For every change or comparison, also state:

- current and baseline periods;
- absolute change and relative change;
- whether periods are complete and equal length;
- whether population, product mix, or currency changed;
- whether a zero or negative baseline makes percentage change invalid.

## Project metric defaults

Use these only after confirming the project data dictionary is the intended source:

- GMV: sum of `orders.total_amount` for `orders.status = '已完成'`.
- Average order value: GMV divided by completed-order count.
- Cancellation rate: cancelled-order count divided by all-order count.
- Repurchase rate: customers with at least two completed orders divided by the defined customer population. Confirm whether the population means all customers or customers with at least one completed order before calculating.
