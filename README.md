# Texas & Remote Job Tracker (v4)

## What's New in v4
- **Universal 429 Rate-Limit Protection (All Sites):** Added `request_with_retry()` with automatic `Retry-After` handling, exponential backoff on HTTP 429/502/503/504, and polite pacing between paginated requests across Workday (Arch, The Hartford, Cigna, Sun Life, City of Dallas), Oracle HCM (Chubb, Chase), iCIMS (Crum & Forster, Berkley), MetLife, MassMutual, and State Farm.
- **60-Day Posting Date Filter:** Added `is_within_max_age()` (`MAX_POSTING_AGE_DAYS = 60`) to exclude postings older than 60 days whenever a posting date is known (supports ISO dates, `MM/DD/YYYY`, month names, and Workday relative labels like `Posted 14 Days Ago`), while keeping postings with unlisted dates.

## How to Update Your GitHub Repo
1. Unzip `texas-job-tracker-v4.zip`.
2. In your GitHub repo, click **Add file -> Upload files**, drag `job_tracker.py` in to overwrite the old version, and click **Commit changes**.
3. Go to **Actions -> Daily Texas & Remote Job Tracker -> Run workflow**.
