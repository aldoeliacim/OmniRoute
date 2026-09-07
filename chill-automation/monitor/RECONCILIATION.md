# Stale-history reconciliation and bounded backlog batches

These are explicit maintenance commands, not an automatic scanner/notifier policy.
The existing `scan` command still performs discovery and bounded probing. It now
also retains immutable native history-source evidence. It does **not** invoke
reconciliation. Notification delivery/acknowledgments are unchanged.

## Commands

```sh
# Existing DB required. Reads retained Arr import history, NOT media inventory.
# Additive schema migration + exact-path identity backfill only; no cursor rewind.
python3 chill_latino_gate.py backfill-history --state-dir STATE --max-pages 1000

# Existing DB required. At most 20 eligible missing Arr jobs are attempted.
# GET metadata + exact stat only; enqueue successors and record supersessions.
# No ffprobe, discovery, spool import, delivery or acknowledgments.
python3 chill_latino_gate.py reconcile --state-dir STATE --max-files 20 --max-pages 1000

# Existing DB required. At most 100 existing active jobs attempted, ONCE.
# NO history/Arr config reads, filesystem inventory, spool import or reconciliation.
# Probes may create normal local outbox findings; NOTHING is sent or acknowledged.
python3 chill_latino_gate.py backlog --state-dir STATE --max-files 100
```

All three commands use the existing nonblocking exclusive `scan.lock` and
SQLite synchronous=FULL. They refuse a missing database rather than initialize
an apparently empty backlog. `--max-files` must be positive and defaults to 400;
it bounds **attempts**, not successful assessments. Backlog errors return 1 and
remain pending; failed jobs rotate behind never-attempted work. There is no
loop-until-empty command, timer increase, retry storm, or automatic catch-up.

Backfill's separate budget is `--max-pages` (100 records/page/app), not max-files.
It reads each app's entire retained import history, regardless of discovery
cursor. A malformed/truncated/changing-total/non-descending window or exhausted
budget commits no source rows for that app. Duplicate history IDs, within or
across pages, also abort the complete window before attachment. Successful other apps can commit;
the overall command remains nonzero if any app failed. The reported matched count
counts source records, not unique jobs or newly inserted rows; reruns are idempotent.

Reconcile first checks the current native entity/file, before either history walk.
A missing/invalid entity or file stays UNRESOLVED without spending history GETs;
this negative gate never authorizes success. Viable candidates still require both
fresh history walks and the second current native lookup plus all final local
checks. This does not cure missing metadata/files or reduce viable rows' history
cost. A history-rejected row may now spend up to two extra native GETs first.

Reconcile's max-pages budget applies separately to one complete app-wide history
walk and one filtered entity-history walk **per selected job**. The fresh complete
walk must have exactly the stored set of sources at the literal original path;
otherwise the job stays unresolved and requires explicit backfill/review. This
prevents a filtered old-entity lookup from hiding another owner added since backfill.
The per-job GET cap is `2 * max_pages + 4`; jobs failing early use fewer requests.
Use small explicit max-files/max-pages values, not the large defaults, for canaries.
Each HTTP request has the existing 45-second timeout; max-files is not a wall-time
bound. Reconciliation attempts rotate using their own audit timestamps, without
altering the original job's attempt/error evidence. Exit 1 means one or more
selected jobs were unresolved; exit 0 is **not** proof the complete backlog is
empty, audio is healthy, or every old path has been resolved.

## Exact conservative semantics

Eligible jobs have Arr origin, `identity='missing'`, and pending assessment state.
Other ENOENT classes (e.g. a formerly existing fingerprint later vanishes), manual
jobs, and checked rows are outside this narrow resolver; they are not retired.

1. The original exact path must still produce FileNotFoundError from `os.stat`.
   Permission errors, an existing old file, directory or other error do not qualify.
2. Every retained local source snapshot must have a positive integer native history
   ID, timezone-aware history date, import event, the **literal identical** imported
   path, and valid native episode+series or movie IDs. Missing/invalid evidence is
   kept but cannot authorize retirement. No name, extension, apostrophe, title,
   season/episode regex, TMDB search, or fuzzy matching is used.
3. All matching snapshots must identify the same episode+series or movie. A path
   linked to multiple episodes, including a legitimate multi-episode file, is
   deliberately unresolved (no fan-out policy). Distinct history IDs for the same
   native entity are allowed, but every source must still match live retained
   history by ID and all projected fields. Removed, changed or duplicate-ID
   sources remain unresolved. The complete fresh app-wide exact-path set must
   also equal the stored source set, including other native owners, before the
   filtered per-entity retained-ID recheck. Missing new local evidence is not
   interpreted as proof of unambiguous ownership.
4. Fetch the exact native episode/movie resource, its current file ID, then that
   exact episodefile/moviefile resource. Validate entity, file and parent IDs and
   hasFile; also cross-check Radarr's embedded movieFile when present. The exact
   current absolute path must differ from the original and stat as a regular file.
   Imported and current file IDs may differ: the same native episode/movie can
   have a replacement. This is supersession, **not a content-equivalence claim**.
