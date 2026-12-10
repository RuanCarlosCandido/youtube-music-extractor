# Genre classification: offline, incremental, versioned

## Design

Genre inference is **NOT** part of the backup's AI execution. The project
never calls an LLM or a music metadata API. Regular `make run` extracts,
deduplicates, applies previously saved maps, and publishes the result.
Unknown artists are left as `genres: []` / `genre_status: unknown`
and **never block backups**.

The maps are committed, reviewed, and versioned:

- `metadata/genre_taxonomy.json`: fixed broad, allowed genre list.
- `metadata/artist_genres.json`: artist defaults by **normalized artist name**.
- `metadata/track_genres.json`: optional exceptions by
  **normalized artist::normalized song title**.

No inference is made from playlist names. All playlist membership is still
present inside the consolidated entry's `sources`. Artist names are normalized
with case-folding, accent stripping, punctuation removal, `&` → `and` and
whitespace normalization; the rules match the consolidated catalogue.

Example *artist* mapping (the repository starts with empty maps):

```json
{
  "schema_version": 1,
  "artists": {
    "king diamond": {
      "genres": ["Metal"],
      "source": "ai",
      "status": "inferred",
      "reviewed_by": null
    }
  }
}
```

Example *track* override, for an actual exception:

```json
{
  "schema_version": 1,
  "tracks": {
    "example artist::example song": {
      "genres": ["Rock"],
      "source": "manual",
      "status": "confirmed",
      "reviewed_by": "manual"
    }
  }
}
```

Classification precedence: exact track override > artist default > unknown.
`source: ai` may only have `status: inferred`. A second AI review can set
`reviewed_by: second_ai` after a genuine review, but **must leave status as
inferred**. Only explicit human-approved entries may set
`source: manual`, `status: confirmed`. No generated job may silently replace
an existing artist/track mapping, particularly a manually confirmed entry.

Missing album/artist/title, colliding artist identities, featured artists,
cross-genre tracks and uncertain classifications require special care.
Do **not** invent confidence percentages or claim all songs are definitively
classified. Broad labels are meant for filtering, not rigorous musicology.
If unsure, leave artist absent from the maps: `unknown` is honest.

## Initial setup: classify once with Codex

```bash
git pull --ff-only
make test
make consolidate       # rebuild local consolidated snapshot with current mappings
make genres-pending    # writes offline pending artist queue
```

The queue is generated at:
`~/backups/youtube-music-extractor/genre-reports/pending-<snapshot>.json`

It contains artist keys, display names, examples of songs, count of associated
songs, allowed genres, classification coverage and source snapshot timestamp.
All artists are included by default; for a manageable batch run:

```bash
.venv/bin/python genres.py pending --limit 100
```

In Codex from this repository, use this **suggested request**:

> Read docs/GENRES.md and the newest pending-*.json under
> ~/backups/youtube-music-extractor/genre-reports/. Classify the pending
> artists only, using broad genres **strictly** from
> metadata/genre_taxonomy.json. Update only metadata/artist_genres.json
> (and metadata/track_genres.json only for well-supported, necessary
> recording-level exceptions). Set source="ai", status="inferred",
> reviewed_by=null. Preserve existing entries without overwriting them,
> especially confirmed/manual values. Prefer leaving uncertain artists
> unclassified rather than fabricating certainty. Process in manageable
> batches; check valid JSON and run make genres-validate and make test.
> Show the count of new entries, artists still unknown, and git diff.
> Do not call paid external music APIs, publish snapshots or push to GitHub.

Inspect the diff. Commit accepted maps yourself. `make genres-validate`
rejects invalid taxonomy values, malformed keys, and AI entries falsely
marked confirmed.

### Independent second-AI review

Once an AI has proposed mappings, run:

```bash
make genres-review
```

The review queue is written to:
`~/backups/youtube-music-extractor/genre-reports/review-<snapshot>.json`

Give that queue **and both mapping JSON files** to a *different* AI. Suggested
request:

