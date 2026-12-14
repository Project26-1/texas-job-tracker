# Texas & Remote Job Tracker (v5 — Password-Protected)

## What's New in v5
- **AES-256-GCM Encryption:** All job data is encrypted with PBKDF2-HMAC-SHA256 (250,000 iterations) + AES-256-GCM using your `DASHBOARD_PASSWORD` GitHub Secret. No plaintext job titles, links, `.csv`, or `.xlsx` files are stored in the repository.
- **Password Lock Screen:** Opening `index.html` displays a password prompt. Job postings are decrypted in the browser via the Web Crypto API only after the correct password is entered.
- **On-Demand Excel Export After Unlocking:** Clicking **Export to Excel (.xlsx)** builds the formatted spreadsheet with clickable job links directly inside the browser from the decrypted data.
- **Hashed State File:** `seen_jobs.json` stores only SHA-256 hashes so job titles are never exposed in the public repo.

## How to Upgrade Your Repo to v5
1. Go to **Settings -> Secrets and variables -> Actions -> New repository secret**, create **`DASHBOARD_PASSWORD`**, and set a strong password to share with your intended recipients.
2. Unzip `texas-job-tracker-v5.zip` and upload `job_tracker.py` and `requirements.txt` via **Add file -> Upload files** (overwriting the old files).
3. Update `.github/workflows/track.jobs.yml` (or `track_jobs.yml`) in GitHub with the new workflow file so `DASHBOARD_PASSWORD` is passed in and old plaintext `.csv`/`.xlsx`/`jobs_data.json` files are removed.
4. Go to **Actions -> Daily Texas & Remote Job Tracker -> Run workflow**.
