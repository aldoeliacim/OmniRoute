# Chill direct-origin DDNS

The native `ddclient.timer` runs every five minutes. Its `ExecStartPost`
reconciles the exact apex A record against HTTPS WAN discovery and independently
reads it back. The required state is current global IPv4, `proxied=false`,
TTL 300. No other DNS record is touched. Wrong record identity, malformed API
responses, failed authorization, invalid WAN discovery, or ineffective updates
fail the systemd unit rather than reporting green.

Credentials live at `/etc/ddclient-token`, root-owned mode 0600, and are staged
for the DynamicUser via systemd LoadCredential. Never add credentials to Git,
the Nix store, command arguments, or journal output. The account token grants
DNS Read/Write and Zone Read only for chill.watch. Its nonsecret ID is
`d4802585eb63b12c577410ebf5cb5fb5`; its owner-only backup is on the management
host at `~/.hermes/secrets/chill-ddns-cf-token`.

## Verification

- `nixos-rebuild build --flake /etc/nixos#huitecoya` includes `check-chill-ddns`
  and all existing build-bound format/statix/deadnix/automation gates.
- `systemctl start ddclient` must succeed and journal the verified postcondition.
- Check `systemctl show ddclient -p Result` and `systemctl is-active ddclient.timer`.
- Read back the exact A record using Cloudflare API/CLI, then load
  `https://chill.watch` in a real browser. HTTP alone does not prove rendering.

## Executed incident controls (2026-10-26)

Seven regression tests passed under the pinned Nix Python. A deliberate invalid
credential made the actual deployed unit fail with `Result=exit-code`, despite
native ddclient's `ExecMainStatus=0`; the valid credential was restored in a
finally block and the unit recovered. Changing only the live TTL to 120 was
repaired to 300 by the real unit and independently read back. The new credential
was denied access to an unrelated zone (HTTP 403). Public HTTPS returned 200
and the browser rendered the normal sign-in page.

This prevents false-green DDNS runs and repairs record drift; it cannot promise
availability during ISP, power, router, provider or credential-revocation outages.
