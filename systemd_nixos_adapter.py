#!/usr/bin/env python3
"""Production adapter for promote.py. Must run as root after independent review.
State file JSON names the service and readiness URL; it contains no credentials.
"""
import json, subprocess, sys, urllib.request
state,op,*args=sys.argv[1:]
cfg=json.load(open(state))
service=cfg["service"]
def run(*cmd): subprocess.run(cmd,check=True)
def show(prop): return subprocess.check_output(["systemctl","show",service,"-p",prop,"--value"],text=True).strip()
if op=="inspect":
 execstart=show("ExecStart")
 nar=cfg["old_nar"] if cfg["old_package_path"] in execstart else cfg["new_nar"] if cfg["new_package_path"] in execstart else "unknown"
 print(json.dumps({"active":show("ActiveState")=="active" and show("SubState")=="running","system":subprocess.check_output(["readlink","-f","/run/current-system"],text=True).strip(),"service_nar":nar}))
elif op=="stop": run("systemctl","stop",service)
elif op=="activate":
 system,nar=args
 if nar not in (cfg["old_nar"],cfg["new_nar"]): raise SystemExit("unauthorized NAR")
 run(system+"/bin/switch-to-configuration","switch")
elif op=="start": run("systemctl","start",service)
elif op=="ready":
 if args[0] not in (cfg["old_nar"],cfg["new_nar"]): raise SystemExit("unauthorized NAR")
 with urllib.request.urlopen(cfg["readiness_url"],timeout=cfg.get("readiness_timeout",10)) as r:
  if r.status != 200: raise SystemExit("not ready")
else: raise SystemExit("unknown operation")
