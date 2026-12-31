# Daily data and model update

Every morning (about 05:23 in Kigali) GitHub checks Umucyo's open data and updates Ihuza AI by
itself. No computer needs to be on. If Umucyo has released nothing new, nothing changes.

The open data can be some days behind the Umucyo website, so the newest tenders may be missing.
The app shows the date of its data and sends users to Umucyo for anything newer.

| Step | What happens | File |
|---|---|---|
| 1. Download | Full Umucyo history (refreshed about monthly) and Umucyo's newest monthly files | `src/ihuza/pipeline/fetch_umucyo.py` |
| 2. Clean | Keeps goods tenders, joins the two sources, never reads contact details | `src/ihuza/pipeline/clean_umucyo.py` |
| 3. Retrain and test | Trains a new model and tests it on recent awarded tenders it has not seen | `src/ihuza/pipeline/update_model.py` |
| 4. Publish | Puts the result in a GitHub release | `.github/workflows/update-data.yml` |
| 5. Use | The live app finds the release within about 6 hours and switches to it | `src/ihuza/updates.py` |

## When is the new model used?

It is compared with the model committed in `src/artifacts/` on the same tenders, all published
after both were trained. It is used only if, for full texts and for one-line requests:

- the real winner is in the top 5 at most 2 points less often, and
- its ranking (MRR) is not clearly lower (95% interval).

If it fails, the earlier model stays and only the tender list is refreshed. After passing, the
model is trained once more on every tender, so it also knows the newest ones. The score weights
and the 0.3 / 0.7 blend are not changed by the daily job.

The 2025 test result in the app and the reports belongs to the original model and does not change.

## If something goes wrong

Nothing is published if a download, a check or a test fails: the app keeps the version it has,
and GitHub emails the person who last edited the schedule. The committed files always work as
the last resort.

- **Run it now:** Actions > update-data > Run workflow.
- **See the result:** open the run; the summary lists tenders, open tenders and test results.
- **Go back to an earlier update:** download `manifest.json` from that release and upload it to
  the release `data-latest`, replacing the one there.
- **Turn updates off in an app:** set `IHUZA_UPDATES=0`.

GitHub pauses scheduled jobs in a public repository after 60 days without a commit. It sends an
email first; one click on the Actions page starts them again.

## Run it on a computer

```bash
pip install -e .
python -m ihuza.pipeline.fetch_umucyo
python -m ihuza.pipeline.update_model
```

Everything is written to `src/data/weekly/`, which Git ignores. Raw files can contain contact
details: never commit them.

Source: Rwanda Public Procurement Authority, Umucyo OCDS open data, CC BY-NC-SA 4.0.
