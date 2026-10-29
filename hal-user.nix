# Dedicated interactive account for HAL's host operations.
#
# wheel preserves HAL's established passwordless administrative autonomy under
# the host's existing sudo policy. docker is equivalently root-capable and is
# required for the native Firecrawl/leadops workloads. No Aldo credentials or
# SSH authorized keys are inherited; access must be provisioned separately.
_: {
  users.groups.hal.gid = 1002;

  users.users.hal = {
    isNormalUser = true;
    description = "HAL autonomous operations";
    uid = 1002;
    group = "hal";
    extraGroups = [
      "wheel"
      "docker"
    ];
    home = "/home/hal";
    createHome = true;
    homeMode = "0700";
    password = "!";
  };
}
