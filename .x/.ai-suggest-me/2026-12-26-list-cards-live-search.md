# Cards that do not follow the live search

**What.** On Stock, Purchases, Damaged stock, Adjustments and Purchase returns the live search swaps only
`#p-list`; the filter cards keep the counts of the last full page load until Enter or a card tap. Users,
Products, Customers and Returns refresh their cards out of band (`hx-select-oob="#<stats-id>,#<count-id>"`).

**Why.** Same pattern, same behaviour: a card's number should always say what a tap on it would list.

**Effort.** Small: give each `nav.s-stats` and count pill an id and add them to the search input's
`hx-select-oob` (5 templates), plus one assertion per page test.

Also: `static/portal/portal.css` still holds the old categories list rules (`.p-term*`, `.p-termtabs`,
`.p-termhint`, around lines 233-244 and 1748-1777) that no template uses since 2026-12-26; safe to delete.
