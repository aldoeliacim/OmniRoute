# huitecoya — how this server is built

**For: Aldo.** You built the old box on Proxmox. I rebuilt it on NixOS while you
weren't looking, so this is the handover: what changed conceptually, where
everything lives, and how to do the ten things you'll actually need to do.

Verified live 2026-08-30. If something here disagrees with the machine, the
machine is right — tell me and I'll fix the doc.

---

## 1. The one idea you need first

On Proxmox you **did** things and the system remembered them: `apt install nginx`,
edit `/etc/nginx/nginx.conf`, `systemctl enable`. The state of the box was the sum
of every command anyone had ever run. That's why a rebuild was scary — nobody
could enumerate those commands.

NixOS inverts it. **A single git repo describes the whole machine, and the machine
is regenerated from it.** You don't install; you *declare*, then rebuild.

```
/etc/nixos/*.nix   →   nixos-rebuild switch   →   running system
   (the truth)              (the compiler)          (disposable)
```

Three consequences that will bite you if you forget them:

1. **Hand-editing `/etc` does nothing durable.** Most of `/etc` is symlinks into
   `/nix/store` (read-only). Edit `/etc/nginx/nginx.conf` and the next rebuild
   overwrites it. *Change the `.nix` file instead.*
2. **`apt`/`pacman` don't exist.** Nothing here is imperative-installed.
   To add a package you add it to a `.nix` file and rebuild.
3. **Every rebuild is a bootable generation.** Bad change → pick the previous
   generation in the boot menu, or `nixos-rebuild switch --rollback`. This is why
   I was willing to rebuild your production box: mistakes are one reboot from undone.

**The repo is the backup.** `git@github.com:aldoeliacim/huitecoya.git`. Lose the
disks and you rebuild this exact machine from that repo plus the ZFS data.

---

## 2. Hardware

| Part | What |
|---|---|
| CPU | AMD **EPYC 7513**, 64 cores |
| RAM | **251 GB** |
| GPU | **Intel Arc B580** (Battlemage) — Jellyfin transcode + voice models |
| Board | ASRock Rack **ROMED8-2T** |
| OS | **NixOS 26.11 (Zokor)**, kernel 7.2.10 / ZFS 2.4.4 |

The old PVE box was a Xeon E5-2680 v4 / 94 GB / RX 580. That hardware is now
**Tania's PC** (`alheli`). The RX 580 is gone, so any `amdgpu` procedure you
remember is dead — this box is `xe` (Intel).

**BMC/IPMI at `192.168.1.9` does not work from the host.** NC-SI sideband shares
the same BCM57416 LOM as `lan0` and the dedicated IPMI port is uncabled, so the
host can't reach its own BMC. Use **`eliacim`** as the LAN peer, but verify its
route is actually Ethernet, not an accepted Tailscale subnet route. On the
latest check even a temporary direct host route did not restore BMC networking;
KCS worked but network access must not be assumed. See [hardware trial
procedure and verified limits](HARDWARE-STACK.md).

---

## 3. Storage — four ZFS pools, deliberately different

```
rpool     2×1.5TB Intel P4608 NVMe   MIRROR      root, /home, incus
chill     1× 28TB ST28000NM000C      single      /chill  (media)
cloud     1× 12TB HUH721212ALE601    single      /cloud  (images/backups)
scratch   3× laptop HDDs             stripe      /scratch (throwaway)
```

**Only `rpool` is redundant.** Confirmed 2026-08-30: `chill` was created
single-disk on 2025-11-28 (`zpool create ... /dev/disk/by-id/ata-ST28000NM000C-3WM103_ZXA0E9E8`)
and has **never** had a mirror attached — `zpool history` shows no `attach`, ever.
There is no missing or failed second drive; the second 28 TB was never purchased.

> 📌 **TO BUY: a second ST28000NM000C (or equivalent 28 TB).** Once installed:
> `zpool attach chill ata-ST28000NM000C-3WM103_ZXA0E9E8 <new-disk-by-id>`
> That converts the single vdev to a mirror and resilvers 22.6 TB in place, no
> downtime, no data movement. 32 SATA ports exist and only 6 are populated, so
> there is a free port and a free bay waiting.

Until then it means:

- `chill` (22.6 TB of media) dies with one disk. Re-downloadable, so acceptable.
- **`cloud` holds the only copy of the 605 GB Micron disk image** and has no
  redundancy. ⚠️ If that image matters, mirror it off-box.
- `scratch` is a *stripe* of three old laptop drives — any one failing loses all
of it. **This is deliberate: it is a run-to-failure pool.** The point is to use
up whatever life those drives have left, so a death is an *expected outcome*,
not an incident.

