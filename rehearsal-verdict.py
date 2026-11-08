#!/usr/bin/env python3
"""Judge a start rehearsal from its recorded outcome, not from the fact that it ran.

Usage: rehearsal-verdict.py <preswitch-or-rehearsal-record>
Prints one `rehearsal_verdict=pass` or `rehearsal_verdict=FAIL <reasons>` line and
exits 0 only on pass. Every expectation is an exact value: a missing line is a
failure, so a rehearsal that never reached a step cannot pass it by omission.
"""
import sys

# Exact outcomes a healthy candidate records. The local-only codes are the
# access policy itself: loopback and private clients reach the auth wall (401),
# everything public, spoofed or tunnelled is refused outright (403).
EXPECTED = {
    "render_rc": "0",
    "preflight_rc": "0",
    "runtime_props_are_private": "yes",
    "localonly_direct_loopback": "401",
    "localonly_private_client_via_proxy": "401",
    "localonly_public_client_via_proxy": "403",
    "localonly_spoofed_left_entry": "403",
    "localonly_loopback_only_chain": "403",
    "localonly_cloudflare_tunnel": "403",
    "server_exit": "0",
    "server_unit_rc": "0",
    "rehearsal_cleanup": "done",
    "rehearsal_complete": "1",
}
REQUIRED_LINES = ("preflights=pass",)


def verdict(lines):
    values = {}
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key not in values:
            values[key] = value
    reasons = []
    for key, want in EXPECTED.items():
        got = values.get(key)
        if got != want:
            reasons.append(f"{key}={got if got is not None else 'missing'}(want {want})")
    health = values.get("health", "")
    if not health.startswith("200 "):
        reasons.append(f"health={health or 'missing'}(want 200)")
    for required in REQUIRED_LINES:
        if required not in lines:
            reasons.append(f"missing '{required}'")
    db = [l for l in lines if l.startswith("rehearsal_db ")]
    if not db or not db[0].endswith("integrity ok"):
        reasons.append("rehearsal_db integrity not ok")
    if any(l.startswith("rehearsal=FAILED") for l in lines):
        reasons.append("rehearsal aborted")
    return reasons


def main():
    with open(sys.argv[1], encoding="utf-8", errors="replace") as handle:
        lines = [l.rstrip("\n") for l in handle]
    reasons = verdict(lines)
    if reasons:
        print("rehearsal_verdict=FAIL " + "; ".join(reasons))
        return 1
    print("rehearsal_verdict=pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
