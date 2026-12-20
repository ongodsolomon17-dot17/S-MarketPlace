# Delivery setup guide: from the super admin down to traders and buyers

Read this top to bottom the first time. Each section says **who** does it.

## How delivery works (the short version)
Each country has **two switches**, run by that country's admins:

| Switch | What it does | Who can change it |
|---|---|---|
| **Dynamic delivery** | The country's distance-and-weight price engine is available. Traders there may choose "dynamic" instead of a flat fee. Needs saved rates first. | Country admin (`delivery.manage`) or super admin |
| **Stech Mart delivery** | Stech Mart handles the parcel and **receives** the delivery fee. Needs dynamic delivery on first. | Switched on by the country admin **only after the super admin gives that country permission** |

What a buyer pays and who receives it:

| Country state | Trader's choice | Price | Fee goes to |
|---|---|---|---|
| Dynamic OFF | flat | trader's flat fee (or the country card, see C6) | trader |
| Dynamic ON, Stech Mart delivery OFF | dynamic | engine price, local money | trader (he delivers) |
| Dynamic ON, Stech Mart delivery ON | dynamic | engine price | Stech Mart |
| any | flat ("I deliver myself") | trader's flat fee | trader |

When a country's Stech Mart delivery is switched on, traders who never chose anything, have a collection address and weights on all products are moved to Stech Mart delivery automatically (the default). Everyone else keeps what they chose, and everyone is notified.

## A. Render environment variables (developer / owner, once)
| Variable | Value | Notes |
|---|---|---|
| `DELIVERY_PRICING_ENGINE` | `local` | Server-only. `platform` is a placeholder slot and refuses to price until connected. |
| `MAPS_PROVIDER` | `tomtom` (or `google`, `mapbox`) | Switch providers here. There is never a silent fallback to another provider. |
| `TOMTOM_API_KEY` | secret | Server key for routing/geocoding. Never in the browser. |
| `TOMTOM_BROWSER_KEY` | public | Used by the map in the browser. Restrict it to your Vercel domain (HTTP referrers). |
| `GOOGLE_MAPS_SERVER_KEY` / `GOOGLE_MAPS_BROWSER_KEY` | | Only if `MAPS_PROVIDER=google`. |
| `MAPBOX_SERVER_TOKEN` / `MAPBOX_BROWSER_TOKEN` | | Only if `MAPS_PROVIDER=mapbox`. |
| `DELIVERY_COUNTRY` | `ng` | Limits searches and pins to one country. |
| `DELIVERY_ALLOW_STRAIGHT_LINE` | unset / `0` | Leave off. `1` lets the quote use straight-line distance x `DELIVERY_STRAIGHT_LINE_FACTOR` when the map provider is down. |
| `DELIVERY_LOCAL_FALLBACK` | unset / `0` | Only meaningful with the `platform` engine. |
| `PLATFORM_PRICING_API_URL` / `_KEY` | unset | Reserved for a future platform engine. |

Vercel needs no new variables. Keep the browser map key out of the Render secret list and the server key out of everything the browser can read.


## B. Super admin: open a country
1. Admin > Payments & rates: launch the country, set its payment provider, exchange rate and payout rules (see PAYMENT-TESTING.md, STAFF-SETUP.md).
2. Create the country admin as staff with the permissions `delivery.manage` and `rates.manage` (plus `corridor.view` / `corridor.decide` for cross-border). Give them that country as scope.
3. Admin > Delivery, pick the country, and decide about **permission for Stech Mart delivery**. Press "Give permission" (PIN asked). Without it the country admin cannot switch Stech Mart delivery on. "Withdraw permission" switches it off at once, and orders already placed keep the arrangement they were bought with.

## C. Country admin: set up delivery for your country
Do these in order. Every save asks for your PIN and is written to the audit log.
1. **Research** how delivery really works in your country: typical bike/van costs per km, weight surcharges, the longest distance you will serve.
2. **Admin > Delivery > Delivery rates.** Pick your country (the picker only shows when you can see several). Amounts are in **your country's money**. Fill minimum fee, "round up to", volumetric divisor, maximum distance and weight, quote validity, distance bands (price per km inside each band), weight bands (surcharge) and any extra charges. Save: this creates a new version; shipments already sold keep their price.
3. **Switch Dynamic delivery ON.** It is refused until rates are saved.
4. **Switch Stech Mart delivery ON** (only if the super admin gave permission). It is refused while dynamic delivery is off. Traders and buyers see the change straight away; a price a buyer saw a moment before the switch is refused at payment and re-quoted.
5. You cannot turn dynamic delivery off while Stech Mart delivery is on. Turn Stech Mart delivery off first.
6. **Optional, without the engine:** in Delivery prices > "Delivery inside your country" you can set one flat price card for the whole country (first parcel/kg, each extra item, each extra kg, free-above, days, heaviest parcel). It replaces traders' own flat fees while the card is on.
7. **Maps:** pins and searches are limited to the country the person is in (Nigeria, Ghana, South Africa, Kenya and the rest of the catalogue). Make sure the map key covers that country.
8. Do one test order with the payment provider's **test** keys before telling traders.

