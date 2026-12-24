# Login page at 768 px fails the mobile rules (found 2026-12-24, office PC)

`tests/e2e/test_mobile_layout.py::test_public_page_layout[chromium-/accounts/login/-768]` fails on HEAD 0f71511, independent of the orders card change:

- tap target 38x38 px: `button.pw-toggle` "Show password"
- tap target 132x36 px: `label.chk` "Remember Me"
- tap target 121x36 px: `a.auth-link` "Forgot password?"
- tap target 279x36 px: the "Are you a customer? Log in to ..." link
- font-size 15px < 16px: `input#id_login`

Likely from the login panel redesign (c9126e5). Suggested fix: min-height 44px on these controls and 16px inputs at 768 (the rule is 16px on phones and tablets too in this test). Needs the owner's OK before touching the login design.
