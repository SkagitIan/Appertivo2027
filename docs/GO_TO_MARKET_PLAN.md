# PriceGap launch plan

Review date 2026-12-16 · Local branch `pricegap-focus` · [Detailed checklist](GO_TO_MARKET_CHECKLIST.md)

**Recommendation: run a supervised early-access pilot before charging.** The software can demonstrate a menu comparison locally. We have no verified production conversion rate, cost per restaurant, paid purchase or weekly delivery from this review. Treat those as unknowns.

## One offer

PriceGap helps an independent restaurant owner answer “How do my prices compare with the same dishes nearby?” Appertivo is the company. Lead with a real decision, such as checking a sandwich price before printing the next menu.

- **Free entry.** At `/tools/restaurant-competitive-analysis/`, enter two prices for the same dish. PriceGap shows the dollar gap without signup or provider calls. Owners supply both prices. The broader research report remains internal.
- **Activation.** Create an account, select the restaurant, verify the menu and open My Menu. Start a check and inspect the restaurants behind a matching dish. Let the owner reject a poor match. A scan with no comparable dishes needs follow-up.
- **Proposed paid offer.** $30 for 30 days, or $30 monthly with weekly monitoring. Before checkout goes live, decide which scans remain free, explain usage limits and define the remedy for a scan that finds no useful matches.

## Evidence and gaps

| Area | Verified in this review | Needed before release |
| --- | --- | --- |
| Customer experience | Public comparison, owner navigation, early-access pricing, account screens and lifecycle email logic in code. Legacy calculator URLs permanently redirect. | Test signup to first useful match on a phone with real menus. Check thin markets, missing menus and incorrect matches. |
| Billing | Checkout, claims, webhooks, access checks and portal integration exist. Railway development has key and webhook secret variables. | Both PriceGap price IDs are absent in development. Verify Stripe mode, amounts, events, cancellation, failed payments and signed-out claims. |
| Operations | Development has email, Sentry, site URL and operations token settings. Debug off and proxy setting on. A database-aware health endpoint exists. | Verify actual delivery, DNS, Sentry receipt, backups and restore, live worker and a completed weekly email. Railway checks the homepage. Monitor /healthz separately. |
| Growth | Landing page, guides, prospect previews, signup attribution and basic click events exist. | Measure signup through useful result and payment. Development lacks PROSPECTS_POSTAL_ADDRESS. Review consent, sender identity and suppression before outreach. |
| Economics | Check limits and provider logs exist. | Reconcile provider invoices to initial checks, failed attempts and recurring scans. Include unknown prices and retries before claiming margin. |

Railway evidence covers variable presence on `appertivo2027-dev / development / web` only. Deployment revision, production settings, credentials, account balances and customer data were not verified. Never put keys in this document.

## Next work in order

1. **Engineering can prepare the pilot now.** Add a staff-only readout of signups, restaurants connected, first checks started, completed checks with matches, result views and purchases. Separate zero matches, failures and abandonment. Exclude staff and fixtures. Use consent for new browser tracking. Keep menu text and personal details out of analytics.
2. **Product owner chooses the pilot.** Suggested starting point is one town with strong menu coverage. Pick 10–20 independent restaurants and observe 3–5 owners using their own phones. For each, record time to first useful match, missing dishes, disputed comparisons, one decision they could make and willingness to pay $30. Obtain permission before quoting anyone.
3. **Engineering can prepare launch checks.** Add regression cases from reviewed menus, a cost summary, an in-context wrong-price report and a read-only configuration check. Verify email and weekly monitoring with approved test recipients and a provider spend limit. Record outcomes in the checklist.
4. **Product owner approves charging.** Confirm support, tax, refunds, provider terms, privacy and terms of use. Prepare the two Stripe Prices and portal. Test in a separate Stripe test environment first. Adding price IDs can expose buy buttons even when BILLING_ENFORCED is false. Verify webhook delivery and actual access before enabling enforcement.
5. **Review the pilot before widening outreach.** Proceed only when owners can find credible comparisons unaided, support can resolve bad results, and measured costs leave room for support and payment fees. If owners get few matches, improve coverage in that town first.

No purchases, outreach, paid scans, deployments or changes to Railway settings were made during this review.

## Local verification record

Django discovered 774 tests. 772 passed and two optional workflow modules were skipped. The separate workflow pytest run passed 43 tests with deprecation warnings. After final styling and email edits, 87 targeted Django tests passed. System and migration checks were clean.

Chromium checked 12 routes at 390px and 1280px, including the signed-in owner account, empty My Menu and a submitted one-dish comparison. No page-level horizontal overflow or JavaScript errors were detected. The browser blocked external requests. Some navigation icons fell back to text without Google Fonts. Verify font loading and accessibility on a real phone before the pilot.
