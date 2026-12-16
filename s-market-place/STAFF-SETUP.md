# Admin & staff system (v9.15) — setup

## Render environment variables
| Variable | Purpose |
|---|---|
| `SUPER_ADMIN` | The ONE super admin's user id, e.g. `1` or `ID1`. If unset, the lowest id in `ADMIN_USER_IDS` is used. |
| `INVITE_BASE_URL` | Your Vercel address, used in invite links (falls back to the first `ORIGINS` entry). |
| `ADMIN_IDLE_MINUTES` | Idle sign-out for staff/super admin (default 30). |
| `MFA_ENCRYPTION_KEY` | Unchanged — permanent private Fernet key. Never change or commit it. |

`ADMIN_USER_IDS` keeps working: those people become **"older admins"** (all countries) until the super admin opens **Admin > Staff > Make staff of a country** and gives them a role and country.

## First steps
1. Sign in as the super admin, open **Admin > My security**, set your 6-digit PIN (needs your password once).
2. **Admin > Countries**: Nigeria exists; set its admin limit (1–3) or add countries.
3. **Admin > Staff**: pick email, country, role (Moderator, Support, Finance, Lead) and link lifetime, then send the one-time link. The invitee sets a password, then an authenticator and a PIN. Staff must use a dedicated email, not a shopping account.

## What needs a PIN
Every sensitive change (hiding/removing products, suspensions, notices, disputes, payouts, verifications, role changes, reversals, exports). Super-admin-level changes (plan prices, country limits, extra permissions, invites) also need your password. Five wrong PINs lock it for 30 minutes and alert the super admin.

## Not built yet
Cross-border selling approval by the destination country's admin (planned next).