> Independently audit all inferred entries not yet reviewed, comparing the
> artist or track's genre with the examples and your own music knowledge.
> Identify likely errors, ambiguous names, artist/track collisions, and
> genres outside the intended broad taxonomy. Keep changes minimal.
> On genuinely checked, acceptable AI entries set reviewed_by="second_ai"
> but leave source="ai", status="inferred". Correct errors you can
> substantiate; leave uncertain cases for manual review instead of guessing.
> Never overwrite source="manual", status="confirmed". Run
> make genres-validate and make test; show diff and questionable cases.
> Do not publish or push.

**A second AI review is not independent ground truth**: models can share
blind spots. This is an audit trail, not a precision guarantee. An AI is
not permitted to mark entries as human-confirmed.

## New music and regular backup

```bash
make run            # unchanged: YouTube + Deezer + consolidation + publishing
make genres-pending # inspect only newly encountered artists
```

If you classify additional artists, do **not** rerun external extractors just
to apply the map:

```bash
make genres-validate
make test
make consolidate
make consolidate-publish
```

The new consolidated snapshot retains source provenance and records SHA-256
hashes of the three genre mapping files. Each row exports:

- `genres`: list in JSON; pipe-separated list in CSV (e.g. `Rock|Metal`).
- `genre_status`: `inferred`, `confirmed`, or `unknown`.
- `genre_source`: `ai`, `manual`, or null.
- `genre_level`: `artist`, `track`, or null.
- `genre_reviewed_by`: `second_ai`, `manual`, or null.

`manifest.json` records total, inferred, confirmed and unknown coverage.
Unmapped entries remain in the consolidated output. Source snapshots do not
change. Never edit an immutable published snapshot in place: create a new
consolidation after editing the maps.

## Caveats

An artist-level genre may not describe each recording. The exception map can
correct individual songs, but no automatic process identifies every exception.
The same normalized artist/title can refer to multiple distinct recordings.
For difficult cases, prefer not to assert a song-level override without clear
evidence. An inferred genre is a convenient search label, not a guarantee
of musical identity. Classification completeness and accuracy are different
metrics.


## Repeatable AI classification and independent audit (field-tested runbook)

This is the reproducible procedure used for the first real classification on
**2026-12-10**, not a background task, automated LLM API, or mandatory part
of `make run`. The Codex CLI ran locally using interactive instructions,
and a **separate fresh Codex session** reviewed the results. Prefer a different
model for the audit when available.

### Baseline and observed results (2026-12-10)

| Stage | Observed output |
| --- | --- |
| Sources | 17 YouTube + 15 Deezer curated playlists |
| Unified catalogue | 2,895 unique entries; 1,032 duplicated occurrences collapsed; 25 unmatchable/incomplete occurrences retained |
| Initial pending queue | 1,251 artist keys |
| First Codex pass | 1,054 artist entries inferred; 197 left unknown (five batches) |
| Song coverage | 2,624/2,895 (90.6%) inferred; 271 unknown |
| Independent audit | 1,054 entries examined in 11 batches: 977 accepted unchanged, 11 corrected, 66 doubtful |
| Persisted audit status | 988 entries marked `reviewed_by: second_ai`; 66 remain unmarked, with provisional genres |
| Automated validation | 49 unit tests passed, `make genres-validate` and `git diff --check` passed |
| Published enriched snapshot | `20261210T210403287685Z` |

The review log is versioned as
[`docs/genre-second-review-20261210.csv`](genre-second-review-20261210.csv).
These are **coverage and audit outcomes**, not independently measured
classification accuracy. All 2,624 mapped songs remain `inferred`.

### Initial classification or later incremental updates

Run from the project root:

```bash
git pull --ff-only
make genres-validate
make test
make genres-pending
codex
```

The pending queue's exact path is printed by `make genres-pending`, under
`~/backups/youtube-music-extractor/genre-reports/`.
For a large queue, break the work into numbered batches and count the
outcomes; do not allow silent skipping. In Codex, use:

