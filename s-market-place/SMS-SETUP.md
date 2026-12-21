# SMS phone verification: setup guide

Buyers and traders verify their phone number with a 6-digit text. When it is switched on, a verified phone is needed **before a first paid order and before payouts** (not at sign-up). Everything is chosen and secured on **Render**; nothing secret is ever in the website code.

## 1. Pick the company (Render → Environment)
Set `SMS_PROVIDER` to one of the names below, then add that company's keys. A chosen company without its keys is **OFF**; it never falls back to another company.

| `SMS_PROVIDER` | Needed variables | Notes |
|---|---|---|
| `twilio` | `SMS_ACCOUNT` (Account SID), `SMS_API_SECRET` (Auth Token), `SMS_SENDER` (From number, or a Messaging Service SID starting `MG`) | We make the code, Twilio delivers it. |
| `twilio_verify` | `SMS_ACCOUNT`, `SMS_API_SECRET`, `SMS_SERVICE_ID` (Verify Service SID, starts `VA`) | Twilio makes and checks the code. |
| `vonage` | `SMS_API_KEY`, `SMS_API_SECRET`, `SMS_SENDER` | |
| `termii` | `SMS_API_KEY`, `SMS_SENDER` (approved sender ID) | Optional `SMS_BASE_URL` (https) if your account uses another Termii host. |
| `africastalking` | `SMS_ACCOUNT` (username), `SMS_API_KEY` | Optional `SMS_SENDER`; optional `SMS_BASE_URL` (https, e.g. the sandbox). |
| `infobip` | `SMS_API_KEY`, `SMS_SENDER`, `SMS_BASE_URL` (https, from your Infobip portal) | |

Optional safety settings:
- `SMS_DAILY_LIMIT` (default `500`): the most texts the whole platform may send per day. This stops "SMS pumping" fraud bills.
- `SMS_VERIFY_REQUIRED` (default `1`): set `0` to keep SMS on but stop requiring it before first order / payouts.

Leave `SMS_PROVIDER` empty and the feature is simply off; nobody is blocked.

## 2. How it is protected
- The code goes **only to the number saved on the signed-in account**, never to a number typed into the request.
- Codes are stored hashed, last 15 minutes, allow 5 wrong tries, and a new code kills the old one.
- Limits: 1 text per minute and 5 per hour per person, 5 per day per number, 8 requests per 15 min per IP, and the platform daily cap above.
- A verified number belongs to **one account only**. Changing the number clears the verification.
- Provider errors, keys and codes are never shown to visitors or written to the logs.
- Make sure your sender/country settings at the company only allow the countries you actually launch in (this is the best defence against pumping).

## 3. Test it
1. Add the variables on Render and redeploy.
2. Sign in, Settings → Security shows **Phone: … Not verified → Verify my phone**.
3. Enter the code you receive. The badge turns **Verified**.
4. A buyer with an unverified phone who tries a first checkout (or a trader requesting a payout) is asked to verify first; the screen opens by itself.

## 4. Adding another company
Add one small function in `backend/sms_service.py` and one line in `PROVIDERS`. Nothing else changes.
