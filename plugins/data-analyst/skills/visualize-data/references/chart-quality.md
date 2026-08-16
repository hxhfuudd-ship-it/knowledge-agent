# Chart Quality

## Data integrity

- Match every label to exactly one source value.
- Preserve units and numeric scale.
- Keep time periods in chronological order.
- Disclose filtering, aggregation, top-N selection, and omitted categories.
- Do not silently convert missing values to zero.
- Do not smooth or interpolate unless requested and visibly labeled.

## Presentation

- Write a title that names the metric and comparison, not a conclusion the data cannot prove.
- Keep category labels legible and concise.
- Use consistent decimal precision appropriate to the metric.
- Include the unit in the title, surrounding text, or labels.
- Explain uncertainty or incomplete coverage in adjacent text because the current chart payload cannot encode annotations or confidence intervals.

## Verification

- Compare payload labels and values with the query result before rendering.
- Confirm the tool returned a successful artifact path.
- Open or inspect the artifact when visual QA is available.
- Treat a failed or missing artifact as a failure, not as a completed chart.
