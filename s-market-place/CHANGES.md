## v9.54  (automatic payouts, Phase 2: transfers behind switches, OFF by default)

- **Sending**: a payout the decision engine marked `auto` is sent to the trader's bank through Paystack Transfers (NGN, GHS, ZAR) the moment it is requested. Paystack holds the money (its balance); we send from it.
- **Three switches, all must be on**: `AUTO_PAYOUT_ENABLED=1` on Render, the country's own switch (Payments → Countries → Automatic bank transfers; only the super admin can turn it ON, password + PIN, audit-logged; any limits-admin can turn it OFF at once), and the payout passing every check. Turning it on also requires: provider can send in that currency, payouts open, all four limits set, the provider can check account names, and a clean money check.
- **Safe sequence**: the payout is claimed in the database (status `processing`, unique reference `stech-po-<id>-<attempt>`) and committed before the provider is called; four workers racing send one transfer. If the outcome is unknown (timeout, provider error, duplicate reference) we ask the provider by reference and never send again. Failed, reversed, OTP-required, refused, balance-too-low or lost transfers go back to `requested` as manual review with the reason, admins and the trader are told, and nothing is re-sent automatically. An auto decision older than 30 minutes is not acted on.
- **Webhooks**: `transfer.success / failed / reversed` arrive on the existing signed Paystack webhook, are matched by our reference, and amount and currency must match or nothing changes (admins are alerted). Repeats change nothing. A timed follow-up also asks Paystack about any payout still processing (lost webhooks).
- **Admin/trader views**: new status "Being sent" (admins cannot mark a processing payout paid or declined by hand, so it cannot be paid twice); balances, daily limits and the money check count processing payouts.
- Database: `payouts` gets `bank_code`, `provider`, `provider_reference` (unique), `transfer_code`, `attempts`, `sent_at`, status `processing`. Service worker `stech-mart-v86`.
- Not tested against real Paystack (simulated provider only). Before switching on: enable Transfers on the Paystack account, turn the transfer OTP off for API use, set settlement to manual, whitelist the server IP if Paystack asks, keep enough balance in each payout currency, and run a small live test with a trusted trader.

## v9.53  (automatic payouts, Phase 1: shadow mode, no money moves)

- **Decision engine** (`backend/payout_rules.py`): every payout request is now checked and stored as `auto` (all checks passed) or `manual` with the reasons: amount over the per-payout limit, over the 24-hour limit, bank did not confirm the account name, name does not match the trader, bank account changed in the last 72 hours, no two-step login or verified phone, open dispute, active strike, pending appeal, or a new unverified trader (under 14 days or under 5 completed sales). Anything unknown counts against the payout (fails closed). Nothing is paid automatically yet: admins still pay by hand, but now see "All automatic checks passed" or the list of reasons on each request.
- **Limits per country**: defaults in code (naira countries only): 100,000 per payout for everyone, 300,000 per day for unverified traders, 1,000,000 per day for verified traders (the verified-trader daily figure is a starting value, change it as you like). The super admin or a country admin ("Lead" role, new permission `payout.limits`) can set all four values in their own country's money from Payments → Countries (PIN needed, audit-logged); an empty box returns to the default. A country with no limits and no naira default sends every payout to an admin. "Verified" uses the existing Verified badge.
- **Event trail**: new `payout_events` table (database refuses edits and deletes) records requested / paid / rejected.
- **Money check**: Payouts → Money check, and a daily automatic check that alerts admins if any trader's paid and waiting payouts exceed their released sales or a paid payout has no reference.
- Database: new columns on `country_settings` (4 limits, `auto_payout` switch, off) and `payouts` (`auto_decision`, `review_reasons`), new table `payout_events`. Service worker `stech-mart-v85`.
- Next: Phase 2 (provider transfer layer, webhooks, status polling) behind the `auto_payout` switch.

## v9.52

- **Posting a product, TikTok style**: pressing "Add to my shop" closes the form at once and takes the trader to Listed products, where the new product shows at the top with a progress ring and bar ("Posting… 42%"), a Cancel button, and Retry / Remove if it fails (the typed details are kept). The product only goes live after every picture has uploaded and the product is saved. The list is held in memory, so closing the tab mid-upload loses it; the browser warns before that happens. Editing an existing product works as before. Uploads now report real progress (`apiRequest` accepts `onUploadProgress`).
- **Payout account Verify**: new **Verify account** button shows the account name, bank and masked number before saving. Countries that can look names up show the bank's answer; others show the typed name with a note. A name that does not resemble the trader's own gets a warning (not a block). The Save button stays locked until the person ticks "Yes, this is my account", and any edit resets the check. Backend: `POST /api/trader/payout-account/verify` (traders only, rate limited, saves nothing). Saving still needs the PIN and the existing confirm steps.
- Service worker cache `stech-mart-v84`. No database changes.

## v9.51

- **New opening loader**: the supplied STECH Mart motion (cart, bag, S mark) replaces the old splash; plays once per visit, follows light/dark, skips on reload, never blocks longer than 5s.
- **Upload previews with Replace**: chat pictures, product and deal pictures now show a labelled **Replace** button; dispute evidence (2 photos) and account-appeal evidence show preview cards (enlarge, name, size, **Replace**, **Remove**), with type and 5MB checks before anything is sent.
- **Theme chooser**: Settings → Theme is now a single button that opens a small chooser (Light / Dark / Auto = follow device); the label updates at once and the choice is saved on the device.
- Service worker cache `stech-mart-v83`. No backend or database changes.

## v9.50