Two of the three are already visibly dying, and that is fine:

| Serial | Drive | Condition |
|---|---|---|
| `W62F3F9W` | ST500LM021 500 GB | **464 uncorrectable**, 8,614 realloc events |
| `WDEYMX74` | ST1000LM035 1 TB | **624 reallocated sectors**, 44,359 h |
| `82E6YNWGF` | Toshiba MK5075GSX 500 GB | healthy |

**Nothing on `scratch` needs saving.** `/downloads` (1.24 TB) is qBittorrent's
save path, and the pipeline moves finished downloads to Chill immediately — so
it holds transient data by design. Anything lost is re-downloadable. The two
`subvol-*` datasets are already mirrored to `cloud/backup-subvol-*`.

**When a drive dies, do not attempt recovery — rebuild the pool:**

```bash
# 1. identify the dead disk BY SERIAL (sdX renumbers across boots)
smartctl -i /dev/sdX | grep -E "Device Model|Serial"
# 2. power off, physically pull it, boot back up
# 3. recreate from the survivors
zpool destroy scratch
zpool create -o ashift=12 scratch /dev/disk/by-id/<surviving> /dev/disk/by-id/<surviving>
zfs create scratch/downloads
zfs set mountpoint=/downloads scratch/downloads
chown 956:956 /downloads/qbt        # uid 956 = qbittorrent
```

> ⚠️ **Do NOT press the spare 2 TB `ST2000VX007` (`WFM4AGCM`) into service here.**
> It is a SkyHawk surveillance-class drive held for the planned huitecoya site
> camera build — not a scratch spare. Let scratch shrink as its disks die.

The `Chill stack health monitor` cron already detects a non-`ONLINE` scratch and
now emits this runbook inline with the alert.

Capacity readings and their measurement date are listed in §9. Treat media and
download capacity separately; do not delete library content to hide pressure.

**Snapshots run automatically** (frequent/hourly/daily/weekly timers), but only on
datasets tagged `com.sun:auto-snapshot=true` — currently `rpool/home` and
`rpool/var`. **Media and `/cloud` are NOT snapshotted.**

### The mirrored-root gotcha

Mirroring root gives you two disks but UEFI only boots one ESP. If the first NVMe
dies, an unsynced second ESP means the box won't boot — a mirror that doesn't
survive the failure it exists for. Hence **`sync-esp.timer`**: it mirrors
`/boot` to the second P4608's ESP so either half can boot alone.

---

## 4. Networking

| Interface | Address | Role |
|---|---|---|
| `vmbr0` | **192.168.1.1/24** | LAN bridge (kept the PVE-era name for muscle memory) |
| `tailscale0` | **100.64.1.1** | tailnet, node ID 18 (renumbered from 100.64.0.9 on 2026-09-07) |
| `incusbr0` | 10.10.10.1/24 | Incus containers |
| `docker0` / `br-…` | 172.17-18.x | Docker |

Gateway is `192.168.1.254` (the Telmex router). **The box is `.1`, not the router**
— unusual, deliberate, and it will confuse you at 3am.

**huitecoya advertises `192.168.1.0/24` to the tailnet**, so anything on the
tailnet can reach the whole LAN through it. This broke during the rebuild (the
old `pve` Headscale node was *deleted*, not renamed, and the new node came up with
no routes) — including BMC access during an outage. Fixed with
`useRoutingFeatures = "both"` + `--advertise-routes`, then approved in Headscale.

> ⚠️ **NixOS gotcha:** `extraUpFlags` only apply when `tailscale up` actually runs.
> On an already-authenticated node, a rebuild keeps the old settings. To change
> routes on a live node use **`tailscale set`**, not a rebuild.

---

## 5. The config repo — what each file owns

17 modules, imported by `flake.nix`. Split by concern so you can read one file to
understand one subsystem.

