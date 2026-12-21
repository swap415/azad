# Does Elo predict performance on new inputs?

Call `azad.prediction.validate_forecast(rows, seed=7)` on a [matched set of results](analysis.md).

- Use at least two solutions and two cases per size. Smaller samples return `{"status": "insufficient"}`. Malformed or unmatched rows raise an error.
- Hold out 20% of case IDs per size, rounded up. Keep each case's solutions, modes and repeats together.
- Record the seed, test IDs and split sizes. Fit each mode on training cases alone.

## Predict A's points against B

| Forecast | Prediction |
|---|---|
| `elo` | `1 / (1 + 10 ** ((rating_B - rating_A) / 400))` |
| `mean_latency` | 1 if A has lower bucket-balanced mean training time, 0 if higher, 0.5 on an exact tie |
| `chance` | 0.5 |

## Compare forecasts

- Score held-out matches by time and memory. Wins earn 1, draws 0.5 and losses 0.
- Brier error is `(prediction - points) ** 2`. Average within each pair and size, then weight pairs and sizes equally. Lower is better.
- Read warm results from `result["modes"]["warm"]["brier"]`.
- Fix the seed before measuring. Confirm on fresh inputs. A single split can mislead when pairs share opponents, case IDs repeat inputs or ties dominate.
