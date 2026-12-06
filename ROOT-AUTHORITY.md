# Incremental root promotion authority — disabled

`promote.sh` now names a fixed root entrypoint for its final preswitch and switch
operations, instead of asking root to run scripts in this user-writable checkout.
The two existing unconditional promotion stops remain. The new entrypoint refuses
both operations unconditionally: it provides no deployment or installer. Its sole
successful operation, `status`, reports that promotion is disabled. The historical
helpers remain available to anyone with broader root/sudo access, so this is not a
host-wide access-control boundary and does not revoke any existing privileges.

The intended installation path is `/var/lib/omniroute-promotion/root-promotion-gate.py`.
It must be installed by a trusted administrator only after independent review and
verification of the exact source bytes, from a root-trusted source; copying this
user-writable checkout with sudo is not an authenticated installation. No install
was performed. Root owns the entire path and executable and no component may be
group/other writable or a symlink; the entrypoint checks these conditions. Its
interpreter is the exact named Nix store Python, invoked in isolated mode. The store,
kernel, procfs, root and the installed entrypoint's initial bytes are trust anchors;
self-checks after the interpreter opens the script cannot authenticate a substituted
script or malicious root. The Nix store interpreter path must be retained by a proper
root-owned deployment closure before any future installation.

The final-loop caller must not fall back to user-writable scripts when this entrypoint
is absent or refuses. The existing loop's status tests use synthetic replacement
children to test propagation; those are not authorization tests. The separate root
authority test uses real host uid 0 with a private mount, network and PID namespace,
read-only Nix store, and a disposable tmpfs `/var`. It exercises direct shebang and
pinned Python invocation, ownership/mode/link/path and command substitutions, a
real uid 65534 attacker, and the disabled action refusals. No real host target or
credentials are mounted. The test requires passwordless sudo, bwrap and the pinned
interpreter; absence is a failure, not a skipped root test.

This is not completed immutable authority for the whole promotion transaction.
Historical artifact and NixOS operations before the final calls still use sudo and
mutable inputs, and privileged helpers can be invoked separately. A safe executable
transaction requires independent review of all sources, target and tool identity,
root-owned context and safe deployment packaging, the provenance and full artifact
gates, process custody, migration/recovery, live host integration, and removal of
stops only under a separate qualified approval. A status success is not promotion
approval. See `QUALIFICATION-STOP.md` and the staged integration `REVIEW.md`.
