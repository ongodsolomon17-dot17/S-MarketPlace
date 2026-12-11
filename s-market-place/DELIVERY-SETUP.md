# Dynamic delivery: setup, go-live and safety notes

## 1. Render environment variables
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

## 2. Go-live checklist (in this order)
1. Deploy the backend. The database upgrades itself at start-up (all changes are additive).
2. Admin, Delivery tab: save the **delivery rates** (distance bands, weight bands, minimum fee, limits). With no rates saved, dynamic delivery is refused.
3. Sellers who want dynamic delivery: Settings, set the pickup address (pin on the map), set product weights/sizes, choose "dynamic" delivery. On each product, "Delivery fee" = buyer pays a distance-and-weight price; "Free delivery" = free to the buyer and the seller covers its share. Sellers who do nothing keep flat fees.
4. Place a test order as a buyer with Paystack **test** keys. Check: the quote, the order total, the shipment on the seller's Orders page, and the shipment in Admin, Delivery.
5. Only then switch **Stech Mart delivery ON** in the admin Delivery tab. It defaults to OFF (sellers deliver and are credited the fee).
6. Switch Paystack to live keys when ready.

## 3. Security review summary
- Every delivery route requires login, a trader role or admin; the only public route is `/api/locations/config`, which returns the browser key only (tested for all three providers: the server key never appears).
- Sellers see only their own shipments. Courier cost, margin and buyer coordinates are admin-only.
- Prices are integer kobo, recomputed on the server at checkout, and must equal the quote or the order is refused (409). Quotes are single-use, expire, and are tied to the cart and drop-off point.
- The shipment price is frozen by a database trigger after creation; admins can only edit status, courier, tracking and actual cost.
- Sponsorship and promo budgets are spent atomically and never go negative; a promo cannot be promised twice in one quote.
- Map and geocode endpoints are rate limited per user; money/range inputs are validated and capped; all SQL is parameterised.
- Delivery changes are written to the audit log.

## 4. Known limits
- Real TomTom/Google/Mapbox and Paystack calls could not be exercised from the build sandbox; do the test order in step 4 first.
- The `platform` pricing engine is not connected.
- The free Render plan sleeps when idle, so the first quote after a quiet spell can be slow.
