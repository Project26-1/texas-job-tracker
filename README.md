# Texas & Remote Job Tracker (v7)

## What's Fixed in v7
- **City of Dallas Posted Date Fix:** Fixed the Playwright parser so it no longer captures the Workday label `"posted on"` and instead extracts the actual timeframe (e.g., `Posted Today`, `Posted Yesterday`, `Posted 27 Days Ago`).
- **300-Job Display Cap (`MAX_TOTAL_JOBS = 300`):** Displays up to 300 qualifying Texas/Remote jobs (sorted by NEW, highest AI score, and leadership level).
- **Missing-Site Summary Log:** Prints a single `[INFO] Employers with 0 qualifying Texas/Remote jobs this run:` line in GitHub Actions so you can immediately see which of the 14 sites need attention.
