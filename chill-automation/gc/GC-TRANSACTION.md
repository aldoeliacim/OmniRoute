# GC transaction: APPLY BLOCKED IN CODE — reclamation not implemented

## Implemented status

The collector is now a **read-only planner**. `--apply` and
`Collector.run(apply=True)` return exit 2 with `status=apply-blocked` before
mount/media inspection, credential loading (CLI), API access, or state access.
The old `deleteFiles=true` call, HTTP mutation method, reclamation loop, and
append-only pseudo-journal were removed, not hidden behind a deploy flag.

Planning retains the existing conservative public/complete/stopped/retention,
current-arr-file, byte-equality, whole-tree, and mount checks. Its result is now
`dry-run-candidate` with `apply_supported=false`: a point-in-time observation,
not transaction authorization. Planning creates neither a state directory nor a
lock/manifest; evidence errors go to stderr without exception detail/secrets.
The CLI `--state-dir` and constructor manifest/timing arguments remain accepted
for compatibility, but legacy state is never read, appended, replayed or cleaned.
Read-only does not mean cheap: assessment can hash entire candidates.

**This is safety containment, not a completed safe destructive transaction.**
No preservation/quarantine transaction or resumable destructive journal is
implemented. No live reclamation, ZFS space delta, decodeability, or language
acceptance is claimed. Keep the deployment without `--apply` as well. Old
journals/quarantines require explicit operator recovery; this version leaves
them alone, including corrupt/partial/symlinked state.

## What the new scratch evidence establishes

The scratch-only diagnostic `test_isolation_boundaries.py` (retained under
`/tmp/chill-gc-final`, not installed or included in the unprivileged Nix test
gate) exercises real Linux files and a subprocess that
drops to UID/GID 65534. The actor opens before the parent's mutation and executes
after a deterministic pipe barrier. Each child has a five-second deadline and
is reaped. Inherited fixture directory FDs avoid granting traversal through the
private scratch ancestor. Tests run under an owned `TMPDIR`, never media roots.

Observed on huitecoya's **rpool ZFS**, under `/tmp/chill-gc-final`:

- Renaming into a root0700 outer quarantine does **not** revoke a held child
  directory FD. The actor creates an unexpected file after the last inventory.
- Root-owning and chmod0700-ing the inner directory blocks that actor.
- Root0400 on an inode does **not** revoke its already-open writer. A hardlink
  pin changes with the library writer; a separately created, streamed and
  fsynced independent copy retains the original bytes.
- An independent copy does **not** preserve bytes subsequently written to the
  source inode. The test retains that changed source; it does not delete it.
- `F_SETLEASE(F_WRLCK)` succeeds on an otherwise unopened regular file and
  returns `EAGAIN` for a held writer **and a shared writable mmap**. In the writer
  test it succeeds after the actor closes. The tests do not leave a lease held.
- After root ownership + 0400, a new unprivileged writer is denied even using a
  pre-opened directory FD. A privileged root writer still succeeds.

These results improve on the prior blocker report: kernel-assisted source
fencing is plausible, not proven impossible. They are **not** a proof on the
`/downloads` or `/chill` datasets, other service mount namespaces, every alias,
all privileged writers, or reboot/crash durability. No lease-break timeout is
used as a permanent exclusion guarantee.

A separate model test demonstrates the qBt metadata ABA boundary. The documented
WebUI API `torrents/delete` accepts `hashes` and `deleteFiles`, not an expected
`added_on`, path, retention revision, or compare-and-delete precondition. A
same-hash removal/re-addition after the final GET can cause the prepared request
to remove the new incarnation. `deleteFiles=false` prevents qBt deleting its
bytes, but does not supply exact metadata eligibility or exclusion. This is a
model of the documented contract, **not** a claimed live qBt experiment.

