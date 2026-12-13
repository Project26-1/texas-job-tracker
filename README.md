# Texas & Remote Job Tracker (v3)

## What's New in v3
- **Workday Session Warm-Up & Headers:** Uses `requests.Session()` with a warm-up GET to `/en-US/{site}` plus `Origin` and `Referer` headers so City of Dallas (`CODCareers`) accepts API requests cleanly.
- **Playwright Timeout Fix:** Switched Playwright page loads from `networkidle` (which frequently times out on Workday's background scripts) to `domcontentloaded`, and added posted-date extraction to the City of Dallas fallback.
- **Per-Company Diagnostic Logging:** Prints exact raw and final tracked counts for every employer in the GitHub Actions log so any site returning 0 jobs is immediately visible.

## How to Update Your GitHub Repo
1. Unzip `texas-job-tracker-v3.zip`.
2. In your GitHub repo, click **Add file -> Upload files**, drag `job_tracker.py` in to overwrite the old version, and click **Commit changes**.
3. Go to **Actions -> Daily Texas & Remote Job Tracker -> Run workflow**.