| File | Owns |
|---|---|
| `configuration.nix` | base: users, SSH, ZFS, firewall, tailscale, hostname, `sync-esp` |
| `disko.nix` | **declarative partitioning** — the disk layout above, as code |
| `chill.nix` | the *arr stack: jellyfin, radarr, sonarr, prowlarr, bazarr, qbittorrent, seerr, unpackerr, flaresolverr, recyclarr; the three Chill maintenance timers (downloads-gc, livetv-mx, latino-gate) |
| `chill-custom.nix` | your own Chill services: portal, studio, payments, io-gate, seerr-webhook |
| `chill-extra.nix` | jfa-go, whisper-arc, retro-station, pipewire/seatd |
| `chill-stats.nix` | chill-stats |
| `ingress.nix` | **nginx + cloudflared** — all public entry |
| `observ.nix` | grafana, victoriametrics, victorialogs, vmagent |
| `hal-compute.nix` | docker, firecrawl, hal-tv, whisper-tv |
| `hal-voice.nix` | f5-arc, gsv-arc (TTS) + venv provisioning |
| `skullking.nix` | skullking app + mongodb + redis |
| `quetzalogic-backend.nix` | quetzalogic backend |
| `arena101.nix` | arena101 |
| `host-services.nix` | samba, postfix, fail2ban, smartd, ddclient |
| `services.nix` | incus, immich, cockpit, prometheus |
| `gpu-watchdog.nix` | verified Jellyfin CPU failover; sandbox denies host reboot |
| `hardware-platform.nix` | coherent kernel/ZFS/firmware pin, production compatibility assertions and guarded trial rollback |
| `flake.nix` | pins nixpkgs + imports everything |

**Why additional nixpkgs inputs?** `nixpkgs-hardware` supplies only the supported
kernel/ZFS/firmware combination; applications keep their original package pin.
`nixpkgs-prowlarr` isolates the existing Prowlarr package pin. ES-DE uses its
upstream AppImage rather than a separate historical nixpkgs tree.

---

### What the CT102 port did NOT carry — and how to check for more

The port copied `/var/lib/<service>` state directories. That is exactly the
scope of what came across. Anything a service kept **outside** its state dir was
dropped, and nothing told you. Found and fixed 2026-09-05:

| Lost | Why the port missed it | Symptom |
|---|---|---|
| Jellyfin profile pictures | files copied, but the DB stored their **absolute** path `/etc/jellyfin/users/...` (Arch layout); NixOS uses `/var/lib/jellyfin/config` | every avatar 404, journal full of `Could not find file '/etc/jellyfin/...'` |
| `recyclarr` | its timer was a hand-written unit in `/etc/systemd`, not a package | Radarr custom-format scores drifted, unsynced for 12 days |
| `chill-downloads-gc` timer | same — script under `/opt/chill` came across, the schedule didn't | `/downloads` climbing toward the 100% incident of 2026-08-22 |
| `chill-livetv-mx` timer | same | EPG frozen at 2026-08-23 |
| `chill-latino-gate` timer | same | the Claude Code cron that *drains* its spool reported "nothing new" for 12 days because nothing was *filling* it |

The old rootfs is still available for exactly this kind of audit:

```sh
# CT102 (dionysus) root disk, byte-for-byte, read-only
sudo mount -o ro,loop \
  /cloud/pve-migration-backup/images/102/vm-102-disk-0/disk.raw /mnt/dionysus

# what was ENABLED there that has no unit here?
ls /mnt/dionysus/etc/systemd/system/*.wants/
# what did /usr/local/bin and /opt hold?
ls /mnt/dionysus/usr/local/bin /mnt/dionysus/opt

sudo umount /mnt/dionysus
```

Row counts in the service databases (users, requests, indexers, watched state)
were verified equal or higher on huitecoya — the *data* migrated; it was the
*schedules* and *absolute paths* that did not.

---

## 6. Public entry — two independent paths

```
Internet ──► Cloudflare ──► cloudflared tunnel `pve-homelab` ──► nginx ──► service
                                                                  (127.0.0.1:PORT)
LAN/tailnet ─────────────────────────────────────────────────────► nginx / port
```

There is **no open inbound port on your router**. Everything public arrives
through the Cloudflare tunnel, which dials *out*. That's why services keep working
when your WAN IP changes and why there's no port-forward to maintain.

⚠️ nginx still serves 8 vhosts from **`/etc/nginx-migrated/sites-enabled/`** —
imperative leftovers from the PVE migration, *not* declared in `ingress.nix`.
That's real technical debt: those files are exactly the kind of state NixOS is
supposed to eliminate, and a `nixos-rebuild` won't recreate them if lost.

---

## 7. Containers — Incus only, and only for CI

Proxmox LXC is gone. **All 8 former LXC guests are retired** — `dionysus`,
`observ`, `pve-compute`, `hal-compute`, `cloud`, `meliland-arch`, `gh-runner`,
`aldo`, plus the `pve-windows` VM. Everything they ran is now a native systemd
unit on the host.

What remains is **Incus** with exactly two containers, both GitHub Actions runners:

| Container | IP | Purpose |
|---|---|---|
| `gh-runner` | 10.10.10.51 | 23 runners across 3 tenants (dds, qzl, hermes) |
| `gh-runner-zeroclaw` | 10.10.10.50 | zeroclaw CI |

