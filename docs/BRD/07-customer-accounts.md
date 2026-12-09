# 07 — Customer accounts

_Status: draft v0.1 · 2026-12-09 · links: [overview](00-overview.md) · [02 orders & payments](02-orders-payments.md) · [decision 0005](../decisions/0005-customer-auth-google-first.md)_

## 1. Sign-up and login
| Rule | Detail |
|---|---|
| First login | **"Continua con Google / Continue with Google" only.** There is no separate sign-up form. The account is created on the first Google login. |
| Email | Taken from Google, and **fixed**: the customer cannot change it. It is already verified by Google. One email = one account. |
| Name, photo | Pre-filled from Google. The name can be edited, the email cannot. |
| Password login | Optional. A Google-only account has no password. In **Settings → Set password** the customer can add one, and can then also log in with email + password. |
| Forgot password | Only for accounts that have set a password. A Google-only account is told "Use Continue with Google". |
| Login entry points | Header icon (person), checkout ("Log in for faster checkout"), order tracking page |
| Language | The login pages and emails follow the site language (IT/EN) |

## 2. Profile (Il mio profilo / My profile)
Fields:
- Full name *
- Email (read-only, from Google)
- Mobile * (Italian format, as in checkout)
- **Addresses** * (at least one): label (Casa, Ufficio…), recipient name, street, CAP, city, province, phone, delivery notes, "default" flag. The customer can save several, e.g. for gift recipients.
- Optional: date of birth (for a birthday offer), preferred language, newsletter consent

### Account levels and Verified customer
| Level | How a customer gets there |
|---|---|
| Guest | Not logged in |
| Registered | Logged in with Google + **profile complete** (name, mobile, at least one address) |
| **Verified ✔** | Registered **and at least one order Delivered and fully paid** (not cancelled, not refused). Set automatically when the staff marks that order Delivered. |

| Payment option | Guest | Registered | Verified ✔ |
|---|---|---|---|
| A. Pay in full (PayPal) | ✔ | ✔ | ✔ |
| B. Deposit + COD | — | ✔ (the deposit protects the shop) | ✔ |
| C. Order now, pay later | — | — | ✔ |

- An incomplete profile shows a short "Complete your profile to unlock cash on delivery" prompt.
- After the first successful delivery the customer sees "Sei un cliente verificato ✔ — ora puoi ordinare senza anticipo e pagare alla consegna".
- **Auto-revoke:** if a later order is marked _Delivery refused_ (customer did not take it or did not pay), Verified is removed automatically. The owner can restore it.
- The owner can also mark a customer Verified by hand, e.g. a known in-store customer, with a note.
- Staff see the level badge on every order and in the customer list.

_Phase 2 option:_ confirm the mobile with an SMS code (OTP). This adds an SMS cost.

## 3. Settings (Impostazioni / Settings)
- **Set password** (if none) / **Change password** (if set)
- Login methods: Google connected ✔, password on/off
- Language: IT / EN
- Email notifications: order updates (always on), offers & newsletter (opt-in)
- **Log out of all devices**
- **Privacy (GDPR):** download my data (JSON/PDF), delete my account. Order records are kept anonymised for the legal retention period.

## 4. Order history (I miei ordini / My orders)
- List: order number, date, items (thumbnails), total, **status**, **payment badge** (Paid / Due € X)
- Detail: items, gift note, address, status timeline, payments ledger (what was paid, how, when), balance due
- Actions:
  - **Pay balance** with PayPal, when something is due
  - **Reorder**: puts the same items in the cart at current prices
  - **Request cancellation**, while the order is still New or Confirmed. Staff approve it in the portal.
  - **Download receipt** (PDF)
  - Contact the shop about this order (prefilled contact form)
- Guest orders placed with the same email are **attached automatically** on the first login.

### My reviews
List of my reviews (stars, comment, status: published / hidden with reason). Edit or delete. Products I received but have not rated yet appear with a "Rate it" button.

## 5. Wishlist
The demo's ♥ favourites are saved to the account when logged in, and the localStorage list merges on login, so they show on every device.

## 6. Extra ideas (suggested, owner decides)
| Priority | Feature | Why |
|---|---|---|
| Should | **Saved gift recipients** (address book with names) | Gift shop customers ship to others often. Checkout becomes one tap. |
| Should | **Occasion reminders**: "Mamma's birthday 14 May, remind me 7 days before" | Brings repeat sales, and fits a gift shop well |
| Should | Order status emails + "Track" button | Fewer "where is my order" calls |
| ✔ In scope | Product ratings & reviews | See [11-reviews.md](11-reviews.md) |
| Should | Birthday coupon | Automatic personal coupon, see [12 §5](12-coupons.md) |
| Could | Loyalty points | Later, after enough repeat customers |
| Could | Login with Apple / Facebook | Only if customers ask for it |

## 7. Checkout and accounts
- **Guest checkout stays possible**, but only with option A (pay in full by PayPal). Option B needs a Registered account, option C a Verified one (§2). → owner question Q9.
- A logged-in customer gets the name, phone and default address pre-filled, and picks another saved address in one tap.
