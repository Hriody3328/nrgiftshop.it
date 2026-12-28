# Excel exports: one at a time
From the plan-029 security audit (2026-12-28). PDFs are limited to one render at a time (`apps/portal/reports/http.py`), Excel exports are not. Several parallel 10 000-row exports by a logged-in user could keep the web workers busy. Idea: count first, then reuse the PDF lock for Excel. Not urgent.
