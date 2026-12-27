# Legitimate Interest Assessment (LIA): storefront statistics and security log
_Draft for the owner's adviser · 2026-12-27 · Plan: [plan-026](plan.md) · Decision: [D0014](../decisions/0014-own-visitor-analytics.md)_

**Controller:** [company name, address, VAT no.: from the real company data, plan-015 Q8]
**Contact for privacy requests:** [e-mail]
**Processings assessed:**
- **A.** Level 1 visitor statistics.
- **B.** The security access log.

Level 2 (a customer's product history) is **not** based on legitimate interest. It is based on consent, so it is not
part of this assessment.

Not legal advice: a structured draft (purpose test, necessity test, balancing test) for the adviser to check and sign
off.

---

## A. Level 1 visitor statistics

### 1. Purpose test: is there a legitimate interest?
- **Interest.** To know how the online shop is used, so the business can decide what to stock, show and promote and
  where its visitors come from. Examples: which products are viewed, added to the cart and bought; which pages are
  read; which sources (search engine, social network, direct) bring visitors; phone or computer; country.
- **Is it lawful and real?** Yes. Measuring the audience of one's own website is a normal, expected business need.
  Recital 47 GDPR accepts legitimate interests where a reasonable expectation exists. The Garante guidelines
  (10 June 2021) treat first-party aggregate statistics with minimised identifiers as comparable to technical tools.
- **Who benefits?** The shop, and indirectly the visitors, through better product choice and an easier site.

### 2. Necessity test: is the processing needed, and is there a less intrusive way?

| Data | Why it is needed | What is NOT collected |
|---|---|---|
| Daily visitor hash (from IP + browser family + a salt that changes daily) | count unique visitors per day; without it every page view would count as a new person | the IP itself is never stored; the salt is deleted after the day and the hash is blanked after the daily rollup, so days cannot be linked |
| Page type / product / category / content page | the core of the statistics | no full address, no query string, no order / account / checkout / payment pages |
| Time cut to the hour | traffic by time of day | no minute or second |
| Referrer domain | source of the visit | no full referring URL |
| Device class, browser family, language, country | understand the audience (phones vs computers, tourists vs locals) | no full user-agent string, no city, no precise location |
| "Customer or guest" (yes / no) | share of registered customers | no user id, no name, no e-mail |

- **Less intrusive alternatives considered:**
  - Counting without any visitor hash gives no unique visitors and makes the numbers useless for decisions.
  - A third-party tool would send data to another company.
  - Cookies or device identifiers would need consent (art. 122 Codice Privacy).
  - The chosen design uses **nothing on the device**, and it uses the least data that still answers the questions.
- **Storage limitation:**
  - raw rows are deleted after **90 days**; only daily totals stay, and these hold no visitor hash;
  - the hash is blanked once the day is closed;
  - the daily salt is deleted after the day.

### 3. Balancing test: do the visitor's rights override the interest?
- **Nature of the data.** Pseudonymised technical data about the use of a shop website. No special categories
  (art. 9), and no data about children on purpose.
- **Reasonable expectations.** Visitors of an online shop reasonably expect that the shop counts visits and
  popular products. They are told in the privacy policy, at the first layer in the footer.
- **Possible impact.** Very low:
  - no profiling of individuals, no decisions about a person, no different prices;
  - no sharing with third parties, and no advertising networks;
  - the data stays on the controller's EU server.
- **Residual risk.** Within the same day, someone with database access could in theory recompute the hash from an
  IP key stored on an order. Mitigations:
  - the time is cut to the hour;
  - order and account pages are never counted;
  - the hash is blanked at the daily rollup;
  - database access is limited to the owner and the technical administrator.
- **Safeguards:**
  - a **right to object** (art. 21): a request to the privacy contact. Because the data is pseudonymised and short
    lived, the shop then stops counting requests from the visitor's account where it can identify them, and
    explains the limits;
  - the "Visitors" page is shown only to the owner;
  - staff visits are not counted;
  - bots are filtered.
- **Conclusion (draft).** The interest is legitimate, the processing is necessary and minimised, and the impact on
  visitors is low, with clear safeguards. Legitimate interest (art. 6(1)(f)) is an appropriate basis. **To be
  confirmed by the adviser.**

---

## B. Security access log (raw IP)

### 1. Purpose
Protect the shop and its customers: detect and block password guessing, account take-over, fraudulent checkouts and
abuse. This is the purpose recital 49 GDPR names: network and information security.

### 2. Necessity
- **Data:** time, IP address, page and method, response status, user id (if any), browser string (shortened),
  event type.
- **When it is written:** only for security-relevant events:
  - successful or failed login;
  - password reset request;
  - signup;
  - portal login;
  - checkout submission;
  - "forbidden" (403) and "too many requests" (429) answers.
- Ordinary page views are not logged.
- The IP is needed to recognise repeated attacks from the same source; a hash would not let the owner block it at
  the firewall.
- **Retention:** **14 days**, then deleted automatically.

### 3. Balancing
- **Expectation.** Users expect a shop to protect logins and payments.
- **Impact.** Low. Short retention, no other use, no sharing, owner-only and read-only access, no export.
- **Erase requests.** The user link is removed at once. The rows themselves expire within 14 days and are kept until
  then for the security purpose (art. 17(3), 21(1) "compelling legitimate grounds"). **To be confirmed by the
  adviser.**
- **Conclusion (draft).** Legitimate interest (art. 6(1)(f)) applies. **To be confirmed by the adviser.**

---

## Record of processing (art. 30), the entries to add

| Processing | Purpose | Basis | Data | Retention | Recipients |
|---|---|---|---|---|---|
| Visitor statistics (Level 1) | site and product statistics | legitimate interest (this LIA, A) | pseudonymised technical data (table A.2) | 90 days raw, then aggregate totals | none (own EU server) |
| Customer viewing history (Level 2) | "recently viewed" for the customer; personalised offers by the shop | consent (art. 6(1)(a)), withdrawable | customer account, products viewed, time | 12 months, or until withdrawal | none |
| Security access log | network and information security | legitimate interest (this LIA, B) | IP, time, page, status, user id, browser | 14 days | none (own EU server) |

## Sign-off
| Role | Name | Date | Notes |
|---|---|---|---|
| Owner (controller) | | | |
| Adviser | | | |