`dionysus`, `pve-compute`, `hal-compute`, `janus` are now just **SSH aliases for
huitecoya itself** — old names, same box. `pct` does not exist.

---

## 8. The ten things you'll actually do

```bash
# 1. Change anything: edit the .nix, then
sudo nixos-rebuild switch --flake /etc/nixos#huitecoya

# 2. Test without committing to it (reverts on reboot)
sudo nixos-rebuild test --flake /etc/nixos#huitecoya

# 3. Undo a bad change
sudo nixos-rebuild switch --rollback     # or pick an older generation at boot

# 4. See what generations exist
nixos-rebuild list-generations

# 5. Service status / logs — normal systemd, nothing exotic
systemctl status jellyfin
journalctl -u jellyfin -f

# 6. What is this service's config? (units are generated, so read the source)
systemctl cat jellyfin

# 7. Find which .nix owns a service
sudo grep -rn "jellyfin" /etc/nixos/*.nix

# 8. Run a program without installing it
nix shell nixpkgs#htop -c htop

# Lint the config (both are currently at zero findings)
nix run nixpkgs#statix -- check .      # anti-patterns
nix run nixpkgs#deadnix -- .           # unused bindings

# 9. Free disk space (old generations pile up)
sudo nix-collect-garbage -d          # nix-gc.timer already does this

# 10. Update packages: bump the lock, rebuild
sudo nix flake update /etc/nixos && sudo nixos-rebuild switch --flake /etc/nixos#huitecoya
```

### Seeing what a rebuild will actually change

`nixos-rebuild` tells you it succeeded, not *what moved*. `nvd` diffs two
system generations by package version — this is how you find out an update
bumped openssl or dropped a service, **before** you commit to it:

```bash
# build the new system WITHOUT activating it, then diff against what's running
sudo nixos-rebuild build --flake /etc/nixos#huitecoya
nix run nixpkgs#nvd -- diff /run/current-system ./result

# or compare the last two generations after the fact
nix run nixpkgs#nvd -- diff /nix/var/nix/profiles/system-{52,53}-link
```

`nixos-rebuild build` is the safe verb: it produces `./result` and changes
nothing live. Diff it, then `switch` only if the diff looks sane.

### Checking for known vulnerabilities

```bash
sudo nix run nixpkgs#vulnix -- /run/current-system     # runtime closure only
sudo nix run nixpkgs#vulnix -- --system                # incl. build-time deps
```

⚠️ **Read the output sceptically.** vulnix matches package *name + version*
against the NVD feed; it cannot see that nixpkgs backported a fix, so it
over-reports. A CVSS 9.8 line is a prompt to check whether that package is
genuinely in the runtime closure (`nix why-depends /run/current-system <drv>`),
not a confirmed exposure. Treat the number as a to-triage list.

### Rule: missing tools get DECLARED, never worked around

If something you need isn't on `PATH`, add it to `environment.systemPackages`
in `configuration.nix` and rebuild. Do not hardcode a `/nix/store/...` path, do
not borrow a binary from another package's closure, and do not write a script
that resolves the tool at runtime.

The failure that set this rule: a media-mux script found no `ffmpeg`, and the
only one in the store was **`jellyfin-ffmpeg`** — a patched fork pinned to
Jellyfin's needs, not a general-purpose ffmpeg. Borrowing it would have worked
today and silently drifted the moment Jellyfin bumped its fork.

```bash
# add the package to environment.systemPackages, then:
sudo nixos-rebuild switch --flake /etc/nixos#huitecoya
command -v <tool>          # must resolve under /run/current-system/sw/bin
```

Currently declared for this reason: `ffmpeg-full`, `mediainfo`,
`mkvtoolnix-cli`, `python3`, `bc` — each added after it actually blocked work,
not speculatively.

### Linting

```bash
# Explicitly build all four pinned gates (no system activation or lock changes).
nix build --no-link --no-write-lock-file --print-build-logs \
  .#checks.x86_64-linux.format \
  .#checks.x86_64-linux.statix \
  .#checks.x86_64-linux.deadnix \
  .#checks.x86_64-linux.chill-automation

nix fmt --no-write-lock-file         # format tracked Nix files recursively
bash ./check-gate-test.sh            # isolated baseline + negative gate tests
```

**These are enforced through `system.extraDependencies`, not an implicit
`nix flake check`.** `flake.nix` puts all four `checks.x86_64-linux` outputs in
the NixOS system closure. Normal system builds (including `nixos-rebuild
build`, `test` and `switch`) must realize those dependencies before succeeding;
a cached successful derivation can be reused. `nixos-rebuild` does **not** run
`nix flake check` automatically. For gate execution evidence use the explicit
build above; add `--rebuild` to rerun an already-built check rather than reuse it.
A `nix flake check` summary alone is not evidence that checks executed.

