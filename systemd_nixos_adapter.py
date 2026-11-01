#!/usr/bin/env python3
"""Strict scoped systemd/Nix adapter; never performs a whole-system switch.

Config must authorize each system closure explicitly:
{"service":"x.service","readiness_url":"http://...","command_timeout":30,
 "systems":{"/nix/store/...-nixos-system-...":{"unit_path":"/nix/store/.../x.service",
 "package_path":"/nix/store/...-package","nar_hash":"sha256-..."}}}
"""
import json, os, subprocess, sys, urllib.request
state,op,*args=sys.argv[1:]; cfg=json.load(open(state)); service=cfg["service"]; timeout=float(cfg.get("command_timeout",30))
def run(*cmd): return subprocess.run(cmd,check=True,text=True,capture_output=True,timeout=timeout)
def out(*cmd): return run(*cmd).stdout.strip()
def show(prop): return out("systemctl","show",service,"-p",prop,"--value")
def authorized(system,nar=None):
 ent=cfg.get("systems",{}).get(system)
 if not ent or (nar is not None and ent.get("nar_hash")!=nar): raise SystemExit("unauthorized system/NAR pair")
 required={"unit_path","package_path","nar_hash"}
 if set(ent)!=required: raise SystemExit("invalid system authorization")
 for key in ("unit_path","package_path"):
  p=ent[key]
  if not p.startswith("/nix/store/") or not os.path.exists(p): raise SystemExit(f"missing authorized {key}")
 actual=out("nix","path-info","--json",ent["package_path"])
 info=json.loads(actual); row=info.get(ent["package_path"])
 if not row or row.get("narHash")!=ent["nar_hash"]: raise SystemExit("package NAR mismatch")
 return ent
def current():
 fragment=os.path.realpath(show("FragmentPath")); matches=[]
 for system,ent in cfg.get("systems",{}).items():
  if os.path.realpath(ent["unit_path"])==fragment:
   authorized(system,ent["nar_hash"]); matches.append((system,ent))
 if len(matches)!=1: raise SystemExit("running unit is not uniquely authorized")
 system,ent=matches[0]
 return {"active":show("ActiveState")=="active" and show("SubState")=="running","system":system,"service_nar":ent["nar_hash"]}
if op=="inspect": print(json.dumps(current()))
elif op=="stop": run("systemctl","stop",service)
elif op=="activate":
 system,nar=args; ent=authorized(system,nar)
 # Scope mutation to this unit. Whole-system switch-to-configuration is forbidden.
 run("systemctl","link","--force",ent["unit_path"]); run("systemctl","daemon-reload")
 if os.path.realpath(show("FragmentPath"))!=os.path.realpath(ent["unit_path"]): raise SystemExit("unit activation mismatch")
elif op=="start": run("systemctl","start",service)
elif op=="ready":
 expected=args[0]; cur=current()
 if not cur["active"] or cur["service_nar"]!=expected: raise SystemExit("runtime mismatch")
 with urllib.request.urlopen(cfg["readiness_url"],timeout=float(cfg.get("readiness_timeout",10))) as r:
  if r.status!=200: raise SystemExit("not ready")
else: raise SystemExit("unknown operation")
