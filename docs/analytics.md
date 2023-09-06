# Analytics and ML-lite

Every statistic here is implemented from scratch on the standard
library -- no third-party dependency, seeded randomness, and
degenerate data refused loudly rather than smoothed over.

Cohorts (`cohort`) group customers by first contract, first invoice
or creation month/quarter and report retention and revenue matrices
with a weighted curve; runs persist so a matrix can be re-read as
judged. Anomaly detection (`anomaly`) flags operational series with
robust statistics -- median/MAD modified z-scores, IQR fences and
EWMA control limits -- over supplied points or series extracted from
deliveries, invoices, payments, meters and KPI snapshots, each flag
naming its reason.

Price elasticity (`elasticity`) is log-log ordinary least squares
with standard error, t, p, confidence interval and R-squared, from
supplied points or invoice lines grouped by unit price; a positive
slope is called out, not hidden. Churn and piece-loss prediction
(`predict`) trains logistic regression from scratch -- stratified
seeded split, train-only standardisation, gradient descent with L2
-- over behaviour features, reporting AUC, confusion and
precision/recall with coefficient odds-ratios and per-customer
explanations. The churn label is a documented current-state proxy;
label components are excluded from the features.

Experiments (`experiment`) register operational changes with
deterministic hash assignment, observations that derive their
variant from the assignment, and decision reports with effect,
confidence interval, p-value, effect size and achieved power,
plus sample-size planning before anything runs.
