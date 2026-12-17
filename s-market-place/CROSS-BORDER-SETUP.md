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

## Limits today
Trader payouts, subscriptions and bank list are naira/Paystack only. Admin money totals add different currencies together. Only one origin country per cross-border order.
