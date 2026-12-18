# Homepage Provider Count Update

- Changed only the homepage facts-strip statistic from open scholarships to education funding providers.
- The displayed count is calculated using `len(_provider_rows())`, the same provider-row source used by the provider directory.
- Scholarship listings, scholarship count logic, scholarship page, navigation, footer, authentication, dashboards, and other homepage sections were not changed.
- Expected provider total in the supplied project dataset: 274.
