# 13 — Website AI chat bot

_Status: draft v0.1 · 2026-12-09 · decision: [00 §6.1 Q33](00-overview.md) · plan: plan-016_

## 1. Goal
A small chat window on the storefront that helps customers in IT and EN, at any hour, without staff.

## 2. What it can do (v1)
| Can | How |
|---|---|
| Answer shop questions | From the **published** content pages (FAQ, shipping, returns, terms, about) and shop settings (free-shipping limit, COD area, hours) |
| Find products | Searches the live catalogue: name, category, occasion, recipient, price range, in stock / on offer. Shows product cards with a link |
| Order status | **Logged-in customer only, own orders only:** status, items, balance due, tracking link. Guests are sent to the order-tracking link in their email |
| Hand over to a human | "Talk to the shop": shows phone, WhatsApp link and contact form |

## 3. What it can never do
- Change anything: no orders, payments, prices, stock, coupons, accounts. It has **read-only** tools.
- See other customers' data, purchase costs, profit, staff notes or the portal.
- Give a discount or a price that is not the server price. Prices shown always come from the same pricing engine as the shop.
- Make promises the policies do not make (refunds, delivery dates). When unsure it hands over to a human.

## 4. Rules
- The AI provider's API key is given by the owner and lives only in server settings (`.env`), never in the browser.
- The browser talks only to our server. Our server calls the AI provider with a fixed system prompt and only the read-only tools above.
- Customer text is treated as untrusted (prompt injection). Tool access is decided by the server from the logged-in session, never from what the model asks for.
- Rate limit per visitor and a monthly spend cap (owner setting). When the cap is reached the bot shows the contact options instead.
- Privacy: chats are kept 30 days for quality checks, then deleted. The privacy policy mentions the bot and the provider.
- The owner can turn the bot off in one tap, and edit its welcome text and extra "house answers" in the portal.

## 5. Portal
- Settings: on / off, welcome text IT / EN, monthly spend cap, house answers.
- Chats list (last 30 days) with a "bot could not answer" filter, so the owner can add FAQ entries.

## 6. Open
- Which AI provider and model: the owner will give the API. Plan-016 keeps the provider behind one adapter.