> Read docs/GENRES.md and the most recent pending-*.json report. Review
> artist names and the song/album examples in manageable, accounted batches.
> Assign only broad genres from metadata/genre_taxonomy.json. Modify
> metadata/artist_genres.json for genuinely identified artists; use
> metadata/track_genres.json only for warranted song-specific exceptions.
> New AI decisions MUST use source="ai", status="inferred",
> reviewed_by=null. Do not override existing classifications, particularly
> human confirmed values; avoid guessing on ambiguous names or third-party
> uploader channels. If a candidate cannot be identified, leave it unknown.
> Run make genres-validate, make test and git diff --check. Report batch
> totals, classifications created, undecided cases, and actual files changed.
> Do not extract, publish, commit or push.

### Second-AI audit (fresh context)

```bash
make genres-review
codex
```

Choose a fresh session and, if available, a model different from the
initial classifier. This process is **not** simply a bulk status update.
Give Codex this instruction:

> Read docs/GENRES.md, metadata/artist_genres.json,
> metadata/genre_taxonomy.json, metadata/track_genres.json, the most
> recent review-*.json file and the corresponding consolidated catalogue
> when extra song/album evidence is needed. Independently assess each
> queued genre assignment in explicitly counted batches. Identify
> likely mismatches, homonyms, channel attribution issues and taxonomy
> boundary cases. Record outcomes (unchanged, corrected, doubtful) and
> rationale in a durable CSV review log. Correct only justified errors;
> mark reviewed_by="second_ai" **only** for individually checked,
> acceptable entries. Leave doubtful cases unmarked and explain why.
> Keep source="ai" and status="inferred" for every AI-created/AI-reviewed
> entry. Do not overwrite manual confirmed entries. Run
> make genres-validate, make test and git diff --check, and report the
> counts. Do not run backups, publish, commit or push.

Then inspect the changes and remaining queue:

```bash
make genres-validate
make test
git diff --check
git status --short
make genres-review
```

The first real audit deliberately left 66 doubtful artist mappings
without `reviewed_by`. The current queue therefore includes them again,
even though they were examined; it cannot represent "reviewed but
inconclusive" separately. Do not blindly mark the queue empty.

### Accept, persist and distribute the updated catalogue

After human inspection of the AI changes and audit log, commit only intended
source metadata and evidence:

```bash
git add metadata/artist_genres.json metadata/track_genres.json
# Optionally add an actual new review CSV in docs/, if produced and vetted
git diff --cached --check
git commit -m "data: update audited music genre mappings"
git push origin main
make consolidate
```

Inspect the newest local consolidated snapshot's `manifest.json` and
`genre_coverage` (the `make consolidate` output prints its path), then
publish **only the new consolidated snapshot**:

```bash
make consolidate-publish
```

Do not run `make run` solely to apply changed labels: it unnecessarily
re-queries YouTube and Deezer. Normal subsequent backups automatically
reuse the saved maps. If Google Drive OAuth fails, check
`rclone lsd gdrive:`; reconnect with `rclone config reconnect gdrive:`
and choose **No** for Shared Drive for the configured personal-drive
remote. For a drive-only consolidated retry, load `.env` and use
`publish_backups.py --provider consolidated --drive-only` rather than
`make retry-drive` (which targets YouTube by default).

### Known limitations identified in the first review

- `artist_genres.json` keys depend on normalized display names, not
  durable canonical artist IDs. Aliases such as `alice in chains` and
  `aliceinchains` can split one artist; misleading upload/channel labels
  can create false identities. Validate the metadata source before
  resolving such cases.
- A default artist-level genre can misdescribe a particular song; track
  overrides exist but are not automatic.
- A 25-label taxonomy has unavoidable boundary cases (e.g. ragtime /
  Scott Joplin). Avoid silently forcing an arbitrary label.
- `inferred` plus `reviewed_by: null` conflates not-yet-reviewed with
  evaluated-but-doubtful. A future schema revision could add a distinct
  `needs_attention` review state without rewriting historical snapshots.
- Coverage counts mapped tracks, **not genre accuracy** or exhaustive
  consideration by a downstream language model. For comprehensive
  metal-only analysis, first filter `songs.csv` deterministically by the
  `genres` column and report remaining `unknown` entries.

