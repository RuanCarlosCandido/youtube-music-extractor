# Genre classification: offline, incremental, versioned

## Design

Genre inference is **NOT** part of the backup's AI execution. The project
never calls an LLM or a music metadata API. Regular \`make run\` extracts,
deduplicates, applies previously saved maps, and publishes the result.
Unknown artists are left as \`genres: []\` / \`genre_status: unknown\`
and **never block backups**.

The maps are committed, reviewed, and versioned:

- \`metadata/genre_taxonomy.json\`: fixed broad, allowed genre list.
- \`metadata/artist_genres.json\`: artist defaults by **normalized artist name**.
- \`metadata/track_genres.json\`: optional exceptions by
  **normalized artist::normalized song title**.

No inference is made from playlist names. All playlist membership is still
present inside the consolidated entry's \`sources\`. Artist names are normalized
with case-folding, accent stripping, punctuation removal, \`&\` → \`and\` and
whitespace normalization; the rules match the consolidated catalogue.

Example *artist* mapping (the repository starts with empty maps):

\`\`\`json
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
\`\`\`

Example *track* override, for an actual exception:

\`\`\`json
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
\`\`\`

Classification precedence: exact track override > artist default > unknown.
\`source: ai\` may only have \`status: inferred\`. A second AI review can set
\`reviewed_by: second_ai\` after a genuine review, but **must leave status as
inferred**. Only explicit human-approved entries may set
\`source: manual\`, \`status: confirmed\`. No generated job may silently replace
an existing artist/track mapping, particularly a manually confirmed entry.

Missing album/artist/title, colliding artist identities, featured artists,
cross-genre tracks and uncertain classifications require special care.
Do **not** invent confidence percentages or claim all songs are definitively
classified. Broad labels are meant for filtering, not rigorous musicology.
If unsure, leave artist absent from the maps: \`unknown\` is honest.

## Initial setup: classify once with Codex

\`\`\`bash
git pull --ff-only
make test
make consolidate       # rebuild local consolidated snapshot with current mappings
make genres-pending    # writes offline pending artist queue
\`\`\`

The queue is generated at:
\`~/backups/youtube-music-extractor/genre-reports/pending-<snapshot>.json\`

It contains artist keys, display names, examples of songs, count of associated
songs, allowed genres, classification coverage and source snapshot timestamp.
All artists are included by default; for a manageable batch run:

\`\`\`bash
.venv/bin/python genres.py pending --limit 100
\`\`\`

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

Inspect the diff. Commit accepted maps yourself. \`make genres-validate\`
rejects invalid taxonomy values, malformed keys, and AI entries falsely
marked confirmed.

### Independent second-AI review

Once an AI has proposed mappings, run:

\`\`\`bash
make genres-review
\`\`\`

The review queue is written to:
\`~/backups/youtube-music-extractor/genre-reports/review-<snapshot>.json\`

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

\`\`\`bash
make run            # unchanged: YouTube + Deezer + consolidation + publishing
make genres-pending # inspect only newly encountered artists
\`\`\`

If you classify additional artists, do **not** rerun external extractors just
to apply the map:

\`\`\`bash
make genres-validate
make test
make consolidate
make consolidate-publish
\`\`\`

The new consolidated snapshot retains source provenance and records SHA-256
hashes of the three genre mapping files. Each row exports:

- \`genres\`: list in JSON; pipe-separated list in CSV (e.g. \`Rock|Metal\`).
- \`genre_status\`: \`inferred\`, \`confirmed\`, or \`unknown\`.
- \`genre_source\`: \`ai\`, \`manual\`, or null.
- \`genre_level\`: \`artist\`, \`track\`, or null.
- \`genre_reviewed_by\`: \`second_ai\`, \`manual\`, or null.

\`manifest.json\` records total, inferred, confirmed and unknown coverage.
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
