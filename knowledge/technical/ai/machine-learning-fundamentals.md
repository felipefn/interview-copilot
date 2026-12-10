+++
title = "Machine Learning Fundamentals"
source = "https://scikit-learn.org/stable/common_pitfalls.html"
version = "scikit-learn stable pipeline API; select the documented release used by training"
verified = "2026-12-09"
+++

# Machine Learning Fundamentals

## Generalization and leakage

Define the target, available features, and unit of prediction before training. Establish a simple baseline such as class frequency or a regularized linear model. Split data to reflect production: chronological splits for forecasting, group splits for correlated subjects, and stratification when class balance and independence permit. Fit scaling, imputation, feature selection, and resampling inside each training fold. Otherwise evaluation can include information from held-out examples.

## Metrics, operating points, and reproducibility

Pick metrics that reflect decisions. For rare positives, inspect precision and recall at a useful threshold plus a precision-recall summary. Compare a model's probability estimates with observed outcomes when decisions depend on probabilities. Examine performance across cohorts and uncertainty in small slices. Version preprocessing alongside the model because feature definitions, fitted parameters, and threshold rules form one serving contract.

```python
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

pipeline = make_pipeline(StandardScaler(), LogisticRegression())
pipeline.fit(X_train, y_train)
positive_probability = pipeline.predict_proba(X_val)[:, 1]
```

The example assumes dense numeric features, labels 0 and 1, and a split prepared before fitting. Select operating thresholds on validation data and reserve a final test set for evaluation.

## Tests for training and serving

Check schema, missing values, label timing, and train/serve feature parity. A leakage regression can assert that one entity never crosses group partitions and that features use timestamps earlier than the prediction point. Compare model and baseline on each critical slice with confidence intervals or repeated folds where appropriate. Monitor distribution and performance drift after deployment, and track label delay before attributing a change to model degradation.

See [scikit-learn scoring documentation](https://scikit-learn.org/stable/modules/model_evaluation.html).
