# Competitive Analysis - Phase 2 Implementation

## Scope

Phase 2 consumes completed or partial Phase 1 `ResearchJob` records. It does not acquire provider data, make payments, publish customer-facing reports, or run automatically from a page render.

The first analysis step freezes the selected competitor cohort and creates `AnalysisInput` references for eligible menu and review versions. Raw provider content is not copied into the analysis snapshot.

## Data contract

- `AnalysisRun` stores the frozen cohort, observation and review periods, configuration, model/prompt versions, coverage, cost fields, status and validation errors.
- `AnalysisStage` stores independent retryable stages, dependencies, attempts, outputs, coverage, errors and timestamps.
- `Metric` stores typed decimal values, unknown state, numerator/denominator, aggregation method, cohort, units and source references.
- `Finding` stores a domain finding, classification, optional metrics, evidence references, limitations, confidence and validation state.
- `Recommendation` stores an action and rationale separately from findings. It records effort, urgency, prerequisites, validation and proposed measurement. It does not store fabricated ROI.
- `ProductMatch`, `ReviewTopicClassification` and `DemandSignal` retain the intermediate records needed to inspect and reproduce menu, review and unmet-demand results.

## Workflows and formulas

Menu pricing first filters by currency, meal period, category and size, then uses deterministic normalized-term matching. A future configured AI matcher can be injected without changing the stored contract. A comparison price is the base price plus only explicitly selected, applied, required-for-comparison or included modifiers. Menu conflicts and stale versions are excluded. Competitor benchmarks use one comparable summary per restaurant and a median; fewer than three restaurants are labeled pairwise observations, not market medians.

Customer experience deduplicates reviews by provider and external ID, separates rating-only reviews from text sentiment, and records topic sentiment using the versioned eight-topic taxonomy. Topic frequency uses one vote per review per topic. Response rate is responses divided by eligible reviews. Response-time median remains unknown until reliable response timestamps exist.

Unmet demand requires explicit requests in classified review text. A strong opportunity requires at least five unique reviews across two restaurants and confirmed absence in a collected competitor menu set. Smaller samples are hypotheses. Review mentions are never converted into market size or sales estimates.

Operations, marketing, digital visibility, positioning and change stages report observed coverage and limitations. Unknown hours are not treated as closed, missing social access is not treated as inactivity, and Phase 1 current observations are not presented as trends without comparable history.

## Running locally

```powershell
python manage.py migrate
python manage.py run_analysis <research-job-uuid>
python manage.py run_analysis --run <analysis-run-uuid> --no-publish
```

`--enable-ai` explicitly enables bounded review classification through the existing `AIGateway`. The default run uses stored Phase 1 data and deterministic calculations. Tests inject a classifier or mock the gateway; no live provider calls occur in automated tests.

Staff can start an analysis from a completed or partial research job and inspect the frozen cohort, stage attempts, product matches, findings and recommendations at the analysis detail view. The read-only internal tools are `get_analysis_run`, `get_comparable_items`, `get_price_benchmarks`, `get_review_metrics`, `get_demand_signals`, `get_operational_gaps`, `get_findings`, `get_recommendations` and `get_analysis_coverage`.

## Publication and limitations

Validation checks finite numeric values, unknown-versus-zero state, confidence bounds and evidence references. Unsupported findings are downgraded and retained for staff inspection. A run with no valid findings is blocked; a run with some valid findings can publish as partial. Published results are read-only from the analysis tools and can be consumed without new research.

Phase 2 intentionally does not implement billing, public reports, customer-facing recommendations, a broker, production scheduling, historical lifecycle/news collection, or a live Skagit River Brewery acceptance run.
