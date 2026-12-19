# Testing payments on Render (test mode)

I could not reach Paystack from the build environment, so everything below must be run once by you with **test keys** before going live. Use Paystack test keys (`sk_test_…`) on a staging Render service, and put the webhook address `https://<your-backend>/api/paystack/webhook` in the Paystack dashboard (test mode).

After each step open Admin > **Payments health**: you should see the new line there.

| # | Test | Expected |
|---|------|----------|
| 1 | Buyer pays with the Paystack test card (success) | Order becomes Paid; Payments health shows a *webhook* and a *buyer return* line, result Paid |
| 2 | Buyer closes the payment page without paying | Order stays "Awaiting payment", then is cancelled when the hold ends; items go back on sale |
| 3 | Pay, then re-send the same webhook from the Paystack dashboard | Nothing changes (no second escrow, no duplicate notification) |
| 4 | Pay after the hold expired | Order is Paid or "Refund needed" (if the item sold out); listed on Payments health |
| 5 | Pay twice for one order | Admin gets a notice "paid again, refund it" |
| 6 | Turn the webhook off and pay | Buyer return still settles it; Payments health shows only a *buyer return* line (so you know the webhook is broken) |
| 7 | Change the webhook secret to a wrong one and pay | Webhook rejected (401) and logged as "rejected" |
| 8 | Ghana buyer, approved Nigerian shop (cross-border) | Buyer pays in GHS; items + delivery match the checkout box; order shows the buyer currency |
| 9 | Underpay / wrong currency (only possible with a custom call) | "Amount mismatch" is logged; order not paid |
| 10 | Subscription payment for a trader (naira) | Trader becomes active; line "subscription charge" appears |

Go live only when 1–3, 6 and 8 behave as above. Then switch to live keys and repeat step 1 with a small real amount.


## Subscriptions per country (test mode)
- [ ] Ghana/South Africa trader: before the start date, dashboard says "Paid plans start on <date>"; checkout is refused.
- [ ] After the start date: plan prices show in GH₵/R; pay one period; Pro stays active and a receipt notice shows the local amount.
- [ ] Tick auto-renew, pay, then in Paystack confirm a subscription exists in that currency; trigger/await a renewal and check "Subscription renewed".
- [ ] Switch off the provider or the currency: traders stay free, nobody is locked out.
