# Only the password goes in the dialog

Owner, 2026-12-30: on New / Edit / Duplicate of a big form, only the password step opens in the dialog. The form itself stays a full page, in the look of its view page. Never move a whole edit form into a dialog to avoid the password page.

How: `password_first(resume=...)` + `templates/portal/partials/_gate_link.html` (first used on the offers). Small forms that already live in a dialog stay there.
