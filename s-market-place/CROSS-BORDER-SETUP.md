# Setting up countries, payments and cross-border selling

## 1. Payment providers (Render environment variables)
The first provider uses the existing key: `PAYSTACK_SECRET_KEY` (registers "paystack").
Add more in numbered slots:

    PAYMENT_PROVIDER_2=stripe
    PAYMENT_PROVIDER_2_SECRET_KEY=...        (secret, Render only)
    PAYMENT_PROVIDER_2_PUBLIC_KEY=...        (if the provider needs one)
    PAYMENT_PROVIDER_2_WEBHOOK_SECRET=...
    PAYMENT_PROVIDER_2_MERCHANT=...          (e.g. Adyen merchant account)

Redeploy. Admin > **Payments & rates** lists each provider as *Ready*, *Keys missing* or *Adapter not installed*. Today only the Paystack adapter exists; Stripe and Adyen adapters are added when you need them. Keys never reach the browser and nothing falls back to another provider.

## 2. Open a country (super admin, Admin > Payments & rates)
1. **Add a country** from the list (or edit Nigeria).
2. Set currency, symbol, phone code and the **payment provider** for it (only Ready providers can be chosen). A currency cannot change once the country has traders.
3. Tick **Open to shoppers and traders** and save (password + PIN).
4. Add the **Staff** for that country (Admin > Staff) so someone can approve traders and set delivery prices.

## 3. Exchange rates
Admin > Payments & rates > Exchange rates: "1 NGN = 0.01 GHS" with a margin (0–15%) for rate swings and fees. Shoppers see the converted price rounded up. Update rates regularly; a missing rate blocks cross-border selling between those two currencies.

## 4. Delivery prices into a country
The country's admin (or the super admin) opens **Delivery prices** and fills the card for each origin country: first parcel / first kg, each extra item, each extra kg, free-delivery-above, days, heaviest parcel. Amounts are in the destination currency. Until it is set, traders from that origin cannot ask to sell there.

## 5. A trader sells abroad
Settings > Sell in other countries: needs a pickup address (Settings > Pickup address), a plan and the confirmation. The destination country's admins approve, ask, decline, pause or revoke (reply target 72 hours). Declines, pauses and revokes can be appealed from Account standing. Approved shops show to shoppers in that country with "Ships from X".

## 6. What a buyer pays
Items (converted, rounded up) + delivery from the card, charged in the buyer's currency through the buyer country's provider. The admins of the destination country arrange pickup from the trader's pickup address and delivery once an order is paid (they are notified).

## 7. Payouts in a country
Admin > Payments & rates > the country > **Trader payouts**: tick "Traders here can request payouts", set the provider's country name (`ghana`, `south africa`, `kenya`, `nigeria`), the smallest payout, the account-number length, and whether the provider can verify names (leave off if unsure: traders then type the name and admins see a warning). Paystack must be enabled for that country in your Paystack dashboard. Payouts are still paid by your team and marked as paid.

## Limits today
Paid subscriptions run only in Nigeria (traders elsewhere get Pro features free for now). Admin money totals add different currencies together. Only one origin country per cross-border order.


## Paid plans (Pro) per country
1. Make sure the country has a ready payment provider (Payments & rates). On Paystack, enable the country's currency (GHS, ZAR, KES) on your Paystack account first.
2. In **Trader subscriptions** enter the monthly and yearly price in local money, choose the date charging starts (gives traders notice) and tick "Charge traders here for Pro". If the provider rejects the currency you will see an error and nothing changes.
3. Traders get a notice straight away. On the start date their Pro features need a paid plan. Unticking the box returns the country to free.
4. A price change applies to new payments; people already on auto-renew keep their old price until they renew on the new plan.


## Delivery inside a country (price cards)
In **Delivery prices**, each non-Nigerian country has a "Delivery inside your country" card. Fill the prices in local money, set the days and heaviest parcel, tick "Use this card…" and save. Until it is on, traders' own flat fees apply. Free-delivery products stay free. A started kilo counts as a full kilo: 1.5 kg is charged as 2 kg.

## Hubs, cargo and self-delivery (v9.20)
Traders can add a hub address in the destination country, tick products already at the hub, or choose to deliver themselves. Cargo orders hold escrow until the slowest cargo days + 14. See DELIVERY-SETUP.md (sections C and D).
