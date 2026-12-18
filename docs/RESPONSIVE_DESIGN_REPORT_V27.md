# Design, phones and accessibility: test report v27 (18 December 2026)

Tested with Chromium in phone, tablet and desktop mode. **Not tested on real phones or in Safari.**

| What | Result |
|---|---|
| 59 pages (19 public, 11 student, 29 staff) at 320, 390, 768, 1024 and 1440 pixels: 295 page views | No sideways scrolling, no script errors |
| The same pages at 390 and 1440 pixels with axe-core (WCAG 2.1 A and AA rules, and good practice) | No violations in the final run |
| In the browser: upload a wrong and a right letter, compare, issue, then open the student's pages | Completed |

Automated checks find only part of all accessibility problems. Try the main pages with a keyboard and a screen reader too.

## Found and corrected

| Found | Correction |
|---|---|
| Wide staff tables could not be scrolled with the keyboard | They can be reached with Tab and moved with the arrow keys |
| 20 tables had a column without a name for screen readers | Named |
| Headings skipped levels on 9 pages | Corrected; the look is the same |
| Two texts had too little contrast (code, capacity warning) | Darker |
| The dashboard said "Offer Received" and "Letter Received" for the same thing | One wording |

Colours, logo and layout are unchanged. No new framework was added.