Source: [qBittorrent 5.0+ WebUI API — Delete torrents](https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-%28qBittorrent-5.0%29#delete-torrents).
Its documented HTTP 200 response is not an absence/readback guarantee either.

## Exact remaining prerequisites, rather than a fake transaction

1. **A durable writer/lifecycle boundary.** qBt, Sonarr and Radarr were observed
   configured as non-root with empty capability bounding sets, but that is not
   a fleet-wide proof: privileged import/remux/admin jobs and namespace/alias
   access have not been fenced. Root-owned paths cannot exclude privileged
   writers. A scan of `/proc` or a PID snapshot is not an enforced protocol.
2. **Exact qBt metadata ownership.** For strict current eligibility and no
   same-hash reincarnation mutation, either provide an actual conditional delete
   in qBt, or exclusively mediate every mutation channel for the transaction's
   lifetime, including across collector death. A GC-only flock or tag does not
   constrain other API clients, auto-management, local UI, or service lifecycle.
   Changing those integrations is outside this gc-only scratch task.
3. **Preservation capacity and actual filesystem support.** Independent retained
   copies consume real storage; hardlinks alone do not protect bytes. Copying
   onto the same constrained source pool can cancel the intended gain. The prior
   read-only handoff recorded chill CAP89 / scratch CAP79, not a capacity grant.
   No source/survivor dataset copies, snapshots, reservations or mounts were
   created here. Positive rpool lease probes are not a download-dataset rollout.
4. **An exercised transaction and recovery implementation.** A journal cannot
   repair deletion of bytes never preserved. There is deliberately no dormant
   half-implementation or `assume_exclusive=True` escape hatch to enable.

A broader approved integration can satisfy these prerequisites; this report
**does not claim GC is impossible**. It does say the complete guarantee cannot
currently be asserted inside the existing unrestricted-writer/API contract.

## Minimal intended transaction once those prerequisites are enforceable

The following is a design, **not executable behavior in this patch**. Every
relevant directory is fd-anchored and opened no-follow; trusted root/mount
administration is explicitly outside the concurrent-writer threat model only
once an approved lifecycle policy makes that true.

### Eligibility and byte boundary

- Preserve all current planner predicates. Additionally validate the literal
  hash/path/file names and typed metadata, exact qBt incarnation, exact per-file
  inventory including directories, and fresh per-file arr identities. Do not
  normalize malformed source tokens into acceptable names. Resolve real source
  and survivor mount IDs, filesystem roots, bind/submount topology and aliases.
- Initially restrict to regular source files with link count one. A source
  hardlinked outside quarantine would have its shared ownership/mode changed by
  fencing; reject rather than silently alter a library inode. Reject special
  files, symlinks, unknown entries, nested mounts, and unsupported ACL policy.
- Under the lifecycle boundary, journal the original tree/metadata and rename
  the entire content tree into a unique root0700 quarantine on the **same source
  filesystem**, with no-replace semantics. Fsync both parents. Never later
  operate on a recreated original pathname.
- Secure each inner directory root0700, top-down through anchored descriptors,
  before using its inventory. Journal ownership/mode/ACL intent before changes.
  Secure each regular source inode root0400 and use an exclusive write lease as
  a **drain test**, not a timed lock: any existing read/write descriptor or
  writable mapping, unsupported operation, or unexpected error retains the
  transaction. Root ownership and permissions must thereafter prevent all new
  untrusted opens; the enforced lifecycle boundary must exclude privileged
  writers and metadata/path changes through every alias.
- Revalidate the complete post-fence tree against the original evidence and
  hash all source bytes only after the fence. Own chmod/chown changes cannot be
  mistaken for evidence that a concurrent writer did not run before the fence.
  Changed/omitted/extra bytes or names mean retain, never recursive cleanup.
- Locate a private keep anchor on each survivor's real filesystem. Retain its
  hardlink pin **and an independent verified byte copy**, not a second name of
  the same inode. Copy from the fenced source into an exclusively created
  root-private file, fsync bytes and directory, prove different inode identity,
  hash-copy equality and exact current arr/pin evidence. Handle ENOSPC, short
  writes and fsync failures before authorization. No automatic keep cleanup.
- With exact qBt metadata fencing still held, revalidate obligations and
  identities. Send only `deleteFiles=false`; verify the exact metadata is absent
  before any local unlink. There is no qBt-mediated file deletion fallback.
- Locally unlink **only** individually journaled, revalidated fenced names.
  Retain unknown/new paths, every preservation object and any incomplete tree.
  No recursive sweep, no recreation-path traversal, no implicit retry after
  an ambiguous crash. Fsync each changed directory.
- Success needs observed metadata absence, verified local removal, a positive
  observed source-filesystem free-space delta and the target threshold. Deadline,
  zero/negative delta or target shortfall is failure. Do not infer physical
  reclaim from logical lengths; retained pins/snapshots and concurrent pool I/O
  can prevent or obscure gains. Never release preservation to manufacture gain.

### Durable journal / bounded recovery contract

Use a versioned root-private journal with an exclusive transaction lock, exact
UUID/mount/object identities, original paths and metadata, preserved-copy hashes,
and per-action progress. Fsync journal and its parent before every side effect;
atomic journal replacement must itself be parent-fsynced. Reject symlinks,
unknown versions, malformed/truncated data, unexpected ownership and conflicting
transactions. Separate filesystem errors from acknowledgment uncertainty.

| Durable state | Next action / recovery rule |
|---|---|
| `prepared` | No mutation yet; reassess under the real lifecycle boundary. |
| `rename-intent` | Reconcile both anchored parents and exact tree identity. Never replace the original path. Both/neither/changed means operator review. |
| `quarantined` / `fence-intent` | Retain every byte; replay only identity-proven fencing after restoring the lifecycle boundary. Never infer writer exclusion from a prior process's lease. |
| `copy-intent` | Partial copies and pins remain. No deletion authority. Reconcile/hash or block; no endless blind recopy/reclaim loop. |
| `preserved` | Revalidate all immutable byte copies, fence and APIs before metadata intent. |
| `metadata-intent` | A crash or lost response may mean the POST happened. Do not resend automatically; retain bytes for reconciliation/operator review. |
| `metadata-absent` | Reestablish exclusion and prove absence/identities on resume; then individual unlink intents only. |
| `unlink-intent(name)` | Reconcile that exact inode/name and preservation, never a recreated original tree. Unknown/changed state blocks; no blind unlink repeat. |
| `removed` | Verify free-space outcome with a bounded deadline; retained copies/pins stay. |
| `verified` / `shortfall` / `needs-review` | Terminal accounting or explicit operator recovery; never automatic preservation cleanup. |

Automated resumption is allowed only for a state whose identity, bytes and
lifecycle preconditions are re-proven; uncertain side effects stop safely for
manual resolution. Persisted absence of a prior lease is not evidence of a
current fence. A partial deletion is always the same unresolved transaction,
never a fresh candidate discovered at its original pathname.

## Test interpretation and future acceptance

The existing eligibility/mount/arr/race tests remain. Five old tests of the
removed API-deletion implementation were retired, including two timeout tests
that would misleadingly pass merely because all apply attempts now return 2.
They are replaced by the test-first apply barrier suite, not relabeled as a new
transaction. The standalone historical `transaction_blocker_probe.py` remains
unchanged and intentionally RED; the new boundary suite asserts the observed
counterexamples and controls and is GREEN without pretending isolation exists.

Before any future destructive implementation is accepted, inject failure and
process death before/after every journal fsync, rename, ownership/mode change,
copy write/fsync, pin, metadata POST/response/readback, unlink and directory
fsync. Replay each on a fresh process. Include dirfd late additions/replacements,
open writers and mmap, root/capable writers, mount/namespace changes, source
hardlinks, ENOSPC, qBt rejection/lost response/same-hash reincarnation, corrupt
journals, recreated original paths and zero/negative/reclaim-shortfall outcomes.
All unexpected bytes and every keep object must survive. Only then use an
explicitly authorized disposable source/survivor dataset canary; never start
with existing media. Passing planner/primitive tests does not waive these gates.
