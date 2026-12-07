# Promotion qualification safety stop

This is an incremental safety stop, **not a qualified promotion driver**. The
historical chain and all its gate logic remain below the unconditional refusal in
`promote.sh`; the unit entry point also refuses before fetching refs or starting
a transient unit. This stop does not revoke direct privileged execution of the
historical helpers and is not an immutable root admission gate. An incremental,
fixed-path root-owned refusal entrypoint is now provided for the final preswitch and
switch calls. It is not installed on the host and does not authorize either action;
see `ROOT-AUTHORITY.md` for its trust boundary and remaining work.

Observed locally: the active systemd unit points to
`/nix/store/vyfacalfw7yc22ikf4ggwvninlily1lb-omniroute-custom-3.8.54-x86_64`;
its `dist/BUILD_SHA` is the abbreviated `c2e54e3ffa`. The local commit
`c2e54e3ffa5ac5448ca6cf9e89def2f004712354` matches that prefix and has a
preserved live ref, but the abbreviated file alone is not full artifact/source
provenance. `c99dcd69fab729a441607061fdefffa1efc057ef` exists locally and is a
merge titled sync published v3.8.55 into release/v3.8.56. No local named ref
pointed to it in this inspection; current remote tip was not checked. Its
merge-base with live is `8e72dbf546f2674da4e1ae9073ad4d4b65b836f0`.

Live first-parent history after that merge-base has nine PR merges (#19574,
#19291, #19284, #18122, #19236, #19237, #19253, #19254, #18142) plus
`c2e54e3ffa5a` test inventory commit. Aggregate live delta against merge-base:
184 files, 5733 insertions, 670 deletions. A no-renames tree comparison between
live and c99 reports 14609 differing paths: this is not a per-patch preservation
verdict. Each original source delta and regression must be inspected against the
new upstream behavior; no such complete verification is claimed here.

Host `/etc/nixos` HEAD/main observed `e6f5f3fdb0d921737fe31160fda1693509a116aa`,
with unrelated dirty retro-station files; they were not modified. No live service,
configuration, credential, remote, or provider request was changed or made.

The historical final integration loop now refuses a nonzero preswitch or switch
child status before reporting completion, including when a stale rehearsal receipt or
misleading child output says success. The regression executes that loop's actual
shell text with disposable child/host-command fixtures; it is not a full native
host transaction, a root-authority qualification, or an activation. The
unconditional stops above it and in the wrapper remain unchanged. The historical
`preswitch.sh` now rejects failed build, backup and rehearsal child statuses before
publishing a completion, including when output or a prior receipt looks successful.
Its complete shell is exercised with relocated synthetic commands; this does not
qualify backup consistency, child retirement, receipt authority or root deployment.
The embedded SQLite backup worker now refuses any `integrity_check` result other
than the single `ok` row, before copying the environment or starting rehearsal.
An isolated native SQLite CHECK-constraint violation reproduced the prior rc0 and
is rejected after this change; this is not proof of snapshot consistency, backup
child custody, bounded completion, crash recovery, or migration compatibility.
The historical
`switch.sh` now rejects a failed profile or native configuration switch even if
health would pass, and retains failure across independently attempted rollback
steps. Its complete shell runs in tests with relocated disposable synthetic host
commands; these are not real activation, authority, migration or recovery proof.

Unclosed blockers: immutable root-executed admission and independently authenticated
public source/package anchors while binding the private candidate; full unchanged
artifact/secret and other release gates; native host-adapter status custody and
independent child stop/reap; tested rollback, migration compatibility and quarantine;
complete live patch behavioral inventory and exact artifact binding; full-system
integration with the separate staged proposal and independent review. Its REVIEW.md
also explicitly records absent live old identities, fresh backup binding, real protocol
probe and incomplete crash/cancellation matrix. A unit-fixture safety-stop test does
not prove any of these gates or revoke other host entrypoints.
