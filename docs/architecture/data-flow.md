# Data flow

_v0.2 · 2026-12-09 (after adversarial review) · how data moves between people, our server and outside services. Tables: [data-model.md](data-model.md). Step-by-step processes: [process-flows.md](process-flows.md)._

## 1. System context (who talks to whom)
```mermaid
flowchart LR
  C([Customer<br/>browser / phone])
  S([Staff / Owner<br/>portal on phone])
  subgraph VPS["EU VPS (Docker)"]
    W[Django web<br/>storefront + portal + API]
    J[shop_tick job<br/>every minute]
    DB[(PostgreSQL)]
    M[(Media files)]
    A[Umami / Plausible<br/>own DB]
  end
  PP[PayPal<br/>Orders v2]
  G[Google OAuth]
  SC[Sendcloud]
  TG[Telegram Bot API]
  GM[Gmail SMTP]
  AI[AI provider<br/>API from owner]

  C -- pages, cart, checkout, chat --> W
  S -- orders, stock, settings --> W
  C -- PayPal popup --> PP
  W -- create / capture / refund / re-fetch --> PP
  PP -- signed webhooks --> W
  W -- login --> G
  W -- labels, tracking --> SC
  SC -- tracking webhooks --> W
  J -- alerts --> TG
  J -- emails --> GM
  W -- chat with read-only tools --> AI
  C -. cookie-free page views .-> A
  W <--> DB
  J <--> DB
  W <--> M
```