5. Fetch the current entity/file identity twice and require equality. Fingerprint
   the current file before and again inside a SQLite BEGIN IMMEDIATE transaction;
   recheck the original path is absent and original job/source snapshots AND durable
   job generation are unchanged. An intervening identity/origin A→B→A is a change,
   even when all original job fields have returned to their earlier values.
6. In that ONE transaction, enqueue/upsert the successor and append the explicit
   SUPERSEDED relation plus success attempt. If any insert/check fails, neither
   successor insertion/update nor supersession survives. A separate UNRESOLVED
   attempt is recorded; original jobs and every outbox body/ID/delivered bit remain
   untouched. If logging itself fails, the operation fails visibly.

An already queued/checked successor with the same fingerprint stays unchanged;
reconciliation does not force a duplicate probe or alter its notification history.
A new/changed successor remains ordinary pending assessment work. Normal probing
retains its existing before/after fingerprint protection.

## Additive schema and audit

The original schema has ONLY jobs(path,origin,identity,checked,attempted), meta and
outbox. `identity` is a filesystem metadata fingerprint or the literal `missing`,
**not** an Arr ID. No existing job has a history-record identifier to query directly.

Opening Store adds four tables, one lookup index and two job-write triggers in
one explicit BEGIN IMMEDIATE/COMMIT transaction. Existing jobs get generation 0
in a separate table; the original jobs schema/rows, meta and outbox are unchanged.
Schema creation, generation seeding and trigger installation roll back together,
including a failure at COMMIT. Reopening is idempotent. No legacy JSON/spool or
cursor is rewritten. Supported inputs are the actual deployed three-table baseline
and this final schema, NOT intermediate development-draft supersession tables.
A draft lacking source_generation is rejected before commit, not silently bound
to generation 0: an old draft cannot prove whether its paths already cycled.

- `job_generations(path,generation)` is a durable per-literal-path integer counter.
  Baseline/existing jobs and new paths start at 0. An actual identity OR origin
  change advances it once, atomically with the jobs update. The two SQLite triggers
  cover normal discovery/Store.queue, reconciliation's inline successor upsert,
  and probing's identity/checked update. Attempt-only, checked-only, and same-value
  writes do not advance it. Counters survive job deletion; reinsertion advances
  rather than reusing the previous value. There is no supported counter pruning.
  The integer check rejects overflow rather than recycling a generation.

- `history_sources(app,path,record)` retains immutable projected source JSON with
  history ID/date/event, native episode/series/movie IDs and imported path/file ID.
  Exact duplicate snapshots are deduplicated; conflicting source snapshots coexist.
- `supersessions(path,source_identity,app,source_count,source_generation,state,successor_path,
  successor_identity,source_job,evidence,created)` is the immutable audit relation.
  `source_job` records the complete original job snapshot; `evidence` includes
  source records, current native IDs/path and the API base/version (never the key).
  The primary key includes source_generation, so later generations may append
  distinct decisions using the same source set without overwriting earlier audit.
- `reconciliation_attempts(id,path,created,outcome,detail)` records success or
  unresolved attempts independently, including failures before any media check.

A supersession suppresses an old job ONLY for its exact path/identity/origin,
job generation AND unchanged count of immutable source snapshots. Source count
tracks history additions; generation tracks observed job identity/origin changes.
Neither substitutes for the other. Reconciliation and scan/backlog share one
`ACTIVE_JOB` SQL predicate. Reconciliation captures the row and generation in one
SELECT and rechecks both under BEGIN IMMEDIATE before writing any successor/audit.

A returning old file rediscovered with a real fingerprint is active again. If it
then vanishes and is rediscovered as `missing`, its generation advances again;
the original retirement cannot reappear, whether the returning file was probed or
never probed. A later successful explicit reconciliation appends a fresh immutable
audit for the new generation. Unresolved new generations remain pending for both
reconcile and backlog. Original audit JSON and all old outbox evidence remain.

Unchanged queue operations retain the inherited first-origin rule: if the identity
is unchanged, a different discovery origin alone is NOT a job update. This avoids
history/manual inventory churn and keeps unchanged checked successors unchanged.
If an origin is actually updated (including with an identity change), the trigger
advances generation. Attempt/checked bookkeeping and duplicate backfills never
reset the counter. Do not edit/delete evidence or counters to force a green result.
The scanner never updates a job's path in place; renames are new literal-path jobs.

### Read-only operational counts

Use SQLite `mode=ro` plus `PRAGMA query_only=ON` for inspection. Raw unchecked job
counts deliberately include superseded historical rows, because their evidence is
retained. Effective pending work uses the same predicate as the scanner:

```sql
SELECT count(*) AS effective_pending
FROM jobs j
WHERE (j.checked IS NULL OR j.checked != j.identity)
  AND NOT EXISTS (
    SELECT 1 FROM supersessions s
    WHERE s.path=j.path AND s.source_identity=j.identity AND s.app=j.origin
      AND s.source_generation=(SELECT generation FROM job_generations WHERE path=j.path)
      AND s.source_count=(SELECT count(*) FROM history_sources h
                          WHERE h.app=j.origin AND h.path=j.path)
  );
SELECT state,count(*) FROM supersessions GROUP BY state;
SELECT outcome,count(*) FROM reconciliation_attempts GROUP BY outcome;
SELECT delivered,count(*) FROM outbox GROUP BY delivered;
PRAGMA integrity_check;
```

