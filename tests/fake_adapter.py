#!/usr/bin/env python3
import json, os, sys, time
p=sys.argv[1]; op=sys.argv[2]; args=sys.argv[3:]
s=json.load(open(p))
def save():
 t=p+f".next.{os.getpid()}"; fd=os.open(t,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
 with os.fdopen(fd,"w") as f: json.dump(s,f); f.flush(); os.fsync(f.fileno())
 os.replace(t,p)
def pause(tag):
 if s.get("pause")==tag:
  marker=p+".paused"; open(marker,"w").write(tag); time.sleep(60)
if op=="inspect": print(json.dumps(s)); sys.exit(0)
pause("before_"+op)
if s.get("fail")==op:
 s["fail"]=""; save(); sys.exit(42)
if op=="stop": s["active"]=False; s["stops"]+=1
elif op=="activate": s["system"]=args[0]; s["service_nar"]=args[1]
elif op=="start": s["active"]=True; s["starts"]+=1
elif op=="ready":
 if not s["active"] or s["service_nar"]!=args[0]: sys.exit(43)
else: sys.exit(64)
save(); pause("after_"+op)
