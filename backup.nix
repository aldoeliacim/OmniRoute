# backup.nix — off-host backup of huitecoya's irreplaceable state.
#
# WHY THIS EXISTS: before 2026-09-12 there was NO off-host copy of anything.
# zfs-auto-snapshot runs locally (good for "I deleted a file", useless for
# "the host died"), and `cloud` + `chill` are single-disk vdevs. rpool is the
# only mirror, and it has no off-host copy either.
#
# WHAT IS BACKED UP: service state that cannot be regenerated. Measured on
# 2026-09-12 at ~9.0 GB total. Deliberately EXCLUDED because rebuildable:
#   jellyfin/metadata (16 GB, re-scraped)   jellyfin/transcodes
#   radarr MediaCover (2.8 GB, re-fetched)  immich/thumbs + encoded-video
#   Incus containers (nix + git)            media pools (redownloadable)
#   /home/aldo/ROMs (112 GB) + generated build/dependency trees.
# Source-only /home is included (~3.7 GB) because two worktrees are dirty and
# several repositories are local-only.
#
# TARGET: quetzalogic:/data/restic/huitecoya over sftp. huitecoya deliberately
# runs tailscale accept-dns=false (server stability) and therefore CANNOT
# resolve the MagicDNS name `quetzalogic`; use its re-derived authoritative
# tailnet address 100.64.0.0 here. quetzalogic has no ZFS and ~53 GB free, which rules out zfs send/syncoid and sizes the
# retention below. restic dedups + encrypts at rest, so the repo password
# is the only thing standing between a stolen target disk and your data.
#
# SECRET: /etc/restic/platform-state.pass, root 0600, created by hand and
# NEVER in the nix store (passwordFile is a runtime path, not a derivation).
#
# NOT DONE UNTIL RESTORED: per the house rule a backup that has never been
# restored is a hypothesis. The first-run restore test lives in the commit
# that adds this file; `restic-platform-state snapshots` shows the history.
{ config, pkgs, ... }: {
  services.restic.backups.platform-state = {
    repository = "sftp:hal@100.64.0.0:/data/restic/huitecoya";
    passwordFile = "/etc/restic/platform-state.pass";
    initialize = true; # create the repo on first run instead of failing

    paths = [
      # Live configs and non-SQLite state. Source DB files are explicitly
      # excluded below; transactionally consistent copies are staged by
      # backupPrepareCommand and included via /var/backup/platform-state.
      "/var/lib/jellyfin/data"
      "/var/lib/jellyfin/config"
      "/var/lib/jellyfin/plugins"
      "/var/lib/radarr/.config/Radarr"
      "/var/lib/sonarr/.config/NzbDrone"
      "/var/lib/bazarr"
      "/var/lib/private/jellyseerr/config"
      "/var/lib/private/prowlarr"
      "/var/lib/qbittorrent"
      # voice endpoint: device tokens + TLS key (root 0600, restic runs as root)
      "/var/lib/hal-realtime"
      # immich: the ORIGINAL photos/videos + its own db backups. thumbs and
      # encoded-video regenerate from these.
      "/cloud/immich/upload"
      "/cloud/immich/library"
      "/cloud/immich/profile"
      "/cloud/immich/backups"
      # Host identity and source that is NOT guaranteed to exist upstream.
      # /home/aldo/work measures 68 GB raw but only ~3.5 GB after generated
      # node_modules/target/venv/build trees are excluded below. It currently
      # contains two dirty Arena worktrees and local-only repos.
      "/root/.ssh"
      "/home/aldo/.ssh"
      "/var/lib/tailscale"
      "/home/aldo/work"
      "/home/aldo/flappy"
      "/home/aldo/hal-fw-build"
      "/home/aldo/bin"
      "/home/aldo/.config"
      "/home/aldo/hal-tv"
      "/home/aldo/hal-tv-build"
      # Online SQLite copies + PostgreSQL dump from backupPrepareCommand.
      "/var/backup/platform-state"
    ];

    exclude = [
      # Derived caches / logs.
      "/var/lib/radarr/.config/Radarr/MediaCover"
      "/var/lib/radarr/.config/Radarr/logs"
      "/var/lib/sonarr/.config/NzbDrone/MediaCover"
      "/var/lib/sonarr/.config/NzbDrone/logs"
      "/var/lib/bazarr/log"
      "/var/lib/private/jellyseerr/config/logs"
      "*.log"
      "*.log.*"
      # Generated source/build trees; these are recreated from manifests.
      "node_modules"
      "target"
      ".venv"
      "venv"
      "dist"
      "build"
      ".cache"
      ".pytest_cache"
      "__pycache__"
      ".npm"
      ".cargo"
      ".bun"
      # Never copy a live SQLite database: DB/WAL/SHM read at different
      # instants can make a snapshot that exists but will not restore. The
      # backup API copies below are the only DBs entering the repository.
      "/var/lib/jellyfin/data/*.db*"
      "/var/lib/jellyfin/data/introskipper/*.db*"
      "/var/lib/radarr/.config/Radarr/*.db*"
      "/var/lib/sonarr/.config/NzbDrone/*.db*"
      "/var/lib/bazarr/db/*.db*"
      "/var/lib/private/jellyseerr/config/db/*.sqlite*"
      "/var/lib/private/prowlarr/*.db*"
    ];

    # A live copy of a database is not a backup. PostgreSQL gets a logical
    # dump; every SQLite database is copied through SQLite's online backup API
    # and then PRAGMA quick_check'd. Fail the whole unit on any missing/corrupt
    # critical DB: a green backup that silently lacks state is worse than red.
    backupPrepareCommand = ''
      set -euo pipefail
      STAGE=/var/backup/platform-state
      ${pkgs.coreutils}/bin/rm -rf "$STAGE"
      ${pkgs.coreutils}/bin/install -d -m 0700 "$STAGE/sqlite/jellyfin" "$STAGE/postgresql"

      backup_sqlite() {
        src="$1"
        dst="$2"
        test -f "$src"
        ${pkgs.coreutils}/bin/install -d -m 0700 "$(${pkgs.coreutils}/bin/dirname "$dst")"
        ${pkgs.sqlite}/bin/sqlite3 "$src" ".timeout 30000" ".backup '$dst'"
        test "$(${pkgs.sqlite}/bin/sqlite3 "$dst" 'PRAGMA quick_check;')" = ok
      }

      # Jellyfin core + plugin DBs. KodiSyncQueue is a LiteDB database plus
      # companion log, not SQLite despite the .db suffix; copy that pair under
      # a brief service pause below.
      test -f /var/lib/jellyfin/data/jellyfin.db
      for src in /var/lib/jellyfin/data/*.db; do
        test -f "$src" || continue
        case "$(${pkgs.coreutils}/bin/basename "$src")" in kodisyncqueue*.db) continue ;; esac
        backup_sqlite "$src" "$STAGE/sqlite/jellyfin/$(${pkgs.coreutils}/bin/basename "$src")"
      done
      for src in /var/lib/jellyfin/data/introskipper/*.db; do
        test -f "$src" || continue
        backup_sqlite "$src" "$STAGE/sqlite/jellyfin/introskipper-$(${pkgs.coreutils}/bin/basename "$src")"
      done

      # LiteDB has no safe online-copy primitive in the installed toolchain.
      # Pause Jellyfin only for this 15 MB pair, and ALWAYS restore its prior
      # active state if copy/validation fails (the EXIT trap is the safety net).
      jellyfin_was_active="$(${pkgs.systemd}/bin/systemctl is-active jellyfin 2>/dev/null || true)"
      if test "$jellyfin_was_active" = active; then
        ${pkgs.systemd}/bin/systemctl stop jellyfin
        trap '${pkgs.systemd}/bin/systemctl start jellyfin' EXIT
      fi
      ${pkgs.coreutils}/bin/cp /var/lib/jellyfin/data/kodisyncqueue.db "$STAGE/sqlite/jellyfin/kodisyncqueue.litedb"
      ${pkgs.coreutils}/bin/cp /var/lib/jellyfin/data/kodisyncqueue-log.db "$STAGE/sqlite/jellyfin/kodisyncqueue.litedb-log"
      ${pkgs.gnugrep}/bin/grep -a -q 'This is a LiteDB file' "$STAGE/sqlite/jellyfin/kodisyncqueue.litedb"
      if test "$jellyfin_was_active" = active; then
        ${pkgs.systemd}/bin/systemctl start jellyfin
        trap - EXIT
      fi

      backup_sqlite /var/lib/radarr/.config/Radarr/radarr.db "$STAGE/sqlite/radarr.db"
      backup_sqlite /var/lib/sonarr/.config/NzbDrone/sonarr.db "$STAGE/sqlite/sonarr.db"
      backup_sqlite /var/lib/bazarr/db/bazarr.db "$STAGE/sqlite/bazarr.db"
      backup_sqlite /var/lib/private/jellyseerr/config/db/db.sqlite3 "$STAGE/sqlite/jellyseerr.db"
      backup_sqlite /var/lib/private/prowlarr/prowlarr.db "$STAGE/sqlite/prowlarr.db"

      ${pkgs.sudo}/bin/sudo -u postgres \
        ${config.services.postgresql.package}/bin/pg_dumpall --clean --if-exists \
        > "$STAGE/postgresql/pg_dumpall.sql"
      test -s "$STAGE/postgresql/pg_dumpall.sql"
    '';

    timerConfig = {
      OnCalendar = "03:30";
      Persistent = true; # run a missed window at next boot, don't skip it
      RandomizedDelaySec = "10m";
    };

    # Retention is a PROPOSAL sized against ~53 GB free on the target with a
    # ~9 GB working set; measure `restic stats` after a month and adjust.
    pruneOpts = [
      "--keep-daily 7"
      "--keep-weekly 4"
      "--keep-monthly 3"
    ];

    # `restic-platform-state <cmd>` on the box: same repo, same password,
    # so restores and `snapshots` don't require re-typing either.
    createWrapper = true;
  };
}