- **Opening animation**: the green check from your motion file now draws itself on a ring, then the STECH MART mark settles in. Pure CSS/SVG (no video download), light and dark aware, shown once per visit, leaves as soon as the app has loaded (never later than 4.5 s), respects reduced-motion.
- **Account setup slides** (new `routes/onboarding.py`, `js/onboarding.js`, `css/onboarding.css`): shown right after sign-up. Only what the account still lacks becomes a slide: photo/logo, bio, shop description, shop banner, pickup address, payout account, email and phone verification (the last two only when email/SMS is configured). Every slide has Skip; Next is blurred and disabled until the slide is filled. Pickup and payout slides link to their Settings card, with "check again". A reminder pop-up card (Continue / Later / Don't show again) appears up to twice a day while things are missing; "Don't show again" is saved on the account (`users.onboarding_nag_off`, `POST /api/onboarding/nag-off`). New columns `users.onboarding_pending`, `users.onboarding_skipped`; endpoints `GET /api/onboarding`, `POST /api/onboarding/skip|unskip|finish`.
- **Direction text is a link** (`js/guide-links.js`): "Settings → Profile / Pickup address / Payout account / Delivery pricing / Account", "bank details in Settings" and plain "Settings" in toasts, messages and notes now open that exact Settings card.
- Service worker cache v81.

## v9.49

- **New search bar**: one pill with the field, camera | search button, on the home page and the full-screen search.
- **Search start screen**: back arrow on its own row; Jump-to pills (Categories, Shops, Nearby) with icons; Recent Searches card with Clear and an x on every chip; categories in two rows (4/5/6 per row by screen width) with View All; a **Nearby Shops** strip with cover photo, area pill and rating (falls back to "Shops to explore" when no location is shared; only the area is shown, never an exact pin).
- **Results screen**: pill tabs with icons, "Results for ... (N)" count, **Hot / New / Random** sort menu, a **Related Shops** strip with a dismiss X, and a "Show More Products" button.
- Backend: `/api/search` accepts `sort` (hot, new, random + `seed`) and returns `total`; shop results and `/api/traders` now carry `banner_image`, `rating`, `rating_count` (and area/city on the trader list). No schema change.
- Service worker cache v79.

## v9.48

- Search box container 3px smaller and 2px under the site header; the nav bar's container is now invisible and sits 2px under the search input. Emojis removed from nav buttons.
- Scroll glitch fixed: the bar now docks at exactly its own position (no jump) and then fades out smoothly; scrolling up brings it back.
- Chip row: the chosen chip is always scrolled fully into view (For you no longer stuck half off-screen); mouse wheel and click-drag scroll the row on desktop.
- Shops tab: the marketplace search is replaced by the shop search (sticky); Shops has its own title row.
- Camera (photo search) added to the full-screen search.
- Refresh button is back in its original place and only moves into the nav bar once the bar floats; the stray black icon box is gone. Hot, Communities and Shops each have a working refresh.
- Service worker cache v78.

## v9.47

- **Glass navigation bar** (home): the chip row (For you, Hot, Communities, **Shops**, categories) is now a full-width glass bar touching both screen edges, with the refresh button inside it. The old "Find a trader's shop" button is now the **Shops** chip (same finder, same data). Active chip keeps the blue style.
- **Sticky search**: the search box + photo-search camera stay stuck under the site header while scrolling. The nav bar + refresh button hide when scrolling down and glide back in under the search box when scrolling up (smooth fade/slide, no layout jump, reduced-motion respected). Only the home screen has these bars so far.
- **Ratings on products**: For-you cards now show the rating value (feed query fixed). The enlarged view has a rating button between Collect and Share, e.g. "4.7 (12)"; it opens a pop-up with the latest 3 ratings, **View all**, and an X to close.
- **Replies**: any signed-in user can reply to a rating (2-300 chars, sanitised, 20/hour limit; buyer is notified; authors can delete their own). New table `rating_replies`; endpoints `GET /api/products/<id>/ratings`, `POST /api/ratings/<id>/replies`, `DELETE /api/ratings/replies/<id>`.
- **Faster community search**: area formation throttled (60 s), search rows cached (30 s). Free-tier Render cold starts can still add delay.
- Service worker cache v77.

## v9.46
- Product card: the heart moved to the top-right of the picture as a round button with no count (the count still shows in the enlarged product view, where the like button stays). Where the heart was, the card now shows the product's own rating: one star and the value ("-" until a buyer who received it rates it). Product rating = average of buyers' stars on that product (`rating`, `rating_count` in product data).
- Fixed: the liked heart changed shape (its filled picture was taller than the outline). Both now share one outline.
- Share button is round, and its picture sits 1px inside the border, on the card and in the enlarged view.
- Communities: typing in the area / shop-type search only replaces the results under the box, so the phone keyboard stays up (no more closing and reopening on each letter).
- Service worker cache v76.

## v9.45
- Communities: the main search panel and shop finder are hidden on that tab; the shop-type page now has Shops / Products / Hot here tabs (each searchable).
- Admin > Communities: set how many verified and how many not-yet-verified shops an area needs before its community opens (default 20 and 0; saving re-checks waiting areas). Opening-soon cards show both counts. Not-yet-verified shops with a product now count toward communities.
- Admin: a search box above the tabs filters them by name or keyword (Enter opens the first match).
- Product card: picture is about half the card on phones (150px of ~310px); like, collection and share use the supplied icons (outline icons follow the theme colour, filled red / blue when on).
- Fixed: Wishlist and Collection back arrows ran two handlers and reopened the same screen; the marketplace Refresh button missed taps that landed on its icon (needed a second tap); Chat settings now opens its sheet at once on the first tap instead of waiting for the network.
- Chat: replying (menu or swipe) now opens the keyboard on phones too.
- Service worker cache v75.

## v9.44 - Communities
- New Communities tab (home chip): choose a state, search (forgives typos), see area communities near you, communities still opening (with progress to 20), and every shop type in the state. Shop-type page and area-community page (Shops / Products / Hot here, each with its own search).
- Area communities open by themselves when 20 real shops (verified, not suspended, at least one product) in one area share one category. The system names them from area + category ("Garrison Perfume Community").
- Traders: "Your communities" panel, Join form (with "Fill in with my details"; optional private pin; no error when no map provider), leave, 2 communities each, ask an admin for more. Admin tab "Communities" approves or declines requests (new permission `community.manage`, granted to leads and the super admin).
- Privacy: shoppers only see a shop's area. Address and pin are stored for the trader only and never returned. Each shopper only sees communities of their own country. No group chat.
- DB (created automatically at start): community_members, communities, community_requests.
- Product card: the picture now fills the card's rounded top corners; its bottom corners are less round (14px).
- Service worker cache v74.

## v9.43
- Product card: the stock label ("Available · 3 left") now sits in the delivery row right after the delivery icon; the price-cut chip (-N%) moved onto the picture, top-left.
- The picture now touches the card edges (top and sides, rounded bottom), and is about 3px taller; the card itself does not get taller.
- Service worker cache bumped to v73.

## v9.42 - Shop by Category tiles, card polish

- Search screen (before typing): **Shop by Category** picture tiles replace the plain category chips. The top categories (most products first) fill three rows - 3 across on a phone, 4 on a tablet, 5 on a computer - and **View All** opens the Categories tab, which now shows every category as the same tiles.
- Category pictures: `frontend/images/categories/<name>.png` (name in lower case, "&" -> "and", other symbols -> "-", e.g. `perfumes-and-fragrances.png`). The exact file names for the 19 starter categories are in `frontend/images/categories/README.txt`. A category without a picture shows an emoji chosen from its name, so nothing looks broken.
- Product card: the picture is inset with rounded corners, bigger roundness at the bottom (like your reference); price starts at the left with the old price right beside it (not below); the product name is one line and ends with "..." when it is longer. Card height is unchanged or smaller.
- Service worker cache v72.

## v9.41 - Slimmer product cards, About buttons

- Product card: the Hot badge is now only the fire icon (about the size of the emoji, no text). The price-cut percentage moved off the picture into the delivery row, which now reads: delivery icon first, then "-20%". Delivery uses the new PAID / FREE truck icons (`icons/delivery-paid.png`, `icons/delivery-free.png`, backgrounds made transparent) instead of text; the exact fee ("1,500 delivery", "per km", "Paid delivery", "Free delivery") is in the tooltip and read out by screen readers. Same card height as before; the product grid is 2px wider on each side so each card gains about 2px of width.
- About page: "Start shopping" takes signed-in people to the products (guests are still invited to join). "Open a trader shop" takes a signed-in trader to their shop; buyers and guests still get the sign-up.
- Service worker cache v71.

## v9.40 - Hot tab, Communities (soon), quieter pages for signed-in people

- Home category row is now: For you, **Hot**, **Communities** (soon), then the categories.
- **Hot** (`GET /api/hot`, `backend/hot_service.py`): what people are paying attention to NOW. Signals from the last 7 days - views 1, likes 3, add-to-cart 4, purchases 8 - one count per person per kind of action (refreshing is one view), a trader's own activity on their own product ignored, weight halving every 2 days, minimum score so one stray view never makes a product hot, in-stock only. Order: shops in the shopper's CITY first, then the rest of their STATE, then their COUNTRY (only shops that shopper may see), hottest first inside each step, under headings "Hot in <city>", "Hot in <state>", "Hot across <country>". Place comes from the shopper's saved address; guests and people without one see their country's hottest. Scores are rebuilt at most every 5 minutes and shared.
- 🔥 Hot badge on the hottest products everywhere in the shop (top 24 overall).
- **Communities**: the tab shows a "coming soon" card (design is being discussed).
- Signed-in people no longer see: the big intro card at the top of the marketplace, the "Sell with us" promo, and the explanatory paragraph under page titles (the titles stay). Search hints that are instructions stay. The About page is untouched. Guests see everything as before.
- Fix: only the home category row reacts as category chips (other chips, like the photo-search words, no longer trigger a category reload).
- Service worker cache v70.

## v9.39 - Look-alike photo search (Roboflow + SigLIP), admin engine switch

- Photo search can now work three ways; Admin -> Stech AI -> Search by photo has a radio switch (default stays "Vision AI", so nothing changes until you choose):
  - **Roboflow** (hosted CLIP). Render: `ROBOFLOW_API_KEY` (optional `ROBOFLOW_API_URL` - must be a roboflow.com https address - and `ROBOFLOW_CLIP_VERSION`).
  - **SigLIP** (your own service, ready for when you move to a paid Render plan). New folder `siglip_service/` (FastAPI + Docker + README). Render backend: `SIGLIP_URL` (https) + `SIGLIP_TOKEN`; the service refuses to start without its token.
  - **Vision AI** (OpenAI/Gemini names the product, then the normal search) - as in v9.37.
  An engine without its settings is OFF; a chosen engine never falls back to another one or another company.
- How look-alike works: every product's main picture gets a fingerprint (embedding), stored in Postgres with pgvector, under its engine's name (fingerprints of different engines are never mixed). A shopper's photo is fingerprinted, never stored, and the closest in-stock products of their country are shown ("Products that look like your photo"). Minimum similarity is an admin setting (default 0.60).
- Fingerprinting: new and changed pictures are done automatically, a few at a time, in the background; the admin button "Index products now" does the first big run (and a re-run after switching engine). Only our own Cloudinary pictures are fetched (small 512px copies). A picture that cannot be read is marked and retried after a day.
- pgvector: the app tries `CREATE EXTENSION vector` + the table at start-up; if the database refuses, run `backend/sql/enable_pgvector.sql` once (Neon SQL Editor). The admin screen says when it is off.
- Trader "Identify with AI" still uses the Vision AI provider (it needs a name, which fingerprints cannot give).
- DB: `product_embeddings`, `ai_image_settings.photo_search_engine`, `.visual_min_similarity`. Service worker cache v69.

## v9.38 - AI edits come back after 24 hours, "Identify with AI" in the product editor

- Stech AI edits: when a trader uses the last one, a 24-hour clock starts; after it every trader gets the full number again (earned bonus tokens are spent by then, so they reset too). A failed edit that is given back stops the clock. If the admin lowers the limit below what a trader used, the clock starts the next time it is checked. The AI screen shows "New edits in about N h".
- Product editor: "Identify with AI" under the name fills in the product name and, when it matches, the category from the main photo (new photo or one already saved; saved ones are fetched by the server from OUR Cloudinary folder only, https only). Every category is offered to the model; a trader can always change the result. Shown only while photo AI is on and ready.
- Admin -> Stech AI -> Search by photo: new "Identify with AI per trader per day" limit (default 40), counted separately from shoppers' photo searches.
- DB: `ai_image_tokens.exhausted_at`, `photo_search_usage.n_product`, `ai_image_settings.product_identify_daily`. Service worker cache v68.

## v9.37 - Search by photo

- The marketplace photo button now works once switched on: choose or take a picture, a vision model names the product, picks one of your shop's own categories and gives 3-5 search words, and the normal search opens with an "Identified as ..." banner. Tap a word to re-search, or "In <category>" to narrow it. If the full name finds nothing, broader words are tried automatically. Typing your own search clears the banner.
- Until it is live the button keeps saying "coming soon".
- Render: `AI_VISION_PROVIDER` = `openai` or `gemini`; key `AI_VISION_KEY_<NAME>` (or the same company's `AI_IMAGE_KEY_<NAME>`); optional `AI_VISION_MODEL_OPENAI` (default gpt-4o-mini) / `AI_VISION_MODEL_GEMINI` (default gemini-2.5-flash). A provider without a key is off; no fallback to another company.
- Admin -> Stech AI -> "Search by photo": on/off switch and searches per person per day (default 15).
- Safety: signed-in only; per-person daily limit counted atomically and given back if the provider fails; photo is re-encoded, shrunk, never stored; the model is told not to identify people; its answer is validated (category must be one of your used categories, words are plain short text, shown escaped).
- DB: `ai_image_settings.photo_search`, `.photo_search_daily`, table `photo_search_usage`. Service worker cache v67.

## v9.36 — five more AI image providers

- Stech AI now has adapters for **stability**, **replicate**, **photoroom**, **claid** and **cloudinary**, besides **openai** and **gemini**. Pick them on Render exactly as before: `AI_IMAGE_PROVIDER=<name>` (all tools) and/or `AI_IMAGE_PROVIDER_REBRAND|UPSCALE|BACKGROUND|EFFECTS=<name>`, key in `AI_IMAGE_KEY_<NAME>`.
- **What each can do** (a tool whose provider cannot do it stays "Coming soon"; Admin → Stech AI says "cannot do this tool"):
  openai, gemini, replicate, cloudinary: all four tools · stability, photoroom: rebrand, background, effects · claid: upscale.
- **cloudinary** uses your existing Cloudinary account, so there is no key to add (`AI_IMAGE_PROVIDER=cloudinary` is enough). The photo is stored privately for a moment, transformed with signed Cloudinary AI URLs (`gen_background_replace`, `upscale`, `enhance`, `improve`), read back, and the private copy is deleted. Generative effects may need to be enabled on your Cloudinary plan.
- **replicate** needs a model: default Flux Kontext Pro (Real-ESRGAN for upscale); override with `AI_IMAGE_MODEL_REPLICATE` or `AI_IMAGE_MODEL_REPLICATE_<TOOL>`.
- Safety: provider result pictures are fetched only over https from that provider's own hosts (no other address is ever opened), size-capped; a provider failure still gives the edit back.
- Tested with simulated provider answers; none of the new adapters has been run with a real key yet.

## v9.35 — Chat scroll fix, Stech AI rework

- **Chat up-and-down scrolling (desktop + phone) — real cause fixed.** The message list used `scroll-behavior: smooth`, so every "jump to newest" crawled and was re-aimed halfway by the next layout change. Also, a chat that had just opened sat at the top for a moment and triggered "load earlier messages", which pushed the view up. Now: jumps are instant, "load earlier" only runs when the person scrolls up themselves (and keeps their place), new messages no longer drag someone who is reading older ones down, and there is a **back-to-bottom ↓ button** (red dot when something new arrived).
- **Wishlist** page now has a back arrow (Collection too); traders go back to the More tab, buyers to Account.
- **Stech AI:**
  - Flow: **← Back** (tools → crop), **Previous** (previous result), **Retry/Generate**, **Use ✓** (always visible, enabled once there is a result), **Download this photo** (Cloudinary attachment link). Esc steps back.
  - **Main product photo only** (not extra photos).
  - **Edits are per trader, not per product:** admin sets free edits (default 3) and subscriber edits (default 30; paid, running subscription only). `ai_image_tokens.bonus` is ready for tokens earned later (watching an ad). Atomic, tested with parallel requests; a provider failure gives the edit back.
  - **Providers are set on Render** (any company with an adapter; `openai` and `gemini` included, others are one small function): `AI_IMAGE_PROVIDER`, optional `AI_IMAGE_PROVIDER_REBRAND|UPSCALE|BACKGROUND|EFFECTS` (so two providers can work side by side), keys `AI_IMAGE_KEY_<NAME>`, optional `AI_IMAGE_MODEL_<NAME>`. A provider without its key is OFF; a tool never falls back to another company. Admin → Stech AI shows each tool's provider and whether it has a key.
  - The cropped photo is sent with the request (checked, rotated, shrunk to 1536px, metadata removed), the result is stored on Cloudinary; unused results are queued for deletion after a day. Gunicorn timeout raised to 120s (`render.yaml`) because a provider can take a while.
- DB: `ai_image_settings.max_tries_subscribed`, table `ai_image_tokens` (the old `ai_image_usage` table is no longer used).

## v9.34 — Stech AI refiner, new cropper, More tab tidy-up

- **Stech AI (photo refiner)** opens from the crop screen (round Stech AI icon, top right of the cropper, product photos for traders only). It takes the photo being cropped (no upload step): choose a tool (Rebrand, Upscale, Change Background, AI Effects) + optional prompt, then compare original/result with a slider, presets, refine prompt, undo/redo, Previous, Generate/Retry and Use. A result comes back into the cropper so it can still be framed.
  - **Not connected yet:** every tool shows "Coming soon", Generate explains that, nothing is used up. Switch on in Admin → Stech AI (needs `AI_IMAGE_PROVIDER` + `AI_IMAGE_API_KEY` on Render and an adapter in `ai_image_service.ADAPTERS`). No key = OFF, never another provider.
  - **Admin (permission `ai.manage`):** whole service on/off, each tool on/off, edits per product (default 3, max 20), prompt length (default 200), usage counts only.
  - **Limit** is per trader per product listing, enforced on the server in one atomic statement (tested with parallel requests). A failure on the provider side gives the attempt back. New (unsaved) listings use a draft token. Prompts cannot contain links.
  - DB: `ai_image_settings`, `ai_image_usage`, `ai_image_jobs`. Routes: `/api/ai-image/config`, `/api/ai-image/jobs`, `/api/admin/ai-image`.
- **Cropper v2:** rotate left/right, flip, grid, start over, 16:9 ratio, zoom − / + with percentage, zoom toward the pointer, double-click zoom, +/- keys, live photo size, sharper output.
- **More tab:** Buyer chat moved into **Messaging**; a search box for shop tools; **Wishlist** and **Collection** buttons for traders (Account row). "Saved" is now **Collection** everywhere (button reads Collect / Collected).
- **Marketplace search bar:** search icon sits inside the input (right end); the old spot holds a **photo search** button marked Soon. Icon file name: `frontend/icons/photo-search-icon.png`. Stech AI icon: `frontend/icons/stech-ai-icon.png`.
- **Fixes:** chat no longer jumps up and down when a DM opens on desktop (focus without scrolling, bottom held while pictures load); quick-reply "Add one" now closes the chat properly and opens Quick replies (bottom menu stays); leaving a chat can never leave the menu hidden.

## v9.33 — Wishlist page, trader tools, Saved items, Sentry

- **Wishlist (coming soon)**: Account tile + page with a "Notify me" button; clicks are counted in the admin Interest chart (daily totals only).
- **Trader tools** (More tab → new **Messaging** row, each an icon button that opens its own page, nothing sits naked in the More tab):
  - **Away & vacation**: vacation mode keeps products visible but blocks new orders (checked on the server at checkout), shows a banner on the shop and "On vacation" on products, optional return date (not in the past, max 180 days) and message. Auto-reply when away: sent once per 12 hours per chat.
  - **Quick replies**: up to 12 saved answers; a ⚡ button in the trader's chat composer drops one into the message box to edit before sending. Links are refused in away messages and quick replies.
- **Saved (private "save for later")**: 🔖 Save button on every product card and detail page, Account → **Saved** page. Separate from Liked (hearts), visible only to the person, max 200. The Liked tile now reads "Products you hearted".
- **Sentry (optional)**: set `SENTRY_DSN` (https only) on Render to turn on backend error tracking. Off when absent or if the package is missing. No cookies, headers, request bodies, IPs, user details or local variables are sent.
- DB: `users.vacation_on/vacation_until/vacation_message/away_on/away_message`, tables `trader_quick_replies`, `saved_items`. All idempotent.
- Endpoints: `/api/trader/shop-status`, `/api/trader/quick-replies`, `/api/products/<id>/save`, `/api/saved/products`, `/api/saved/mine`.
- Phone fix: three small buttons (heart, save, share) fit on a product card.

## v9.32 - Modern subscription card
- The subscription card is rebuilt: gradient header with status pill, a days-left ring, perks list, selectable Monthly/Yearly plan cards (Save X% computed from your prices), auto-renew switch and one Continue-to-payment button. All five states (trial, active, expired, free for now, payments not set up) are restyled; every button, id and handler is unchanged.
- Settings -> Account now has a Subscription entry (traders) that opens the card; Settings search finds it. Opening it from Settings no longer gets closed by the crown logic. css/subscription.css. Service worker v51.

## v9.31 - Icon buttons, settings search
- Search, Categories and Refresh are now icon buttons (also the Search button inside the search layer). Built-in drawings are used until you add your own PNGs: frontend/icons/search-icon.png, categories-icon.png, refresh-icon.png. Each button has an accessible name and tooltip.
- Settings: new "Search settings" box at the top. It looks through every setting heading, label and button, highlights the matches, opens the right screen and scrolls to the setting. Also finds Log out and Admin. Service worker v50.

## v9.30 - TikTok-style search, Mart/Services switch, Categories button, compact shops
- Search: tapping the search bar (or Search) opens a full-screen search layer. Before typing: recent searches (this device only, clearable), jump-to chips, categories. After searching: tabs Products / Categories / Shops / Nearby. Products use the same cards and grid as the home feed. "near me" jumps to Nearby; Nearby can ask for your location (kept in the tab only). Picking a category closes the layer and filters the home feed. Press / to open it on desktop, Esc to close.
- Header: Mart | Services switch. Services opens a Coming-soon page; opens and "Tell me when it's ready" taps are counted (totals per day only, no user data).
- Home: a Categories button sits first in the Random/New/Refresh row and opens the layer on Categories.
- Find a trader's shop: small one-line rows (avatar, name, @handle, items, rating), 8 at a time with "Show more", scrollable.
- Admin: new "Interest" tab with a 30-day chart for Services and Wishlist. DB (additive): table interest_clicks. New: backend/routes/interest.py, js/search-layer.js, css/search-layer.css. Service worker v49.

## v9.29 - Marketplace "Sell with us" banner sticks to the bottom
- The banner now always sits at the bottom of the marketplace page, even with few products (CSS only, end of css/trader-responsive.css). Service worker v48.

## v9.28 - Per-product flat fee and price-per-km for STECH-delivery shops
- In the product editor, traders on dynamic delivery now choose per product: Free, Buyer pays (STECH price by distance and weight), Flat fee (you set the amount) or Price per km (you set the rate). Flat-fee shops are unchanged.
- Flat fee: the buyer pays that amount; the trader delivers and keeps it. Price per km: rate x road km (rounded up) from the shop pickup to the buyer's exact location. If a parcel has several own-priced items, the highest result applies.
- Mixed basket rule: if any item in the parcel is "Buyer pays (STECH)", STECH prices the whole parcel and own fees are ignored.
- DB (additive): products.delivery_kind, products.delivery_per_km. Old products (NULL) behave as before. Product cards, cart and detail show the right tag. Service worker v47.

## v9.27 - Product editor follows the shop's delivery mode
- Shops on STECH (dynamic) delivery no longer see a fee amount box: the choices are "Buyer pays (priced by distance and weight)" or "Free delivery", and new products default to Buyer pays (they used to silently become Free).
- Paid-by-distance is stored as a 0.01 marker; it is never charged as a flat fee and shows as "Paid delivery". Flat shops are unchanged. Service worker v46.

## v9.26 - Pop-up layering + close buttons, theme icons
- "Set exact delivery location" (and every other pop-up made by the app) fell BEHIND the checkout window because its layer was lower; pop-ups now sit above all windows. Payment-success and incoming-call screens were raised too.
- Every pop-up now has a round x (same as Cancel); the Rate-a-trader window got its missing x. Escape still closes only the top pop-up.
- Theme pill now uses your lightTheme.png / darkTheme.png icons (dark icon is lightened on the dark theme). Service worker v45.

## v9.25 - Settings fixes, theme switch, contrast, delivery message
- Admin: the new Settings layout now has an Admin row for admins on desktop too (it was only in the phone/tablet footer).
- Theme: new pill switch (sun / moon, tooltips, keyboard friendly) using the app's own colours. Fixed the bug where the Theme section dropped below the Log out button after choosing a theme (the page re-drew and the open screen was forgotten; also a click inside Settings wrongly reset it).
- Contrast: scanned every page, popup and both themes. Fixed the light-theme cart (item line, Remove, +/- buttons), payment success pop-up (hard-coded dark card), login/register choices, auth text, admin earnings notes, About numbers, header subtitle, amber Messages card; dark theme blue text/buttons/tags, empty-photo label and free-delivery tag.
- Delivery: the "farther than we currently cover" message now says the real distance and the limit, and a computer's rough GPS fix now warns the buyer to drag the pin. See the report for the likely cause. Service worker v44.

## v9.24 - SMS phone verification (any provider)
- `SMS_PROVIDER` on Render picks the company: twilio, twilio_verify, vonage, termii, africastalking, infobip. Keys only on Render; a provider without keys is OFF, no fallback. See SMS-SETUP.md.
- New: `backend/sms_service.py`, `routes/phone_verify.py` (`/api/phone/status|send|verify`). Database: `users.phone_verified_at`, `security_codes.new_phone`, table `sms_sends`, unique index so one verified number belongs to one account (all idempotent).
- Required before a first paid order and before payouts, only when SMS is switched on (`SMS_VERIFY_REQUIRED=0` lifts it). Editing the phone clears verification.
- Limits: 60s cooldown, 5/hour per person, 5/day per number, per-IP limits, `SMS_DAILY_LIMIT` platform cap, 5 tries per code.
- App: Settings > Security shows phone status and "Verify my phone"; the verify screen opens by itself when checkout or payout asks for it. Service worker v41.

## v9.23 — Full-width pages (whole system)
- Removed the centred 1120/1040/760px boxes and the wide side gutters on every page (home, product, store, cart, dashboard, finance, management, orders, products, notifications, liked/following/activity/deals, about, settings, admin).
- Uniform gutters: 20px on desktop (next to the sidebar), 14px on tablet and phone. Chat remains edge to edge.
- Layout only; no colours, names or data changed. Service worker cache v40.

# v9.22 — Chat: full-width layout, swipe to reply, clearable header cards
- **Full-bleed chat:** the chat page no longer sits in a centred 1120px box with side padding. It now fills the space from the side menu to the right edge (desktop) and edge to edge on tablet and phone.
- **Swipe to reply:** on touch screens, drag a message to the right past the arrow and it is set as the reply (a short buzz confirms). Vertical scrolling and short drags do nothing; buttons, voice notes and videos inside a message are not hijacked.
- **Clear the order and product cards above the messages:** swipe a card left or right on touch screens. On a PC with a mouse, a small × appears when you hover the card. It is remembered per conversation on that device (a different order or product shows its card again).
- Service worker v39. No backend or database changes.

# v9.21 — Trader Settings redesign (layout only) and a tidier More tab
- **Settings (traders)** is now grouped cards with one row per setting: Account, Display, Profile & Shop, Security, Notifications, Delivery & Location, Business Presence (two balanced columns on desktop and tablet, one column on phones). A row opens that section on its own screen with a Back arrow. Row names come from each section's own heading, so nothing is renamed; every form, id and handler is unchanged, and any section not mapped lands in "More settings". New file `js/settings-hub.js` (the old fold toggles stay in place but are not shown in this layout). No colours changed.
- **Log out** (anywhere in the app) now asks first: "Are you sure you want to log out of your account?" with Back and Continue.
- **More tab on tablet and phone:** Summary, Statistics, Search visibility and Buyer chat are no longer dumped on the page. The Overview / Shop / Account rows are the home screen and each panel opens from its button, with the back arrow returning to the rows (same as desktop).
- Settings has the round back arrow at the top left (like the More tab): inside a settings screen it returns to the cards, on the cards it leaves Settings. The extra "Back to account centre" row was removed.
- **Desktop Settings (900px and wider)** now uses the same row structure as the More tab: icon tile, title and note, and button pills that open each section. Tablet and phone keep the cards. Log out is a smaller centred row at the bottom (still asks to confirm).
- The new Settings layout now applies to **buyers** too (same cards on phone and tablet, rows on desktop). Buyers see only the sections they have, with buyer wording ("Profile", "Your saved delivery addresses").
- Service worker v38.

# v9.20 — Delivery controlled per country, cross-border hubs, cargo and self-delivery
- **Per-country delivery switches** (Admin > Delivery, country picker): *Dynamic delivery* and *Stech Mart delivery* for each country, with its own saved rates in local money. Stech Mart delivery needs the super admin's **permission** for that country (give/withdraw) and dynamic delivery on first. PIN required, audit-logged, traders in the country notified. Nigeria's old state is migrated automatically. Reverses the v9.19 rule that hid dynamic delivery outside Nigeria: every country can use it.
- Dynamic on + Stech Mart off: the trader delivers and keeps the engine fee. Stech Mart on: Stech Mart receives it. Traders can always choose flat ("I deliver myself"); Stech Mart delivery is the default for traders who never chose and have a collection address and product weights.
- **Cross-border:** per-corridor choice of Stech Mart delivery (cargo, default) or self delivery (trader's flat fee, kept by the trader); optional **hub address** in the buyer's country and per-product "already at my hub" ticks. Hub goods get a local engine price when the destination has dynamic delivery on; the rest go by cargo. Buyers see where goods ship from, a price breakdown, cargo days and a customs notice (notice only).
- **Escrow on cargo orders:** auto-release and the dispute window wait for slowest cargo days + 14.
- **Maps** work per country (pins and searches are checked against the country of the address, not only Nigeria).
- Fixed: NULL quote validity when a country had no rates.
- Frontend: trader "Delivery & hub" panel, checkout shows ships-from / parts / customs notice, admin switches. Guide rewritten: DELIVERY-SETUP.md. Service worker v34.
- DB (automatic): `delivery_rate_config.country`, `country_settings` delivery switches, `trader_hubs`, `product_hub_stock`, `cross_border_requests.self_delivery`, `order_items.hold_until`, `users.delivery_mode_chosen`. Tests: new suite p24 plus full regression.

# v9.19 — Delivery price cards inside each country, and two delivery fixes
- **Admin > Delivery prices > Delivery inside your country** (all countries except Nigeria): one price card per country — first parcel/kg, each extra item, each extra kg, free-above amount, delivery days, heaviest parcel and an On/Off switch. When on, it replaces each trader's own flat fee for shops in that country; the fee still goes to the trader as before, and a trader who offers free delivery stays free. Off or no card = the trader's flat fee. Saving needs the PIN (`rates.manage`), respects country scope and is audit-logged.
- Shoppers see the card price and delivery days at checkout; the cart no longer shows a flat fee that checkout would change. Parcels over the weight limit are refused with a clear message.
- **Fix:** the distance engine prices in naira, but nothing stopped a trader outside Nigeria from switching to "dynamic". It now only runs for Nigerian shops (switch refused, quote/checkout/product flags ignore it elsewhere), so naira fees can no longer leak into GH₵/R orders.
- **Fix:** delivery weight was rounded down (1.5 kg billed as 1 kg) in cross-border and new card pricing; a started kilo now counts as a full kilo.
- DB (automatic): `domestic_delivery_rates`. Service worker v33. Tests: new suite p23 plus full regression.

# v9.18 — Paid plans per country, with auto-renew
- **Admin > Payments & rates > Trader subscriptions**: for each country set the monthly and yearly price in that country's own money, a start date, and a switch "Charge traders here for Pro". Saving needs password + PIN and the `plan.manage` permission, respects country scope and is written to the audit log.
- Before saving, the platform asks the payment provider to create the plans in that currency. If the provider refuses (currency not enabled on your account), **nothing is saved** and you are told.
- Until the switch is on, the start date has passed, the country has a ready provider that supports the currency and both prices are set, traders there keep Pro free. A misconfigured country never locks traders out. Traders are notified when paid plans are announced, before charging starts.
- Traders see prices in their own currency, a "paid plans start on <date>" note, and the auto-renew box only where the provider supports recurring payments in that currency (Paystack: NGN, GHS, ZAR, KES, USD). Otherwise they pay one period at a time.
- Price, currency and provider always come from the server. Payments record `currency`, `amount_minor`, `provider`; settlement requires the exact amount and currency or is refused as a mismatch. A plan code made at another provider is never reused.
- Nigeria keeps its existing price editor and plans unchanged. Existing subscribers keep their old price after a price change until they renew.
- DB (automatic): `subscription_prices`, `country_settings.subscriptions_open/_start_at`, `trader_subscription_payments.currency/amount_minor/provider`.
- Service worker v32. Tests: new suite p22 plus full regression.

# v9.17 — Payouts and subscriptions per country
- **Payouts per country** (Admin > Payments & rates, per country): a switch to open payouts, the provider's name for the country (e.g. `ghana`, `south africa`, `kenya`), the smallest payout in that country's money, account-number length, and whether the provider can check account names. Paystack covers Nigeria, Ghana, South Africa and Kenya. A country without a ready provider that supports it keeps payouts closed (traders can still sell). No fallback to another provider.
- Bank list, account rules, minimum payout, payout requests and notices all use the trader's own country and currency. Where a provider cannot verify names, the trader types the name and admins see a "name typed by trader, not checked" warning on the payout.
- Payout lists, "mark paid" and "decline" respect country staff scope; the high-value limit (₦) is applied to other currencies through the saved exchange rate (no rate = treated as high).
- **Subscriptions**: paid plans stay naira/Paystack and only run for Nigeria. Traders in other countries get Pro features free for now (shown as "Free for now"); nothing is charged. Paid plans per country will come with the Stripe/second-provider work.
- Service worker v31. Tests: new payout/subscription suite (p21) plus full regression.

# v9.16b — currency labels, per-currency totals, payments health
- Form labels, chat offers, charts and finance screens use the member's own currency symbol instead of a fixed ₦ (Nigeria's delivery-engine admin screens stay in naira).
- Admin "Money overview" shows one block per currency and never adds currencies together.
- New admin tab **Payments health**: last webhook / buyer-return per provider, 7-day tally, orders paid but unconfirmed, "Refund needed", recent signals. Every payment signal is logged in `payment_events` (kept 90 days). A repeated webhook is safe.
- PAYMENT-TESTING.md: the test-mode checklist to run on Render. Service worker v30.

# v9.16 — Countries, currencies and cross-border selling
- **Every country has its own money.** Prices, carts and checkout show the shopper's currency. A buyer pays through that country's payment provider.
- **Country + phone code** at sign-up and in Settings (e.g. GH +233 | 24 412 3456). The server stores one international number and the shopper's country comes from it. A shop stays in the country it was opened in.
- **Cross-border selling**: a trader asks to sell into another country (needs a pickup address, a 50–1000 character plan, optional https link). The destination country's admins approve, decline, ask a question, pause or revoke (PIN, audit log, appealable like other decisions). Approved shops appear to shoppers there with "Ships from X" and the price in their currency (rate + margin set by the super admin, rounded up).
- **Delivery into a country** is priced by that country's admins in "Delivery prices" (first parcel, extra items, extra kg, free-over, days, heaviest parcel). Parcels are collected from the trader's pickup address; the admins of the destination are told when a cross-border order is paid.
- **Payments & rates** tab (super admin): providers read from Render (`PAYMENT_PROVIDER_2=<name>` + `_SECRET_KEY`, `_PUBLIC_KEY`, `_WEBHOOK_SECRET`, `_MERCHANT`), a provider per country, currency/symbol/phone code per country, exchange rates with a margin (0–15%). A country without a ready provider cannot take payments; nothing falls back to another provider.
- Orders record currency, buyer country/currency, exchange rate, amount charged and provider; payment is accepted only if the amount and currency match.
- Wide screens (1500px and up) give the main panels more width. Service worker v29.
- New: backend `countries.py`, `payment_providers.py`, `routes/cross_border.py`; frontend `js/countries.js`, `js/cross-border.js`. See CROSS-BORDER-SETUP.md.
- Known limits: trader payouts, subscriptions and the bank list are still naira/Paystack only; only a Paystack adapter exists (Stripe/Adyen listed as "adapter not installed"); money totals in admin screens mix currencies; domestic delivery outside Nigeria uses each trader's flat fee; "₦" labels remain in some trader tool forms; phone numbers are not verified by SMS.

# v9.15b — fixes on the staff system
- Sent notices are clickable: a preview shows who got it, the full text, who sent it and who acknowledged.
- Dark mode: admin staff screens now follow the site theme (they used fixed light colours).
- Report / hide / unhide logic: no double-hide; unhide refused while the trader is suspended or the product was erased after 30 days; reversing an erased product refused; "hide until edited" now notifies the admin when the trader edits; a trader-deleted product is not resurrected by unhide; deleted products cannot be hidden.
- AI-SETUP.md added. Service worker v28.
- **AI_PROVIDER** setting: anthropic, openai (also Groq/OpenRouter/etc. via OPENAI_BASE_URL) or gemini. No silent fallback between providers.

# v9.15 — Admin & staff management system
- **One super admin** (`SUPER_ADMIN` env) and **country staff** (max 3 per country, limit set by the super admin). Roles: Moderator, Support, Finance, Lead. Staff join by one-time, email-bound, expiring invite links, then must set an authenticator and a 6-digit PIN.
- **PIN on every sensitive change**; password + PIN for super-admin-level changes. Weak PINs refused, 5 wrong tries lock 30 min and alert the super admin. Idle sign-out after 30 min.
- **Extra permissions** for one admin (password + PIN, optional expiry, reversible).
- **Live activity feed** (clickable to the full record, "Open the main data", Reverse) and a **smart audit log** (monthly, by country, by admin, search, filters, CSV export, hash-chained with tamper check).
- **Reports** grouped per product with a case page; each report opens its own detail.
- **Traders**: suspend/reactivate (shop hidden, payouts and new listings paused, can still sign in), strikes, hide/unhide/remove products, notices (optional acknowledgement), **appeals** (50–1500 characters, up to 5 evidence pictures, 7-day window, 72 h reply target, reviewed by a different admin, final review by the super admin).
- Members see an **Account standing** card and banner (notices, decisions, appeal form).
- New files: backend `staff_service.py`, `moderation.py`, `routes/staff_admin.py`; frontend `js/staff-core.js`, `js/staff-tabs.js`, `js/account-standing.js`, `css/staff.css`. Many new tables/columns (all idempotent). Service worker cache v27. Public product JSON no longer carries `admin_hidden_*`.
- See STAFF-SETUP.md.

# Delivery system, Phase 2 of 7 (locations) — work in progress
- **Real coordinates**: saved addresses now store latitude, longitude, area, landmark, country and how the spot was chosen (GPS, search or pin). Old addresses keep working without coordinates.
- **Location picker** (Settings > Saved addresses and Collection address): search suggestions, "Use my location" (GPS), a map with a pin you can drag, and editable address fields. The server finds the address and nearest landmark for a pin.
- **Trader collection address** (Settings, traders only): contact person, phone, notes for the courier and exact coordinates are required. Every change is written to a new audit table (`delivery_audit_log`).
- Maps go through the backend, so the secret key never reaches a browser. Pins outside the delivery country (default Nigeria) are refused.
- **Map provider is a Render variable**: `MAPS_PROVIDER=tomtom` (default), `mapbox` or `google`. Switching needs no code change and no redeploy of the website.
  - TomTom: `TOMTOM_API_KEY` (secret, server only) and `TOMTOM_BROWSER_KEY` (public, draws the map; restrict it to your Vercel address in the TomTom dashboard).
  - Mapbox: `MAPBOX_SERVER_TOKEN` and `MAPBOX_BROWSER_TOKEN` (a public `pk.` token restricted to your website URL).
  - Google: `GOOGLE_MAPS_SERVER_KEY` and `GOOGLE_MAPS_BROWSER_KEY`.
  - `DELIVERY_COUNTRY` (default `ng`). If the chosen provider has no key, address search says it is off instead of silently using another company. GPS and typed addresses always work.
- TomTom and Mapbox maps are drawn with Leaflet, which is stored in `frontend/vendor/leaflet` (so no new script address is trusted). `vercel.json` still allows `maps.googleapis.com` only for the Google option.
- Fixed: the three new Settings cards (notifications, addresses) lost their fold button after loading.

# Update v9.3: built to scale
Everything from the audit you approved (except grouping the trader dashboard, which is untouched).

## Scale safety
- **Chat polling is gentler**: 2.5 s on an open chat, 10 s elsewhere, 45 s in a hidden tab, and it backs off further when nothing is happening. Calls still poll fast.
- **Automatic payment release is ON**: `AUTO_RELEASE_DAYS` now defaults to **7** days after "Delivered". Buyer and trader both get a reminder on day 5 (`AUTO_RELEASE_WARN_DAYS`). Set it to 0 to switch off.
- **Dispute window**: a buyer can report a problem up to `DISPUTE_WINDOW_DAYS` (default 5) after delivery. Admins are reminded once about a dispute that waited 2 days.
- **Search index**: trigram indexes (`pg_trgm`) make product search fast on a big catalogue (skipped quietly if the database does not allow the extension).
- **Daily clean-up**: notifications older than 90 days, security log older than 180 days, used or expired security codes, and old rate-limit counters are deleted once a day.
- **Rate limits now live in the database** (table `rate_limits`), so they are shared by every server process and survive restarts (in-memory fallback if the database is unreachable).
- **Keep Render awake**: see README (free uptime monitor hitting `/api/health` every 10 minutes).

## Lists that stay fast
- Buyer **My orders**: 20 at a time with **Load more**, plus a search box (order number or product).
- Trader **orders**: active orders load together, delivered ones load 30 at a time; lines of the same order are grouped under one heading.
- Trader products load in pages of 300 (no unbounded query); chats list 40 at a time with **Load older chats**, **unread chats first**, a **Needs reply** filter and a small product thumbnail; liked products page with Load more.
- **Cart is grouped by shop** and shows each shop's delivery fee.

## Logic fixes
- An expired or used special price is removed from the cart with a message.
- **Shorter stock hold** (15 min, `LOW_STOCK_HOLD_MINUTES`) when an item is nearly sold out (`LOW_STOCK_LIMIT`, default 5); normal hold stays 30 min.
- Admin overview totals are cached for 60 seconds (counters stay live; `?fresh=1` recalculates).
- **Delivery fee on partial refund**: the fee stays with the shop while it still has another paid line in that order (it moves to that line). It is refunded to the buyer only when every line from that shop is refunded. The admin message now tells you the exact amount to refund in Paystack.
- Reviews: one per order line (already enforced) and now the **trader can reply** (shown under the review).
- Adding a product with the exact name of an existing one shows a heads-up.

## New features
- **CSV export** of orders (trader and buyer) and payouts, with optional date filters (`?from=&to=`).
- **Bulk product tools**: tick products, then Hide, Show, Set stock, Set price or Duplicate (copies start paused).
- **Low-stock alerts** for traders and **back-in-stock alerts** for shoppers ("Tell me when it is back" on a sold-out product).
- **Saved addresses** (pick or save at checkout; manage in Settings).
- **Notification settings** (Settings): email reminders and stock alerts on/off. Security emails are always sent.
- **Shop statistics** on Trade management: sales per day for 7/30/90 days and best sellers.
- **Admin**: assign a dispute to a team member; new **Reports** tab (moderation queue for reported products, hide or dismiss). Shoppers use "Report this product" on a product page. Chat reports were already in Chat & support.

## Layout
- My orders tabs scroll sideways on phones with the count under each label; admin tabs fade at the edge to show there is more.
- Loading placeholders (skeletons) instead of "Loading…" lines; friendlier empty states with a next step.
- Pictures are resized to 1000 px and saved as WebP before upload.

## Notes for deploy
- New optional variables (all have defaults): `AUTO_RELEASE_DAYS`, `AUTO_RELEASE_WARN_DAYS`, `DISPUTE_WINDOW_DAYS`, `LOW_STOCK_HOLD_MINUTES`, `LOW_STOCK_LIMIT`.
- The database upgrades itself on start-up (new tables: rate_limits, saved_addresses, stock_alerts, product_reports).
- Not done: a "mute chat" switch (chats can be blocked, but not muted). Say if you want it.

# Update v9.2
- **New brand**: your STECH Mart logo is now the favicon, header logo, phone/app icons (including the install icon) and the share image (`images/og-image.png`). Transparent rounded-corner versions were cut from your picture.
- **Special offers (trader to one buyer)**: in a chat the trader taps the 💰 button and sets price, quantity, delivery (same as product / free / fee) and how long it lasts (6 hours to 14 days). The buyer sees a "Special offer · only for you" card with Buy, Counter (once) and Decline. Checkout uses the offer's price, quantity and delivery; other buyers still see the normal price.
- **Counter only once**: a buyer can counter an offer once; after that only accept, decline or buy. The trader's delivery terms travel with the negotiation.
- **No duplicate offers**: only one live offer per buyer and product (a new one replaces the old one, and the database enforces it). Existing duplicates are tidied automatically at start-up.

# Update v9.1 (fixes after your first deploy)
- Subscription payments (first payment and automatic renewals) now appear in the trader's notification bar.
- After Paystack returns to the app, a "Payment successful" / "Subscription active" pop-up plays your check-mark animation (transparent background, plays once; plain picture if the phone asks for reduced motion).
- **Delivery QR**: the trader can generate it from "Packed" through "Shipped" and even after "Delivered", until the buyer has confirmed the package. Nothing else changed.
- Removed "Chat · make an offer" from the product page (people message the trader from the shop page). "Share in chat" stays.
- Removed the Alerts button from the bottom bar. Buyers still reach Notifications from the Account screen, and Account shows a small red dot when something is unread.
- **Local hand-coding without security hurdles**: set `LOCAL_DEV=1` in your local backend environment. It skips the compulsory admin two-step login and prints email codes in the terminal instead of emailing them. It is ignored on Render and for any request that is not from localhost, so it cannot weaken the live site. `preview-mock.js` stays deleted.
- Email errors from Resend now show the reason in the Render logs.

# Update v9: STECH MART

## What is new
- **Delivery fee per product**: a trader sets "Free delivery" or "Delivery fee" with an amount (Product editor). Shoppers see it on
  cards, product page, cart and checkout. If a cart holds several items from one shop, the **highest fee is charged once per shop**.
  The fee is held in escrow with the item and refunded with it. **No commission is taken on delivery fees.**
- **Chat**: back button on the Messages screen; **one chat per pair of people**. Adding or sharing new products to a trader's chat
  re-uses that chat (the latest product is pinned) instead of creating another. Old duplicates are merged automatically on first start,
  with all messages, offers and "cleared history" kept.
- **Buyer account**: new look (greeting, live counts), a **Notifications** screen with a bell and unread count, **Liked** and **Following** screens.
- **My orders**: back button, 4 tabs (All, On the way, Delivered, Issues); the notification card was removed from it.
- **Category tabs** beside "For you" (max 9): the first 4 are your latest searched/viewed categories (2 views create one, newest first),
  the other 5 are the marketplace's most searched/viewed. The small x clears your recent ones.
- **Admin is now tabbed**: Overview, Traders, Disputes, Payouts, Subscriptions, Chat & support, Security. Lists have search, filters and paging.
- **Installable app (PWA)**: manifest, icons, service worker, offline page and an "Install" bar (Android/desktop; iPhone shows how to Add to Home Screen).
  Play Store / App Store versions can wrap this later.

## Security
- **Forgot password** by email (6-digit code, 15 minutes, 5 tries). **Changing your email** needs your password and a code sent to the NEW address. Email verification in Settings.
- **Account lockout**: 5 wrong passwords lock the account for 15 minutes (admins can unlock in Admin > Security).
- **Compulsory admin two-step login**: until an authenticator is set up, the admin area opens only the set-up screen.
- **Log out of all devices** now truly ends every other session (token version). Password change/reset also signs everything out.
- **Trader PIN is required** for bank details and payouts (the app asks the trader to set one on the spot).
- **Security log** (Settings > Sign-in safety, and Admin > Security) and **new-device sign-in alerts** (in-app and email).
- **Content-Security-Policy** on the frontend (`vercel.json`) and API. Inline `onerror` handlers were replaced to allow a strict policy.
- Profile pictures are accepted only when uploaded through the app. `preview-mock.js` was deleted.

## Database (upgrades itself on first start)
New columns `products.delivery_fee`, `order_items.delivery_fee`, `chat_messages.hidden_for`, `users.token_version / failed_logins / locked_until / email_verified_at`;
new tables `security_codes`, `security_log`, `category_tab_resets`; one unique chat index per pair of people.

## Deploy
1. Redeploy the backend (Render), then the frontend (Vercel).
2. Email codes need `RESEND_API_KEY` and `RESEND_FROM_EMAIL` on Render (already in render.yaml). Without them, password reset and email change say email is not set up.
3. **Admins**: after deploying, open Admin once, set up the authenticator, then log out and in with the code.
4. If you ever change the API address in `config.js`, also change it in the `connect-src` part of `vercel.json`.

---

# Update v8: STECH MART

## What is new
- **Up to 5 photos per product**: one main photo plus up to 4 more, with cropping, 40px previews, change / crop / remove per photo.
  The opened product swipes (or uses the arrows) between photos; tap a photo to see it full screen. Editing shows the saved photos.
- **Traders can buy from other traders** with their trader account (never from their own shop). "My purchases" is under More.
- **More items for you**: the first row is the same shop's products, topped up from the same category.
- **Fast Finger**: edit a deal, reactivate an ended or sold one (within the 24 hours it stays listed), and a Me / All sort button.
- **Built-in chat is the default** for "Share in chat". A trader's own chat link is used only when they set one.
  S-Chat sign-up offer and Settings card are off (`window.SMP_SCHAT_URL = ""` in `frontend/js/config.js`).
- **Likes, sharing and an Activity center**; a trader's total likes show on their profile and shop page.
- **Random / New** sort on the products screen (Random is the default).
- **Trader profile banner and 120-character bio**, both set in Settings.
- The visible name is now **STECH MART**.

## Security and bug fixes
- A trader could get another account's uploaded picture deleted by reusing its address. Fixed.
- Chat pictures failed on the server because `Pillow` was missing from `requirements.txt`.
- Voice notes and calls were blocked by the `Permissions-Policy` header in `vercel.json`.
- Unexpected request bodies caused server errors; checkout item lists are now limited; uploads are rate limited.
- Admins are now notified when an order appears to have been paid twice.
- Pop-up messages were unreadable in the current layout; the Apple touch icon pointed to a missing file.

## Database (upgrades itself on first start, no data is touched)
`products.extra_images`, `users.bio`, `users.banner_image`, new tables `product_likes` and `product_shares`.

## Deploy
Redeploy the backend (Render) first, then the frontend (Vercel). No new environment variables.

---

# Update v7: Trader screens, followers, ratings, Verified badge

## What is new
- **Trader account centre**: search + sort your products (by name, category or product ID like `PRD-101`), tap a product for a
  details pop-up (Edit is inside it), and real **Following / Followers** counts.
- **More screen** with live count tiles: Notifications, Listed products, Orders to fulfil, Fulfilled orders, and
  **See my shop as buyers see it**. Each opens its own screen. Orders can be searched by product name, product ID, order number or buyer.
- **Buyer-facing shop page**: cover, avatar, Verified badge, star rating, Products / Followers / Sold, Follow, Message, Share,
  and buyer reviews. Shared links like `https://your-site/?shop=username` open the shop directly.
- **Ratings**: a buyer can rate a trader (1-5 stars + optional comment) once per item, only after confirming delivery
  (My orders -> "Rate this trader"). The trader is notified.
- **Verified badge**: only the superadmin gives it. Admin page -> "Verify traders": search, then Verify / Remove verification.
  Every change is written to the admin audit log and the trader is notified.
- **Unavailable products are hidden from buyers**: sold-out, paused and deleted products no longer appear in the feed, search,
  category lists, shop pages, related items or the shop-list product counts. (A cart that already holds an item still loads it.)
- **Chat link**: the Message buttons say "Coming soon" until you set `window.SMP_CHAT_URL` in `frontend/js/config.js`.
  Then **Message** opens `<chat url>?with=<trader username>&from=<buyer username>` and the trader's **Messages** button opens `<chat url>`.

## Database (upgrades itself on first start, no data is touched)
`users.is_verified`, `users.verified_at`, new tables `follows` and `trader_ratings`.

## New / changed files
- backend: `routes/community.py` (new), `routes/admin.py`, `routes/shop.py`, `routes/orders.py`, `routes/seller.py`, `database.py`, `auth.py`, `app.py`
- frontend: `js/community.js` (new), `js/seller.js`, `js/admin.js`, `js/main.js`, `js/navigation.js`, `js/products.js`, `js/delivery.js`, `js/config.js`, `index.html`, `css/style.css`

# Update v6: Escrow, delivery QR, disputes, payouts

## The big idea

A buyer's payment is no longer "just yours". It is **held in escrow**, and the trader is **credited only after the buyer
confirms delivery**. The flow, exactly as you described:

1. **Buyer pays.** The money lands in your Paystack account (that is the escrow), and the site records, for every item, what
   belongs to the trader (the sale minus your commission). The trader gets a **notification**: "payment received, held in
   escrow, you will be credited when the buyer confirms delivery".
2. **Trader makes a one-time QR** for each item (button **Delivery QR** on the order row) and sends it to the delivery person
   (Share / Download, or read the code out). The QR shows the item name and order number.
3. **Buyer receives the package**, opens the item in **My orders → Confirm delivery**, and either
   - taps **Scan package QR** (or types the code if the camera fails) → "Package confirmed" → taps **Received**, or
   - taps **Report a problem** (before scanning): a reason, a text, and **up to 2 photos**.
4. **Received** → the trader's money moves from escrow to their **available balance**.
   **Report a problem** → the money stays **on hold** until you (the admin) decide: pay the seller, or refund the buyer.
5. The trader adds their **bank details** (Settings → Payout account, checked with the bank), taps **Request payout**, and you
   send the money and tap **Mark as paid** in the **Admin** page.

## IMPORTANT: what "credited" means today

"Credited" means the money appears in the trader's **available balance inside the app**. The real money is in YOUR Paystack
account, so **you send the bank transfer yourself** when a trader requests a payout (the Admin page shows the bank and account
name), then tap Mark as paid. Refunds to buyers are also done by you in the Paystack dashboard (the Admin page reminds you).
Automatic payouts (Paystack Transfers) are a later step.

## Setting yourself up as admin (one time)

1. Register your own account on the site (any type) and open **Settings**. It shows **Account ID** (a number, e.g. 7).
2. On Render, set the environment variable **ADMIN_USER_IDS** to that number (it can list several, separated by commas) and redeploy.
3. An **Admin** button then appears in Settings/Account. (It is by account id and NOT by email, because anyone can type any email at sign-up.)

## New settings (Render environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `COMMISSION_PERCENT` | 0 | The share of each sale you keep (0 to 50). Fixed per sale at the moment of payment. |
| `ADMIN_USER_IDS` | (none) | Your account id(s), see above. |
| `MIN_PAYOUT` | 1000 | The smallest payout a trader can ask for (naira). |
| `AUTO_RELEASE_DAYS` | 0 | 0 = never auto-release. If you set e.g. 7, an item the trader marked Delivered 7 days ago and nobody disputed is released automatically. |

## v6 files: NEW

| File | What it does |
|---|---|
| `backend/escrow_service.py` | The money rules: commission split, hold, release, refund, balances, notifications (read its top comment first) |
| `backend/routes/delivery.py` | Trader's QR code; buyer's scan, Received and Report a problem |
| `backend/routes/wallet.py` | Bank details, earnings, payout requests, notifications |
| `backend/routes/admin.py` | Money overview, disputes, payouts (admin only) |
| `frontend/js/delivery.js` | The Confirm delivery sheet, camera scanning, the dispute form, the trader's QR window |
| `frontend/js/wallet.js` | Earnings panel, payout account form, notifications |
| `frontend/js/admin.js` | The Admin page |
| `frontend/js/vendor/` | Two small open-source libraries: `jsQR.js` (reads a QR with the camera) and `qrcode.js` (draws a QR). Loaded only when needed. |

## v6 files: CHANGED

| File | Where to look | What changed |
|---|---|---|
| `backend/database.py` | `SCHEMA` list, "escrow" lines | New tables `payout_accounts`, `payouts`, `disputes`, `notifications`; new `order_items` columns (`escrow_status`, `commission`, `seller_amount`, `delivery_code`, ...). Existing paid orders are treated as held. |
| `backend/config.py` | "escrow and payouts" block | The four new settings |
| `backend/auth.py` | `public_user`, `require_admin` | `is_admin` flag and the admin check |
| `backend/order_service.py` | `settle_payment` | The moment a payment is confirmed, the money goes into escrow and traders are notified |
| `backend/payment_service.py` | `paystack_banks`, `paystack_resolve_account` | Bank list and account-name check |
| `backend/maintenance.py` | `run_periodically` | Optional auto-release |
| `backend/routes/orders.py`, `routes/seller.py` | order lists | Escrow fields; "Delivered" stamps a time |
| `backend/app.py` | `create_app` | Registers the three new route files |
| `frontend/index.html` | search `earnings-panel`, `delivery-overlay`, `dispute-overlay`, `qr-overlay`, `page-admin` | Earnings and notifications panels, the three pop-ups, the admin page |
| `frontend/js/orders.js` | `orderCardHTML` | Escrow note + "Confirm delivery" under each paid item |
| `frontend/js/seller.js` | `loadTraderOrders`, `escrowLineText` | Escrow line + "Delivery QR" button on each order row |
| `frontend/js/auth.js` | `renderSettings`, `renderAccount` | Payout account form, Account ID, Admin button |
| `frontend/js/main.js`, `navigation.js`, `utils.js`, `css/style.css` | the new sections | Buttons, the admin page, `loadScript`, styles at the end |

The database upgrades itself on the first start (nothing to run by hand).

---

# Update v5: Fast Finger deals can now be bought

Before this update a Fast Finger deal could only be looked at. Now a buyer (or a guest) can add a live deal to the
cart and check out, at the deal price, before the countdown ends.

## How it works

- A trader says **how many are available** at the deal price when posting (1 to 1000).
- Live deals show **"N left"** and an **Add to cart** button (not for the trader who posted it).
- The cart holds products and deals together. Deal lines show a **⚡ Fast Finger deal · ends …** tag.
- At checkout the server re-checks everything: the deal is not sold, the countdown has not ended, and enough are left.
  The order always uses the **deal price**, never the original price.
- When the last one is bought, the deal becomes **Sold** by itself (and goes away 24 hours later, like any finished deal).
- If an unpaid order is cancelled or expires, the quantity goes back and a deal that sold out by itself comes back to life.
  A deal the trader marked "Sold" by hand stays sold.
- A payment that arrives after the hold expired re-takes the deal quantity if it is still there, otherwise the order is
  flagged "Refund needed" (same rule as products).
- Order lines now remember **who sells them**, so a buyer's order history and the trader's "Orders to fulfil" keep working even
  after the deal itself is deleted 24 hours later.

## v5 files: CHANGED (nothing new)

| File | Where to look | What changed |
|---|---|---|
| `backend/database.py` | `SCHEMA` list, the "Fast Finger deals can be bought" lines | `flash_deals.quantity` and `.sold_by_trader`; `order_items.deal_id` and `.trader_id`; `order_items.product_id` may now be empty |
| `backend/routes/deals.py` | `DEAL_SELECT`, `list_deals`, `post_deal`, `mark_deal_sold` | Deals have a quantity; `GET /api/deals?ids=…` for the cart; "sold" also when nothing is left |
| `backend/routes/orders.py` | `checkout()` and `my_orders()` | Checkout accepts `{deal_id, quantity}` lines next to `{product_id, quantity}`; order history reads the seller from the line |
| `backend/order_service.py` | `cancel_unpaid_order`, `take_reserved_items_again` | Cancelling or a late payment handles deal lines too |
| `backend/routes/seller.py` | `my_sales`, `update_delivery_status` | Trader lookups use the seller stored on each order line |
| `frontend/js/cart.js` | whole file (rewritten) | The cart holds products ("12") and deals ("d5"); new `addDealToCart` |
| `frontend/js/deals.js` | `dealCardHTML`, `saveDeal` | "N left", Add to cart button, quantity when posting |
| `frontend/js/orders.js` | `submitCheckout` | Sends deal lines to the server |
| `frontend/js/main.js` | near the `data-add-to-cart` handler | Wires the deal Add to cart button |
| `frontend/index.html` | `deal-quantity` | "How many at this price?" field in the Post a deal pop-up |
| `frontend/css/style.css` | the block at the END, "v5" | Small style for the cart tag |

The database upgrades itself on the first start (nothing to run by hand).

---

# Update v4: Pause, Delete (30 days) and Cloudinary clean-up

## New features, in plain words

1. **Pause / Resume a product.** Open a product with **Edit**, tap **⏸ Pause product**. Shoppers can no longer see or buy it,
   and the row in your list gets a small "Paused" tag. Tap **▶ Resume product** (same place) to show it again.
2. **Delete = a 30-day countdown.** **Delete product** (inside Edit) hides it at once. It moves to **Recently deleted**,
   which shows "Erased for good in 30 days" and a **Restore** button. After 30 days the system erases it permanently,
   **including its picture in Cloudinary**.
3. **Pictures are cleaned from Cloudinary** when they are no longer used: erased products (after 30 days), deleted Fast Finger deals
   (also deals removed by the 24-hour rule), and pictures you replace (product or profile picture).

## Safety rules built into the clean-up

- Only pictures **uploaded through your site** (Cloudinary folder `s-market-place`) are ever deleted. A picture a trader pasted
  from another website is never touched.
- A picture used by **another product, deal or profile** is never deleted.
- Deleting happens in the background and **retries** if Cloudinary is busy (it gives up after 10 tries and writes a line in the Render log).
- A product that already appears in **past orders** is erased down to an empty shell (name only), so buyers' order history keeps working;
  its picture and description are still wiped.
- Products hidden by the OLD delete (v2/v3) automatically start their 30 days the first time the new version starts.

## v4 files: NEW

| File | What it does |
|---|---|
| `backend/image_service.py` | The "pictures to delete" list and the Cloudinary deleting job (`queue_image_deletion`, `process_queue`) |
| `backend/product_service.py` | `purge_deleted_products()`: erases products 30 days after deletion (change `RECOVERY_DAYS` to change the 30) |

## v4 files: CHANGED

| File | Where to look | What changed |
|---|---|---|
| `backend/database.py` | `SCHEMA` list | New columns `products.is_paused / deleted_at / purged_at`; new `image_cleanup` table |
| `backend/routes/seller.py` | `pause_product`, `resume_product`, `delete_product`, `deleted_products`, `restore_product`, `update_product` | The new product endpoints; delete no longer erases at once; replaced pictures go on the clean-up list |
| `backend/maintenance.py` | `run_periodically`, `run_image_cleanup` | Also erases old deleted products and runs the Cloudinary clean-up in a background thread |
| `backend/deal_service.py`, `backend/routes/deals.py` | `purge_old_deals`, `delete_deal` | A removed deal's picture goes on the clean-up list |
| `backend/routes/accounts.py` | `update_profile_image` | The old profile picture goes on the clean-up list |
| `backend/helpers.py` | `product_dict`, `public_product_dict` | Shoppers never receive the pause/delete bookkeeping |
| `frontend/index.html` | `pe-lifecycle`, `pe-paused-note`, `deleted-panel` | Pause + Delete buttons in the Edit pop-up; the "Recently deleted" panel |
| `frontend/js/seller.js` | `loadOwnedProducts`, `deletedProductHTML`, `restoreProduct`, `togglePauseEditing`, `deleteEditingProduct` | Paused tag, recently-deleted list, restore, pause/resume |
| `frontend/js/main.js` | the "trader tools: products" section | Wires Pause and Restore |
| `frontend/css/style.css` | the block at the END, "v4: pause / delete" | Styles for the Paused tag and notes |

---

# Earlier update (v3): Fast Finger, price slash, tidy trader screen

Everything below is already in this project. If you copy the files over your own repo, **use the same paths**.
Search for the function names in the "Where to look" column to find the exact spot in each file.

## New features, in plain words

1. **Fast Finger** (new button in the bottom menu): traders post a product with a price slash and a countdown.
   When the countdown ends it shows "Ended". A trader can mark it "Sold" or delete it. Ended/sold deals stay visible
   for 24 hours and are then deleted by the server automatically.
2. **Price slash on products**: a trader can show "~~₦200,000~~ ₦140,000 · 30% OFF" on any product.
3. **Trader screen made tidy**: "+ Add product" button (form opens in a pop-up), a slim "Your listed products" list
   (name, price, quantity, Edit) and slim "Orders to fulfil" rows (buyer, condition, Save update).
4. **Edit everything** about a product in the same pop-up (name, category, price/discount, quantity, picture, description).
5. **Show quantity or just "In stock"**: chosen per product. When hidden, the exact number never leaves the server.

## Files: NEW

| File | What it does |
|---|---|
| `backend/routes/deals.py` | The Fast Finger API: `GET /api/deals`, `POST /api/trader/deals`, `POST /api/trader/deals/<id>/sold`, `DELETE /api/trader/deals/<id>` |
| `backend/deal_service.py` | `purge_old_deals()`: deletes deals 24 hours after they ended or were marked sold |
| `frontend/js/deals.js` | The Fast Finger screen: deal cards, the 1-second countdown ticker, post / sold / delete |

## Files: CHANGED

| File | Where to look | What changed |
|---|---|---|
| `backend/database.py` | `SCHEMA` list | New `flash_deals` table; new `products.original_price` and `products.show_quantity` columns (added automatically on first start, no data lost) |
| `backend/helpers.py` | `discount_percent`, `product_dict`, `public_product_dict` | Works out "30% off"; `public_product_dict` hides `stock` when the trader chose "In stock" |
| `backend/routes/shop.py` | every `public_product_dict(` | Shoppers only ever receive the public version of a product |
| `backend/routes/seller.py` | `parse_money`, `clean_product_fields`, `slash_error`, `create_product`, `update_product` | Accept `original_price` and `show_quantity`; the original price must be higher than the price; editing accepts every field |
| `backend/routes/orders.py` | `checkout()` stock check | The "not enough stock" message doesn't reveal a hidden quantity |
| `backend/maintenance.py` | `run_periodically` | Also calls `purge_old_deals` (once a minute) |
| `backend/app.py` | `create_app` | Registers the new `deals` blueprint |
| `frontend/index.html` | search for `page-deals`, `product-overlay`, `deal-overlay`, `page-trader-dashboard` | New Fast Finger screen, bottom-menu button, slimmer trader screen, two pop-up forms, one new `<script>` line |
| `frontend/css/style.css` | the block at the very END, "v3 additions" | Styles for price slash, deal cards, slim lists, pop-ups |
| `frontend/js/utils.js` | the block at the END, "Prices, stock labels and the price slash calculator" | `priceHTML`, `ribbonHTML`, `stockLabel`, `formatCountdown`, `readSlash`, `refreshSlashPreview` |
| `frontend/js/cart.js` | `getCartSummary`, `addToCart`, `changeCartQuantity` | Cope with a hidden quantity (`stock` is `null`) |
| `frontend/js/products.js` | `productCardHTML`, `productDetailHTML` | Show the price slash and "In stock" |
| `frontend/js/seller.js` | whole file (rewritten) | Add/Edit pop-up, slim lists, compact orders |
| `frontend/js/navigation.js` | `showPage` | Stops the countdown when you leave Fast Finger; opens the deals screen |
| `frontend/js/main.js` | the click handler: sections "trader tools" and "Fast Finger" | Wires the new buttons and forms |

## Rules worth knowing

- A deal runs between 5 minutes and 24 hours; a trader can have up to 10 live deals at once.
- "24 hours" counts from the moment a deal ENDS (countdown reaches zero) or is marked SOLD, whichever is first.
- The countdown uses the server's clock, so changing a phone's time can't cheat it.
- Deals are a showcase for now: there is no checkout for them (trader/buyer chat comes next).

## Delivery Phase 3: product shipping size, rates and the local pricing engine

**New settings (Render env, all optional)**
- `DELIVERY_PRICING_ENGINE=local|platform` (default `local`). Only the server decides; the page never chooses.
- `DELIVERY_LOCAL_FALLBACK=1` lets the local engine step in if the platform engine is down (off by default: delivery pricing then fails safely).
- `DELIVERY_ALLOW_STRAIGHT_LINE=1` allows a straight-line distance estimate (x `DELIVERY_STRAIGHT_LINE_FACTOR`, default 1.4) when road routing is down. Off by default and always marked on the quote.
- `PLATFORM_PRICING_API_URL`, `PLATFORM_PRICING_API_KEY`: reserved for a future delivery platform (the platform engine is a "not connected" slot for now).

**Database (added safely at startup)**: products `ship_weight_kg`, `ship_length_cm/width/height`, `units_per_package`; users `delivery_mode` (flat|dynamic); tables `delivery_rate_config` (versioned, one active) and `route_cache`.

**What it does**
- Traders add weight (kg), optional box size (cm) and units per box on each product; "Set weight" bulk tool; duplicates keep the profile. Public pages never show these fields.
- Chargeable weight = larger of real weight and volumetric weight (box volume / divisor). Many units are split into boxes of "units per box" and stacked on the shortest side, never all three sides multiplied.
- Local engine (integer kobo): base fee + banded distance (road distance, whole km rounded up) + weight surcharge + extra charges (fixed or percent), rounded up to the admin's step, never under the minimum fee. Refuses beyond the maximum distance or weight, and refuses when the admin has not set rates. No prices are built in.
- Road distance from the active map provider (TomTom, Mapbox or Google), cached 30 days.
- Admin: `GET/PUT /api/admin/delivery/rates` (each save is a new version, audit logged). The admin screen comes in Phase 6.
- Traders choose flat or dynamic delivery in Settings (dynamic needs a collection address; the card warns about products without a weight). In dynamic mode a new product needs a weight.

**Not yet connected**: checkout still uses flat fees. Dynamic quotes at checkout arrive in Phases 4 and 5.
Tests: `p6.py` (packaging, kobo maths, bands, validation, engine selection, fail-safe, isolation of roles).

## Delivery Phase 4: shipments per trader, sponsorship, combined route plan

**Database (added at startup)**: `shipments` (one row per trader per order: pickup and drop-off snapshot, items, packages, weights, distance, full fee, trader share, platform share, buyer share, promo, breakdown, route position, actual courier cost, courier, tracking, status, times), `delivery_sponsorships`, `delivery_promos`, `delivery_plans`. The money must add up (checked by the database), and a trigger refuses any change to a shipment's pricing snapshot after it is created. Only fulfilment fields (status, courier, tracking, actual cost) can change.

**How it works** (`backend/shipping/shipments.py`, used by checkout in Phase 5)
- Checkout items are grouped by trader. A dynamic-mode trader's shipment is priced by the engine from that trader's collection address to the buyer's location; a flat-mode trader keeps the existing flat fee. Both can be in the same cart. The buyer gets one combined delivery total.
- Sponsorship is worked out per shipment from that shipment's own fee only: first the trader's rule (none, fixed, percent, full, optional cap), then at most one admin promo on what is left (budget, dates, minimum order value, one trader or all). The total can never go above the fee, and one trader's sponsorship never touches another trader's shipment. A promo budget is never promised twice in one quote and is spent atomically when the order is saved.
- Combined route plan: collect from the farthest trader first, then the nearest next, then deliver. Stored per order with leg distances.
- Trader: `GET/PUT /api/trader/delivery-sponsorship`, `GET /api/trader/shipments[/id]` (own only; no courier cost, margin or buyer coordinates). Settings has a new "Cover part of delivery" card.
- Admin: `GET/POST/PATCH /api/admin/delivery/promos`, `GET /api/admin/shipments`, `PATCH /api/admin/shipments/<id>` (status, courier, tracking, actual cost). Admin sees margin = buyer share + trader share - actual cost (a platform promo is a discount the platform absorbs, not income). All changes are audit logged.
- Daily clean-up now also removes route-cache rows older than 30 days.

Not connected yet: checkout still creates flat-fee orders. Quote IDs, expiry, Paystack checks and saving shipments with the order are Phase 5. Tests: `p7.py`.

## Delivery Phase 5: delivery quotes, checkout and payment

**Database (added at startup)**: `delivery_quotes` (id, buyer, cart fingerprint, stored quote, total, expires_at, order_id).

**Flow**
1. `POST /api/checkout/quote` prices delivery for the cart and the buyer's pin (one shipment per seller, one combined total) and returns a single-use quote id, an itemised breakdown and an expiry (the admin's "quote lifetime"). The buyer sees fee, discount and "you pay" per seller; never pickup addresses, courier cost or who sponsors.
2. `POST /api/checkout` now takes `quote_id`. A cart with any dynamic-delivery seller cannot be paid without one. The server checks the quote belongs to this buyer, is unused, unexpired and matches this exact cart and drop-off point, then calculates the price AGAIN from live rates, promos and routes. If the total differs from what the buyer saw, nothing is charged: the buyer gets "The delivery price changed" and a new quote.
3. The order total sent to Paystack = items + flat fees + dynamic delivery, all worked out on the server. Payment is accepted only when the amount covers the whole total (already enforced by `settle_payment`), so paying items only is refused.
4. Shipments are saved with the order as an immutable snapshot, together with the route plan; the quote is marked used. Promo budget is spent atomically, and returned if the unpaid order is cancelled or expires (its shipments become "cancelled").

**Money rules**
- Dynamic delivery is the platform's service, so it is not added to the trader's lines. Flat-fee sellers are unchanged.
- A trader's own delivery sponsorship is deducted from that trader's earnings for that order only. Platform promos are absorbed by the platform.
- If every line of a seller is refunded after a dispute, the buyer's refund includes that seller's delivery fee.
- Paid shipments move from "pending" to "awaiting pickup".

**Screens**: the checkout window has "Set exact delivery location" (map picker, GPS, saved addresses with their pins) and shows the delivery breakdown, total and how long the price is held. My orders carries a per-seller `delivery` list.
Deals keep today's behaviour (no delivery fee). Tests: `p8.py`. Cache v7.

## Admin delivery switch, Fast Finger previews and search, better map (v9.4)

**Admin "Delivery" tab: who delivers?** One switch (`platform_settings`, off by default). ON = Stech Mart collects, ships and delivers: sellers on dynamic delivery are priced by distance and weight and buyers pay Stech Mart. OFF = every seller delivers themselves and is credited the delivery fee they set (the old flat-fee behaviour), whatever their own mode says. `GET/PUT /api/admin/delivery/platform`, audit logged, with a confirmation pop-up. Orders already placed keep how they were priced; a price a buyer saw just before a switch is refused at payment and re-quoted. The trader's delivery card says when the switch is off.

**Fast Finger**
- Deals have a category and up to 4 extra pictures, and the description can be 1000 characters. Existing deals become "General".
- Tapping a deal's picture, title or text opens a preview page like a product's: swipe gallery with enlarge, category and shop (verified badge), price and % off, live countdown, how many are left, full description, Add to cart, Visit shop, Share link (`?deal=ID`), and more live deals from the same shop or category.
- Search bar (item, shop, category; every word must match) and category chips with counts on the Fast Finger screen. `GET /api/deals?q=&category=`, `GET /api/deals/categories`, `GET /api/deals/<id>`.
- The deal form has a category list (or type a new one) and extra pictures; removed pictures are queued for clean-up like product pictures.

**Map picker**: taller map, a "Full view" button (map fills the screen, Back button at the top left, "Use this spot" at the bottom, Esc also goes back), a "my location" button on the map, tap or drag to place the pin.
Tests: `p8.py` (switch), `p9.py` (deals). Cache v9.

## Delivery Phase 6 — trader shipments and admin delivery management
- **Trader**: "Your shipments" section on the Orders to fulfil page (own shipments only: items, distance, weight, delivery fee, buyer paid, sponsored by you / Stech Mart, pickup stop, courier, tracking, status). Courier cost and margin are never sent to traders.
- **Admin → Delivery tab**: rates editor (distance bands, weight bands, extra charges, limits, quote validity; each save is a new version), promo campaigns (create, pause/resume, budget used), shipments table with status filter and paging, summary (buyers paid, sponsorship, courier cost, margin) and an edit dialog for status, courier, tracking and actual cost. Price fields stay locked.
- Backend: `GET /api/admin/shipments/summary`; admin shipment list now includes seller and buyer names.
- No database changes. Service worker cache bumped to v10.

## Delivery Phase 7 — hardening and deploy prep (+ small requests)
- Promo form: pick the seller from a searchable list (no more typing an ID); the promo table shows the seller's shop name.
- Product / Fast Finger / seller previews: the description shows 2 lines with a small ▾ / ▴ arrow to unfold and fold it (arrow only appears when the text is longer).
- Security review done (see DELIVERY-SETUP.md): auth on every delivery route, map key leak test for all providers, parameterised SQL.
- New: `DELIVERY-SETUP.md` (env vars, go-live checklist); delivery variables added to `render.yaml`. Cache bumped to v11.

## v9.5 — small UI changes
- Settings sections: the "Enlarge" / "Fold back" words are gone, only the ▾ / ▴ icon remains (the words show as a tooltip and for screen readers).
- Notifications: "Mark all as read" now sits at the top of the list on the main notifications page. Cache bumped to v12.
- Description arrow renamed internally (desc-toggle) so it cannot clash with the Settings toggle styling.

## v9.6 — free vs paid delivery under dynamic delivery
- Under dynamic delivery, only items the seller marked "Delivery fee" are charged to the buyer, priced from the buyer's location, weight and size. "Free delivery" items cost the buyer nothing: they ship in the same parcel and the seller covers the extra shipping they add (like a sponsorship). A cart of only free items has a ₦0 delivery fee.
- Product cards, product page and cart now say "Paid delivery" (price worked out at checkout) instead of the old flat figure when the seller is on dynamic delivery; the cart no longer adds the flat fee for those items.
- Products carry `dynamic_delivery` for shoppers. The product editor explains that the fee amount is only used when the seller delivers themselves. Cache v13.

## Smart Discovery — Phase 1: geographic smart search + hashtags
- **Smart search** (`POST /api/search`, `backend/smart_search.py`): the search bar now understands what and where. "Cosmetic shops in my area", "ankara in Lagos", "#skincare" and plain product words all use the same box. Shops are grouped into NEAREST AREA, OTHER NEARBY AREAS, CITY, STATE and OTHER STATES (each sorted by distance, empty sections hidden, unrelated shops never shown). Products below are ranked by relevance plus how close their shop is.
- Real data only: shop locations come from each trader's registered pickup address (area, city, state, coordinates); the shopper's position comes from their saved address or GPS (shared with one tap, kept in memory, sent in the request body, never stored or put in a URL). A place named in a query ("in Lagos") is used only if a registered shop is really there. Without a location the shopper still sees matches and a "Use my location" button. Shop coordinates and addresses are never sent to shoppers.
- **Hashtags**: product editor field (up to 8) and shop profile field (up to 10). They are cleaned (lowercase, letters/digits, 2–30 chars), de-duplicated, spam words dropped, and searchable; the normal product search finds them too. Tap a hashtag on a product or shop page to search it.
- Database (additive): `products.hashtags`, `users.shop_hashtags`, indexes. Cache v14.

## Smart Discovery — Phase 2: trader links, link warning, search visibility (+ banner redesign)
- **Shop banner redesign** (all shops/profiles): much taller cover that fades softly into the page, round profile picture overlapping its lower edge, name, badge, rating and description readable over the fade; responsive (phone, tablet, desktop). New default banner `frontend/images/default-banner.jpg`, with the old colour gradient as the fallback if the image can't load.
- **Social and business links**: Settings → "Social and business links" (Instagram, Facebook, TikTok, WhatsApp, S-Chat, up to 2 websites; add, edit, remove in one save). Shown as brand icons on the public shop page. Handles (@name) and WhatsApp numbers with country code are accepted and turned into https links. Strict HTTPS-only validation (`backend/links.py`): no http, javascript:, data:, file:, credentials, ports, IP addresses, localhost, look-alike (punycode) hosts or link shorteners; social links must really be on that network's domain.
- **"Leaving Stech Mart?"** warning with the destination domain, Cancel / Continue; Continue opens a new tab with `noopener,noreferrer`.
- **Search visibility** card on the trader dashboard (7/30/90 days): shop and product appearances in search, product clicks from search, profile visits, discovery through hashtags and through location search, a daily bar chart and most-shown products. Counters only (`discovery_daily`, `discovery_products`): no search words, shopper ids or positions are stored; a trader's own searches and visits are not counted; analytics failures never break search. Old rows are cleaned after 180 days.
- Database (additive): `trader_links`, `discovery_daily`, `discovery_products`. Cache v16.

## v9.7 — front-end fixes
- Edge-to-edge: the browser's default 8px page margin is reset (`html, body { margin: 0 }`), so the header, shop banner and bars touch both viewport edges.
- No keyboard auto-launch on touch devices: dialogs and screens focus a text field only on desktop (`focusIfDesktop`); phones/tablets focus buttons only.
- iPhone zoom: every text input/select/textarea is 16px on touch devices (viewport stays zoomable for accessibility).
- Profile pictures stay circular (`flex-shrink:0; aspect-ratio:1/1; object-fit:cover`).
- Search visibility moved from the products dashboard to the More tab; the More tab is now two balanced columns (stacked on phones).
- Social icons: `LINK_ICON_PATHS` in js/trader-links.js lets you use your own images (folder frontend/icons/social/); falls back to the built-in icons.
- Service worker cache v17.

## v9.8 — More tab side menu
- Trade management ("More") is now a left menu + one panel (Summary, Statistics, Search visibility, Buyer chat), with links to Products, Orders, Fulfilled orders, Notifications, Activity and My purchases. Text only, no emojis. The menu scrolls with the page (not sticky). Phones keep the original stacked layout. Service worker cache v18.

## v9.9 — More tab rows (desktop)
- Desktop More tab is three full-width rows (Overview, Shop, Account) with icon pills, then the Summary (clickable count cards that open Products / Orders / Fulfilled / Notifications, and the 3 newest notifications that tap to open). Statistics, Search visibility and Buyer chat open as their own screen; the back arrow returns to the rows. All other pills open their existing pages with the usual back button. Phones keep the stacked layout. Service worker cache v19.

## v9.10 — More tab layout bug
- Cause of the More tab sitting on the right: old desktop rules in trader-responsive.css put everything except the notifications panel into a third grid column (and pushed it right whenever notifications existed). Those rules are replaced by one simple rule (back arrow + title row, everything else full width). Count badges use the body font. Service worker cache v20.

## v9.11 — Shop links
- Websites reduced from 3 to 2. New **S-Chat** link (one per shop, https only) with the S-Chat logo (`frontend/icons/social/schat.png`, set in `LINK_ICON_PATHS`; falls back to a chat icon). Database constraint updated automatically on start. Service worker cache v21.

## v9.14 – Cloudflare and Google sign-in (all off until configured)
- Turnstile human check on sign up, log in and forgot password. Verified on the server; needs `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY`.
- `TRUST_CLOUDFLARE=1` reads the real visitor IP from `CF-Connecting-IP`, only for requests that come from Cloudflare's published ranges.
- "Continue with Google" (`POST /api/auth/google`, needs `GOOGLE_CLIENT_ID`): sign in, sign up, link by verified email; two-step sign-in still applies; admins refused.
- `GET /api/public-config` gives the page its public keys.
- Database: `users.google_sub` (unique when set). Automatic.
- vercel.json CSP allows challenges.cloudflare.com and accounts.google.com/gsi. See CLOUDFLARE-GOOGLE-SETUP.md.
- Service worker cache: stech-mart-v25.

## v9.13 – Chat redesign
- The 💰 button is gone from the message box. "Make an offer" (buyer) / "Make a special offer" (trader) now lives in the "…" menu of each shared product card, next to Reply and Report.
- Pressing and holding a message or shared product card (about half a second) opens the same menu. The offer dialog opens prefilled with that product.
- The pinned product bar under the chat header keeps a View button and an offer button.
- The menu opens upward when there is no room below, so it is never cut off.
- Long words and links wrap inside bubbles; product cards, images and the composer no longer overflow on phones.
- Backend: the offer route accepts an optional `product_id` (same shop only) and re-pins the chat to it. No database changes.
- Phones: an open conversation fills the screen like WhatsApp. Only the messages scroll; the message box stays pinned at the bottom and rides above the keyboard (visualViewport).
- Service worker cache: stech-mart-v24.

## v9.12 — Security and experience upgrades
- **Chat safety notice**: a message that tries to move payment outside the app (pay me directly, account numbers with a bank name, crypto, gift cards...) now shows a gentle "Pay only inside STECH MART" note under it for both people (`safety: off_platform` on the message). Admin flagging is unchanged.
- **Payout hold**: changing the payout bank account to a *different* one pauses payouts for 24 hours (`PAYOUT_HOLD_HOURS`), tells the trader by notification, and says so in the answer. First-time setup and re-saving the same account start no hold.
- **Two-step sign-in for everyone (optional)**: Settings → "Two-step sign-in" (marked Recommended, starts open while it is off) plus a skippable bar ("Later" hides it for 7 days). Authenticator app (TOTP), 10 one-time recovery codes, replay protection, rate limits, turn off with password + code. Admins keep their own existing MFA. Needs `MFA_ENCRYPTION_KEY` (already required in production); without it the card and bar simply do not appear. New tables: `user_mfa`, `user_mfa_recovery_codes`. Endpoints: `/api/account/mfa*`, `/api/auth/mfa/login`.
- **Where you're signed in**: Settings → "Where you're signed in" lists devices (browser and system, masked IP, last active) with a Sign out button each. Signing a device out works at once. Logout-all, password change and password reset end all listed devices. New table `user_sessions`; tokens carry a session id (older tokens keep working until they expire).
- **Price-drop alerts**: shoppers who liked a product are notified when its price goes down (once per product per 24 h, also for bulk price changes). Switch in Settings → Notifications (`users.price_alerts`).
- Service worker cache v22.
