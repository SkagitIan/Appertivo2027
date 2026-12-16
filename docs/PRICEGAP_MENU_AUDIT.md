# PriceGap menu and comparison audit

16 December 2026 · Railway development · Stored comparisons and source spot checks

## Findings

The three development restaurants with a completed model pass had 62 dishes with comparison results. The presence of a prior model pass does not establish which matching method is active for today's menus. Results below describe the development snapshot before the local fixes.

| Restaurant | Menu ID | Numeric prices / items | Compared dishes | Medians inconsistent with displayed numeric prices |
| --- | ---: | ---: | ---: | ---: |
| cob + cork | 161 | 73 / 80 | 26 | 0 |
| Shawn O'Donnell's at the Farmhouse | 29 | 51 / 105 | 18 | 16 |
| Max Dale's Steak Chop House | 28 | 46 / 136 | 18 | 10 |

Counts include beverages, variants and add-ons before filtering. A missing numeric value alone does not prove an extraction error. Some dishes have no posted price. These are development fixtures from real restaurants, not customer conversion metrics.

**How it was checked.** Read the saved comparison output and recompute each median using decimal arithmetic over the listed, non-null prices. For 26 dishes the displayed list did not reproduce the summary. The ingredient fallback used a median of venue medians while returning a separate list capped at 12 entries, including repeat venues and missing prices. The interactive sheet used the displayed prices. Both calculations could therefore differ without either having a rounding bug.

**Source checks.** Compared named food items against stored website text at their cited URLs and one public [cob + cork PDF](https://www.cobandcork.com/_files/ugd/7a03f7_ebca51e63ca74b21ab63f38ed51380e0.pdf). Examples include the $28 traditional and $30 Jaeger schnitzels, $29 fried chicken and $39 Blackthorn salmon. [Max Dale's food menu](https://maxdales.com/food-menu) supported the stored $20 calamari, $27 chicken Marsala and $35 black cod. [Shawn O'Donnell's breakfast](https://www.shawnodonnells.com/menu?menu=breakfast-menu-2) showed three $18.99 dishes missing numeric prices (Corned Beef Hash, Paddy’s Scramble and Dublin Scramble). Irish Soda Farls & Gravy had a $15.59 base price and a $5.79 two-egg option. The extraction used the latter as the minimum.

## Changes and limits

- The fallback now uses the same one-priced-dish-per-venue calculation as the model path. It checks names, preparation, serving role and stated weight. Corned Beef Benedict vs Steak & Eggs and Reuben Egg Rolls vs French Dip were rejected in replay. Existing owner approval logic stays intact.
- PriceGap reads the explicit base amount in the observed “$15.59; Add …” format. No stored prices were rewritten. Staff menu audits flag possible amounts near unpriced items in saved text. A nearby amount is a lead to verify, never an automatic correction.
- An offline replay of the 36 displayed candidate lists at the two affected restaurants retained 25 dishes and 85 rival prices. Every retained median agreed with the prices shown and each venue appeared once per dish. This replay used only previously displayed names and prices, with no full descriptions, categories, hidden candidates or new provider calls. It measures arithmetic consistency, not a match accuracy rate. The tradeoff is fewer comparisons.
- Remaining risks include portions (two vs three pieces), preparation differences, variants and text missing from PDFs. Review both accepted and rejected matches with each owner. Repeat the check on full stored menus after deployment, including sparse markets. Do not promise a precision percentage from this sample.

## Staff workflow

At /staff/ choose a signup window. Each percentage uses all non-staff signups in the window as denominator. Connected means an owner membership with a linked venue. Scans count distinct initiators of full discovery runs. Finished includes partial. Paid means an applied paid checkout for an organization the user owns, even if access later expires. A purchase may precede scanning. Staff test accounts are excluded, ordinary test users are not automatically identifiable.

Saw matches and empty results count distinct users served those outcomes, starting with deployment. They cannot reconstruct historical page views or prove an owner read a match. Empty and failed counts may overlap with eventual success. No client click tracking is required for these counts.

Each thumb rates a specific price pair. The latest vote per owner and pair wins. The staff dashboard shows eight recent flags for the selected cohort with links to the restaurant's menu audit. Votes do not remove dishes, change prices, train a model or trigger provider calls.