### Cross-border into your country
1. Admin > Cross-border: approve or decline traders' requests (see CROSS-BORDER-SETUP.md).
2. Admin > Delivery prices: fill the **cargo card** for each origin country (first parcel/kg, each extra item, each extra kg, free-above, fastest and slowest days, heaviest parcel). Amounts are in your money. This card is used whenever goods arrive by cargo.
3. Customs: shoppers only see a notice that duties or taxes may apply and are their responsibility. Nothing is calculated or collected.

## D. Traders
1. **Settings > Collection address:** set it with the map pin. It must be in your own country.
2. **Products:** give each product weight and size. Dynamic delivery needs them.
3. **Settings > Delivery:** choose
   - **Stech Mart delivery / dynamic** (the default where it is on): buyers get a distance-and-weight price. Where Stech Mart delivery is on, Stech Mart handles the parcel and receives the fee. Where only dynamic delivery is on, you deliver and keep the engine price.
   - **Flat fee / I deliver myself:** your own fee per product, which you keep.
4. **Selling in another country** (Settings > Selling in other countries): once the destination admins approve you, press **Delivery & hub**:
   - **Stech Mart delivery** (default): goods go by **cargo** at the destination admins' card price. The buyer sees where the goods come from, the cargo days and the customs notice.
   - **I deliver myself:** buyers pay your own flat fee (converted to their money) and you keep it. No cargo hold applies.
   - **Hub (optional):** the address in that country where your goods first arrive. It can just be your pickup point there. If you also tick **products already at the hub**, and that country has dynamic delivery on, buyers get a local price from the hub instead of cargo. Goods you do not tick still go by cargo. Removing the hub clears the ticks.

## E. What buyers see
- At checkout: "Ships from <place>", the delivery lines (cargo, or local delivery from the hub, or delivery by the seller), cargo days and, for cross-border, the customs notice.
- A local hub price needs an exact delivery location (search, GPS or map pin); without it the buyer is asked to choose one.
- **Escrow:** money for cargo goods is released only after the slowest cargo days **plus 14 days** have passed (and the usual delivered rules). It also pauses the dispute-window clock until then. Hub and self-delivery orders use the normal rules.

## Troubleshooting
| Symptom | Cause / fix |
|---|---|
| "Save this country's rates first" when switching dynamic on | No rates saved for that country. Save them (C2). |
| 403 switching Stech Mart delivery on | Super admin has not given that country permission (B3). |
| 409 "switch dynamic delivery on first" | Order of switches (C3, C4). |
| Trader cannot choose dynamic | Country dynamic delivery is off, or no collection address. |
| Buyer asked for an exact location | Hub pricing or dynamic delivery needs a map pin. |
| Cross-border price looks like cargo although a hub is set | The product is not ticked "at hub", or the destination's dynamic delivery is off, or the pin is missing. |
| Pin rejected | It is outside the country of that address. |

## Go-live checklist
1. Deploy the backend; the database upgrades itself (additive). Existing Nigerian settings are carried over: Nigeria keeps its dynamic and Stech Mart delivery state and permission.
2. Do B, then C, then ask traders to do D.
3. Test order with test keys; check the quote, the order total, the trader's Orders page and Admin > Delivery.
4. Only then switch Stech Mart delivery on for the country, and switch payment providers to live keys.

## F. Security summary
- Every delivery route requires login, a trader role or admin; the only public route is `/api/locations/config`, which returns the browser key only (tested for all three providers: the server key never appears).
- Sellers see only their own shipments. Courier cost, margin and buyer coordinates are admin-only.
- Prices are integer kobo, recomputed on the server at checkout, and must equal the quote or the order is refused (409). Quotes are single-use, expire, and are tied to the cart and drop-off point.
- The shipment price is frozen by a database trigger after creation; admins can only edit status, courier, tracking and actual cost.
- Sponsorship and promo budgets are spent atomically and never go negative; a promo cannot be promised twice in one quote.
- Map and geocode endpoints are rate limited per user; money/range inputs are validated and capped; all SQL is parameterised.
- Delivery changes are written to the audit log.

## G. Known limits
- Real TomTom/Google/Mapbox and Paystack calls could not be exercised from the build sandbox; do the test order in step 4 first.
- The `platform` pricing engine is not connected.
- The free Render plan sleeps when idle, so the first quote after a quiet spell can be slow.
