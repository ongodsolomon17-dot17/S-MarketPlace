# Cloudflare and Google sign-in setup

Everything below is already in the code and **switched off**. Nothing changes for your users until you add the environment variables on Render. You can turn each piece on separately and turn it off again by deleting its variable.

## 1. Cloudflare in front of the site (do this first)
You need a domain you own (for example `stechmart.com`).
1. Add the domain to Cloudflare and change the nameservers at your registrar.
2. DNS records, both **proxied** (orange cloud):
   - `www` → CNAME to your Vercel project (`cname.vercel-dns.com`), then add `www.stechmart.com` in Vercel → Domains.
   - `api` → CNAME to your Render service host (`s-marketplace.onrender.com`), then add `api.stechmart.com` as a custom domain in Render.
3. SSL/TLS → set the mode to **Full (strict)**.
4. Update the addresses:
   - Render: `FRONTEND_ORIGIN=https://www.stechmart.com`
   - `frontend/js/config.js`: set the API address to `https://api.stechmart.com`
   - `frontend/vercel.json`: in `connect-src` add `https://api.stechmart.com`
   - Paystack dashboard: update the callback/website address if you set one.
5. WAF → Rate limiting: add a rule for `/api/login`, `/api/register` and `/api/password/forgot` (for example 20 requests per minute per IP).
6. **Do not challenge or block Paystack.** Paystack posts to the API, so add a WAF "Skip" rule for the path that contains `/api/paystack` (or your webhook path) and for the Paystack IPs listed in their docs.

### Real visitor address (needed for rate limits and login history)
After step 2 works, set on Render: `TRUST_CLOUDFLARE=1`.
The API then reads the visitor's real address from Cloudflare's `CF-Connecting-IP` header, but only when the request really came from a Cloudflare server, so nobody can fake it by sending that header themselves. Leave it unset until the API address goes through Cloudflare, otherwise nothing changes.

## 2. Turnstile ("are you human?")
1. Cloudflare dashboard → Turnstile → Add site. Domain: `www.stechmart.com` (add `localhost` only while testing). Mode: **Managed**.
2. Render environment variables:
   - `TURNSTILE_SITE_KEY` = the site key (public)
   - `TURNSTILE_SECRET_KEY` = the secret key (private; never put it in the frontend)
3. Redeploy. The check now appears on Sign up, Log in and Forgot password, and the server verifies every attempt. Both keys must be set; with either one missing it stays off.
4. The Vercel CSP in `frontend/vercel.json` already allows `challenges.cloudflare.com`.

## 3. Continue with Google
1. Google Cloud console → APIs & Services → Credentials → Create credentials → **OAuth client ID** → Web application.
2. Authorized JavaScript origins: `https://www.stechmart.com` (and your `*.vercel.app` address while testing). No redirect address is needed.
3. Render environment variable: `GOOGLE_CLIENT_ID` = the client ID (public).
4. Redeploy. A "Continue with Google" button appears under the login/sign-up form.

How it behaves:
- A brand new person is asked whether they want to buy or sell (and a shop name for traders), then the account is created with the email already verified.
- If the Google email matches an existing account, Google is linked to it. If that account's email was never verified, its old password is thrown away and old sign-ins are signed out, so nobody can pre-register someone else's email.
- Accounts with two-step sign-in still have to enter their authenticator code.
- Admin accounts can never use Google; they keep password + authenticator.
- Google-only members can set a password any time with "Forgot password?".

## Variables at a glance
| Variable | Purpose | Secret? |
|---|---|---|
| `TURNSTILE_SITE_KEY` | Turnstile widget key | No |
| `TURNSTILE_SECRET_KEY` | Server-side check | **Yes** |
| `TRUST_CLOUDFLARE` | `1` = read real IP from Cloudflare | No |
| `CLOUDFLARE_EXTRA_RANGES` | Optional, extra Cloudflare IP ranges, comma separated | No |
| `GOOGLE_CLIENT_ID` | Enables Google sign-in | No |