**Trust rules on every arrow**
| From | Trusted for | Never trusted for |
|---|---|---|
| Customer browser | ids, qty, form fields, choices | prices, totals, discounts, payment state, option eligibility |
| PayPal browser callback | "something happened, go check" | money: our server **re-fetches** from PayPal and runs the gate (D0006) |
| PayPal webhook | after signature check + re-fetch only | the payload itself |
| Sendcloud webhook | shipment status (after signature check) | order status or money |
| AI provider | text to show | any action: tools are read-only and chosen by the server |
| Staff | non-PayPal payments with a reference, physical steps | PayPal rows, totals, prices (staff), cost / profit (staff can't see) |

## 2. Price flow (one engine, frozen on the order)
```mermaid
flowchart LR
  V[Variant.price] --> Q
  OL[Active OfferLine<br/>+ qty left] --> Q
  CP[Coupon rules<br/>+ uses left] --> Q
  SH[ShippingMethod fee<br/>+ free from 60] --> Q
  SET[ShopSettings<br/>deposit %, min] --> Q
  Q{{"quote<br/>base → offer → coupon → shipping → deposit"}}
  Q --> DR[Cart drawer]
  Q --> CK[Checkout page<br/>+ signed fingerprint]
  CK -->|submit| PO["place_order<br/>re-quote + compare"]
  PO --> ORD[(Order + OrderLines<br/>frozen prices, total, deposit)]
  ORD --> PA[PaymentAttempt amount<br/>from the frozen order]
  ORD --> RC[Receipt PDF, emails, reports]
```
- The same `quote()` feeds the drawer, the checkout and the order. The browser only shows numbers.
- After placement the **order is frozen**. Later price, offer or coupon changes never touch it.
- The coupon discount is split across lines (`coupon_share`) so profit per line is right.

## 3. Stock flow (per variant)
```mermaid
flowchart TB
  P[Purchase line] -->|new lot| L[(StockLot qty_left)]
  L --> OH[VariantStock.on_hand]
  OH --> AV["available = on_hand − reserved"]
  PO[place_order] -->|reserve| R[StockReservation active<br/>VariantStock.reserved +]
  R -->|cancel / expire / reject / refused| REL[released<br/>reserved −]
  R -->|deliver| CON[consumed<br/>FIFO from oldest lots]
  CON --> OLL[(OrderLineLot<br/>lot, qty, unit_cost)]
  OLL --> CP[OrderLine cost_total, profit]
  RET[Return received] -->|back to stock| L
  RET -->|damaged| DL[(DamagedLot)]
  DL -->|repair| L
  DL -->|write-off| LOSS[Loss at cost]
  ADJ[Owner adjustment] --> L
```
- Reservations change only `reserved`. Lots change only at delivery, return, adjustment and purchase.
- Every change of a lot or damaged lot writes a `StockMovement` row (append-only).
- Offer qty is a **slice** of normal stock: `OfferUse` reserves it next to the stock reservation, it never adds stock.

## 4. Money flow (ledger, D0004 / D0006)
```mermaid
flowchart TB
  subgraph IN["Money in"]
    PPC[PayPal capture] --> GATE{"record_verified_capture<br/>re-fetch, amount, EUR, merchant,<br/>custom_id, attempt state"}
    GATE -->|fit| PAY[(Payment kind=payment<br/>method=paypal)]
    GATE -->|authentic but odd| PAYR[(Payment + needs_review)]
    GATE -->|not authentic| NONE[no row, alert]
    STF[Staff: cash, or card / bank<br/>with reference] --> SP[(Payment method≠paypal<br/>recorded_by=staff)]
  end
  subgraph OUT["Money out / corrections"]
    RF[Owner refund] --> RA[RefundAttempt] --> PR[(Payment kind=refund)]
    CR[Cancel / return / refused] --> OC[(OrderCredit)]
    REV[Owner reversal non-PayPal<br/>or PayPal chargeback event] --> PV[(Payment kind=reversal)]
    WIN[PayPal dispute won] --> RI[(Payment kind=reinstatement)]
    MR[Owner manual refund<br/>cash / card / bank] --> MRP[(Payment kind=refund<br/>+ OrderCredit)]
  end
  PAY --> BAL
  PAYR --> BAL
  SP --> BAL
  PR --> BAL
  OC --> BAL
  PV --> BAL
  RI --> BAL
  MRP --> BAL
  BAL{{"balance = (total − credits) − paid"}}
  BAL --> ST[Order transitions<br/>confirm A/B, deliver needs 0]
  BAL --> REP[Reports R1, R3, R4]
```
- Nothing writes a PayPal row except the gate. DB checks make a staff-authored PayPal row impossible.
- Order status reads the balance; nobody sets "paid" by hand.
- Final statuses (Cancelled, Expired, Rejected, Delivery refused) get a **closing credit**, so R3 and the "Pay balance" button only ever see active orders.

## 5. Notification flow
```mermaid
flowchart LR
  EV[Domain event<br/>placed, confirmed, payment, shipped,<br/>needs_review, low stock, job dead] -->|same transaction| OB[(NotificationOutbox)]
  OB --> TICK[shop_tick after commit]
  TICK -->|customer| EM[Gmail SMTP email IT/EN]
  TICK -->|owner / staff| TGM[Telegram message<br/>order no., total, portal link<br/>no address, no phone]
  TGM -->|fails| EM2[email fallback]
```

## 6. Report flow (read-only)
| Report | Reads |
|---|---|
| R1 Daily dashboard | Order (today), Payment, VariantStock, OrderLineCost.profit 🔒 |
| R2 Sales summary | Order, OrderLine (net of returns), coupon_share, offer_line |
| R3 Dues | Order + computed balance, age |
| R4 Cash collection | Payment (method, recorded_by, day) |
| R5 Profit 🔒 | OrderLineCost ← OrderLineLot, net of ReturnLine.cost_amount |
| R6 Rate change 🔒 | StockLot per variant (old vs new unit_cost), OrderLineLot |
| R7 Stock status | VariantStock, StockLot (value at cost 🔒) |
| R8 Purchase register | Purchase, PurchaseLine, Supplier |
| R17–R20 | ReturnLine / DamagedLot, OfferLine / OfferUse, Review, CouponUse |

🔒 = owner only. Staff screens never select cost columns.

## 7. Personal data flow (GDPR)
| Data | Where it lives | Who sees it | Kept |
|---|---|---|---|
| Name, email, mobile, addresses | User, CustomerProfile, Address, Order snapshot | customer, staff (orders), owner | account: until deleted · orders: anonymised, kept for the legal period |
| Payment details | **At PayPal only.** We store ids, amounts, fee | owner | with the order |
| Gift note | OrderLine | staff on the order. Not in the guest "placed" email | with the order |
| Chat text | ChatMessage | owner (quality) | 30 days |
| Consent versions | ConsentRecord, Order | owner | with the account / order |
| Webhook raw body | PayPalWebhookEvent | owner (support) | until `purge_after` |
| Telegram | chat_id of staff only | — | while linked |
| Analytics | Umami DB, no cookies, no customer ids | owner | per Umami settings |
| Logs | ActivityLog, app logs | owner | **no PII** in data / logs |
