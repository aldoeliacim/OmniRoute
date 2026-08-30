# Disk layout for huitecoya — declarative, reproducible.
#
# Both halves of the Intel P4608 (one AIC, bifurcated x4x4 in PCIE1).
# by-id paths, NOT /dev/nvmeXn1: enumeration already shifted once this rebuild
# when the AIC was added and pushed the old boot disk from nvme0 to nvme2.
{
  disko.devices = {
    disk = {
      p4608a = {
        type = "disk";
        device = "/dev/disk/by-id/nvme-7335943:ICDPC5ED2ORA6.4T_PHLE809200F86P4BGN-1";
        content = {
          type = "gpt";
          partitions = {
            ESP = {
              size = "1G";
              type = "EF00";
              content = {
                type = "filesystem";
                format = "vfat";
                mountpoint = "/boot";
                mountOptions = [ "umask=0077" ];
              };
            };
            zfs = {
              size = "100%";
              content = {
                type = "zfs";
                pool = "rpool";
              };
            };
          };
        };
      };

      p4608b = {
        type = "disk";
        device = "/dev/disk/by-id/nvme-7335943:ICDPC5ED2ORA6.4T_PHLE809200F86P4BGN-2";
        content = {
          type = "gpt";
          partitions = {
            # Mirrored ESP: a boot partition on only one half means losing that
            # half leaves an unbootable machine even though the ZFS mirror is
            # intact. Synced by a systemd unit in configuration.nix.
            ESP = {
              size = "1G";
              type = "EF00";
              content = {
                type = "filesystem";
                format = "vfat";
                mountpoint = "/boot-fallback";
                mountOptions = [ "umask=0077" ];
              };
            };
            zfs = {
              size = "100%";
              content = {
                type = "zfs";
                pool = "rpool";
              };
            };
          };
        };
      };
    };

    zpool.rpool = {
      type = "zpool";
      mode = "mirror";
      options = {
        ashift = "12"; # 4K — both halves reformatted to lbaf=1
        autotrim = "on"; # NVMe
      };
      rootFsOptions = {
        compression = "zstd";
        atime = "off";
        xattr = "sa";
        acltype = "posixacl";
        "com.sun:auto-snapshot" = "false";
      };
      mountpoint = "/";

      datasets = {
        # Incus gets its OWN dataset and nothing above it. Upstream is explicit
        # that Incus will delete datasets it believes it owns — never hand it a
        # pool root, and never point it at chill/cloud/scratch.
        incus = {
          type = "zfs_fs";
          options.mountpoint = "none";
        };

        nix = {
          type = "zfs_fs";
          mountpoint = "/nix";
          options = {
            atime = "off";
            # The Nix store is write-once, read-many; sync writes buy nothing
            # and cost a lot during builds. Safe: a crash loses store paths that
            # simply get rebuilt, never live data.
            sync = "disabled";
          };
        };

        var = {
          type = "zfs_fs";
          mountpoint = "/var";
          options."com.sun:auto-snapshot" = "true";
        };

        home = {
          type = "zfs_fs";
          mountpoint = "/home";
          options."com.sun:auto-snapshot" = "true";
        };
      };
    };
  };
}