Supersession count is historical relations, not necessarily currently active
retirements. ERROR outbox entries remain pending/delivered exactly as before;
`peek` deliberately continues to expose them. Enabling a notifier would still send
pending old ERRORs. Do not use mass ack/clear/filtering as reconciliation.

## Parent deployment and backup procedure — NOT executed by this work

1. Parent reviews the monitor-only patch against `chill/repair-integrations-20260905`
   and runs `bash tests/run.sh` in scratch with the target Nix Python. The runner
   includes the formerly standalone B4 ABA regression in tests/test_lifecycle.py.
   Adopt only the combined patch paths (scanner, three new test files, runner and
   this document); no notifier/health/Nix changes are needed by this payload.
   Scratch verification is NOT adoption approval. Parent must verify the final
   source/schema, packaged scanner hash and activation scope before any timer run.
2. Keep notifier paused. In the parent's maintenance window quiesce scanner writers
   and wait for current runs to finish. Avoid Arr imports/history pruning during
   backfill AND every reconciliation batch, because Arr has no cross-request
   snapshot API. Do not treat merely paused scanner writers as paused Arr writers.
3. With all local state writers quiescent, make a permissions-preserving copy of
   the **entire** `/var/lib/chill-latino-gate` into a unique root-private backup
   directory. Include DB, any journal/WAL sidecars, legacy state.json and spool.txt.
   Validate the backup's SQLite integrity and record hashes of DB/spool/JSON plus
   source version. Do not back up a live DB with a bare file copy; use SQLite's
   online backup API if quiescence cannot be obtained.
4. Install the reviewed scanner using the existing Nix packaging mechanism. It
   still has only its existing latino_classification.py sibling dependency.
   Preserve StateDirectory permissions, UMask and scan.lock behavior.
5. Run `backfill-history` explicitly (it performs the additive migration, **without**
   importing the spool). Review matched source IDs/ambiguities and compare original
   jobs/cursors/outbox against the backup, byte/value for byte/value. Verify every
   baseline job has generation 0 and every new audit includes source_generation.
   Do not rewind discovery cursors or invoke
   scan just to recover identities. A retained-history record that has been pruned
   cannot be guessed; that job remains unresolved.
6. Initially run `reconcile --max-files 1`, read its exact audit relation and current
   successor row, and compare original job/outbox evidence against backup. If that
   contract holds, approve small bounded batches deliberately. No production batch
   has been executed by this task.
7. Separately approve `backlog --max-files N` batches for probe catch-up. Review each
   exit code, attempt/error summary, effective pending count and new outbox findings.
   Do not loop until green: permanent unresolved jobs remain errors indefinitely.
   Neither reconciliation nor backlog changes the discovery cursors. Periodic
   normal discovery remains necessary for later new imports/manual files.
8. Notification policy is a separate approval; keep the sender paused throughout
   adoption/catch-up review. Never acknowledge old messages just to pass a test.

Rollback: retain the new DB/audit backup. The old code tolerates additive tables
but ignores supersessions and will retry old ERROR paths; that is visible rather
than data loss. Keep the generation tables/triggers and new audits intact: baseline
job writes still fire the triggers, retaining generation continuity on re-adoption.
Do not run unbound intermediate-draft resolver code against the final DB. Restore a pre-change DB snapshot only if no post-backup findings or
acknowledgments would be lost, or after an explicit evidence-preserving recovery
plan. Never blindly restore an old DB over newer outbox evidence.

## Known limits

The Arr GETs, filesystem and SQLite cannot share an atomic transaction. Repeated
GET/stat checks narrow races but cannot freeze an external rename/replacement
immediately after the final check; successor probes are separately revalidated.
Fingerprints are metadata, not content hashes or acoustic/dialect verification.
Offset pagination still has the equal-total delete+insert race when the observed
window happens to contain no repeated IDs; changing cardinality and duplicate IDs
are detected. Keep Arr metadata stable for every backfill/reconciliation batch.
A new import after the complete live-history read, or a native reassignment after
the final entity GET, remains an external race. Repeated GETs are not a snapshot.
Active supersessions are historical decisions, not continuously refreshed Arr
assertions; discovery/backfill must store new evidence to reactivate them. Source
count is valid only while history_sources remains append-only. Direct SQL edits
or deletion/replacement at equal count are outside this contract. The generation
counter records OBSERVED database identity/origin transitions, not an omniscient
filesystem epoch: a return/disappearance between all observations is not detected.
All old/manual writers must be quiesced for adoption; no process should remove or
disable the generation triggers. In-place SQL path renames or generation edits
are unsupported. The triggers cover ordinary jobs writes even from baseline code.

Source history IDs are scoped to the configured Arr instance. Do not carry this
DB into a reset/replaced Arr database and assume ID continuity. Reuse/restore of
Arr databases requires separately reviewed provenance. There is no automated
pruning, credential export, filename repair, library scan or API mutation here.
