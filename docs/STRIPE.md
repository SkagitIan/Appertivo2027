# PriceGap Stripe setup

| Offer | Amount | Test product | Live product |
| --- | --- | --- | --- |
| 30-day pass | $39 USD once | STRIPE_TEST_PROD_MON | STRIPE_PROD_1TIME |
| Monitoring | $29 USD every month | STRIPE_TEST_PROD_SUB | STRIPE_PROD_SUB_ID |

The test product named “Appertivo Test Monthly” actually has the one-time price. Check its display name in Stripe before showing the test Checkout screen to customers.

Use an API key in STRIPE_SECRET_KEY or STRIPE_PRIVATE_KEY. A whsec_ signing secret cannot authenticate API requests. Put the endpoint signing secret in STRIPE_WEBHOOK_SECRET. Development currently uses STRIPE_PRIVATE_KEY. A test key with either sandbox product variable selects only the sandbox catalog. Optional explicit price IDs outside that catalog must match the configured product and offer.

Run `python manage.py check_stripe` in the target environment. It reads active prices without creating transactions. Railway startup checks the product catalog and disables checkout for that start if validation fails. Restart after correcting the catalog. Checkout validates again before creating a session. BILLING_ENFORCED controls access independently of checkout availability.

## Sandbox verification

On 2026-12-16 both Django purchase routes created Stripe test Checkout sessions. We checked the returned line items, currency, modes and totals, then expired the sessions. Separate Stripe API payments with pm_card_visa paid a one-time invoice for the actual pass price and a first monthly invoice for the actual monitoring price. The subscription was canceled and test customer removed. pm_card_chargeDeclined returned card_declined in a separate PaymentIntent test. No card data entered Django.

## Railway development

Stripe test mode sends the five events below to https://web-development-04d2d7c6.up.railway.app/stripe/webhook/. The legacy appertivo.com sandbox endpoint stays disabled. Use the signing secret from the development endpoint only. With the test catalog, Checkout and the portal return to RAILWAY_PUBLIC_DOMAIN when available.

Organization owners can open Stripe from /app/subscription/ to view invoices, update payment methods or confirm cancellation at the end of the billing period. Former customers retain billing history. The default sandbox portal configuration enables those features. Do not send test cards to live mode.

## Before accepting live payments

1. Create a separate live webhook. Use SITE_URL/stripe/webhook/ and subscribe to checkout.session.completed, checkout.session.async_payment_succeeded and customer.subscription.created, updated and deleted. Verify the signing secret against that specific endpoint.
2. Configure the Stripe customer portal with cancellation enabled. Set a return URL for the correct environment.
3. Run the hosted checkout in the sandbox for both offers. Verify the signed-out claim, signed-in account, access period, failed payment, portal cancellation and signed event delivery. Test mode and live mode require separate configuration.
4. Verify live products and prices with a live API key in the live environment. Keep live credentials out of the development workspace.