The four gates are:

- **format:** pinned nixfmt with `--check --strict --verify`, recursively over
  Nix source, including nested ARR modules and hidden `.nix` files.
- **statix:** anti-pattern checking from the source root, honoring `statix.toml`.
- **deadnix:** unused bindings with `--fail --hidden`.
- **chill-automation:** Python regression suites, shell test runner and media
  classifier self-test; ShellCheck runs on all `chill-automation/**/*.sh`
  payloads/test scripts and `check-gate-test.sh`. A nonzero shell/test exit
  fails this derivation too. These are native checks, not NixOS VM tests.

Git flakes check **tracked working-tree content**, including tracked dirty
files; new files must be explicitly added to Git before they are gated. With no
arguments, `nix fmt` also uses the recursive tracked Nix file list, leaving
untracked backups alone; explicit formatter arguments target the supplied paths.
The negative-test script snapshots the selected flake into the Nix store, then
injects fixtures only into unique disposable `/tmp` copies. It never overwrites
the source checkout, rebuilds the system or activates services. It exits nonzero
on an unexpected baseline failure or an accepted bad fixture. An optional flake
reference selects another source; `path:` flakes include the entire directory,
so only use curated copies with that form. No CI or Git hooks are required for
the four closure dependencies.

> Gotcha found while building this: `statix check ${./.}` **silently ignores
> `statix.toml`**. statix looks for its config by walking up from the *current
> directory*, not from the path you hand it, so the check must `cd` into the
> tree first. It passed for the wrong reason until that was fixed.

**`statix.toml` disables one rule on purpose.** `repeated_keys` wants
`services.radarr.*` + `services.sonarr.*` collapsed into a nested
`services = { ... }` block. Both forms evaluate to the same thing, but the flat
form is what the NixOS manual uses *and* what keeps `grep -rn "services.radarr"`
working - the exact command section 8 tells you to use to find a service's
owning module. The reasoning lives in `statix.toml` so nobody "fixes" it back.

**Inspect the build impact of a cleanup.** The system derivation below includes
the source-sensitive gate dependencies, so even formatting-only or documentation
edits can change its hash. A different hash is not by itself a runtime behavior
change; review the source diff and compare built generations with `nvd` as above.

```bash
nix eval .#nixosConfigurations.huitecoya.config.system.build.toplevel.drvPath --raw
```

**Always `git commit` in `/etc/nixos` after a change that works.** The repo is the
machine; an uncommitted change is an undocumented one.

---

## 9. Things that will surprise you

- **`python3` is not on `PATH`** for scripts, even though Python exists. Nix only
  exposes what's declared. Use `nix shell nixpkgs#python3 -c ...` or run the
  parsing on another box (I hit this counting Radarr's library).
- **`/etc/nginx-migrated/`** is imperative debt, see §6.
- **`systemctl cat`, not `cat /etc/systemd/…`** — units live in `/nix/store`.
- **A rebuild won't re-run `tailscale up`** (see §4).
- **The GPU monitor cannot reboot the host.** A confirmed Arc wedge/reset storm
  switches Jellyfin to verified CPU encoding without restarting the server.
  Privilege, socket and syscall restrictions enforce that boundary; production
  assertions prevent weakening it. Four simultaneous native CPU HLS streams
  passed with GPU access deliberately denied. Existing poisoned streams may
  need a retry. See [fault containment and its exact limits](GPU-FAULT-CONTAINMENT.md)
  and [the separate driver-stack correction](HARDWARE-STACK.md).
- **`/chill` at 96% and `/downloads` at 94%** (2026-10-16 `df`) — capacity needs a separate archive/expansion decision; do not silently delete media.
- **ECC**: rasdaemon held 13,856 corrected events as of 2026-10-16; these are
  cumulative, not per-boot counts. The latest recorded event preceded the 7.2
  trial boot. Historical A1 faults still require physical DIMM validation, and
  the BMC SEL is full: do not interpret its old last event as clean hardware.

---

## 10. If it won't boot

1. At the boot menu, pick the **previous generation**. NixOS keeps them; this is
   the single biggest safety net you gained in the migration.
2. If the first NVMe died, the second ESP is synced (`sync-esp.timer`) — it should
   boot from either half.
3. No console? BMC is unreachable from the host by design (§2) — go through
   **`eliacim`** on the LAN.
4. Worst case: boot a NixOS ISO, `zpool import -f rpool`, and
   `nixos-install --flake` from the git repo. The machine is reproducible; that's
   the whole point.
