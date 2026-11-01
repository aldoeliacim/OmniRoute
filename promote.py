#!/usr/bin/env python3
"""Crash-aware, fail-closed receipt/system promotion coordinator.

The adapter is the sole platform boundary. No production bypass exists: all validation,
durable journaling, sequencing, rollback and recovery are shared by every adapter.
"""
import argparse, hashlib, json, os, stat, subprocess, sys, time
from pathlib import Path

PHASES={"prepared","old-stopped","receipt-staged","new-activated","committed","rollback-needed"}

def sync_dir(p):
 fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
 try: os.fsync(fd)
 finally: os.close(fd)
def exclusive(path,data,mode=0o600):
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
 with os.fdopen(fd,"wb") as f: f.write(data); f.flush(); os.fsync(f.fileno())
 sync_dir(path.parent)
def replace(path,data,mode=None):
 tmp=path.parent/("."+path.name+f".promote.{os.getpid()}")
 exclusive(tmp,data,mode or stat.S_IMODE(path.stat().st_mode))
 os.replace(tmp,path); sync_dir(path.parent)
def phase(tx,p):
 if p not in PHASES: raise RuntimeError("invalid phase")
 replace(tx/"phase",(p+"\n").encode(),0o600)
def receipt(path):
 d=json.loads(path.read_text()); required={"version","release_nar_hash","source_fenced","integrity_verified","database","encryption_material","encryption_material_sha256"}
 if set(d)!=required or d["version"]!=1 or d["source_fenced"] is not True or d["integrity_verified"] is not True: raise RuntimeError("invalid receipt schema/flags")
 return d
def verify_binding(d,a):
 for key,path in (("database",a.database),("encryption_material",a.encryption_material)):
  s=path.stat(); x=d[key]
  if x!={"device":s.st_dev,"inode":s.st_ino}: raise RuntimeError(key+" identity mismatch")
 if hashlib.sha256(a.encryption_material.read_bytes()).hexdigest()!=d["encryption_material_sha256"]: raise RuntimeError("encryption digest mismatch")
def adapter(a,op,*xs):
 p=subprocess.run([a.adapter,str(a.adapter_state),op,*xs],text=True,capture_output=True)
 if p.returncode: raise RuntimeError(f"adapter {op} failed ({p.returncode})")
 return json.loads(p.stdout) if p.stdout else None
def crash(a,where):
 if a.crash_at==where: os._exit(137)
def lock(a):
 p=a.journal_dir/"promotion.lock"
 try: p.mkdir()
 except FileExistsError: raise RuntimeError("promotion lock exists; inspect/recover")
 exclusive(p/"owner",f"pid={os.getpid()}\n".encode())
 return p
def new_tx(a,old):
 tx=a.journal_dir/(time.strftime("%Y%m%dT%H%M%SZ",time.gmtime())+f"-{os.getpid()}"); tx.mkdir(mode=0o700); sync_dir(a.journal_dir)
 exclusive(tx/"before-receipt.json",old)
 exclusive(tx/"manifest.json",json.dumps({"old_nar":a.old_nar,"new_nar":a.new_nar,"old_system":a.old_system,"new_system":a.new_system},sort_keys=True).encode()+b"\n")
 phase(tx,"prepared"); return tx
def latest_open(a):
 xs=[]
 for p in a.journal_dir.iterdir():
  if p.is_dir() and p.name!="promotion.lock" and (p/"phase").exists(): xs.append(p)
 if not xs: raise RuntimeError("no recovery transaction")
 tx=sorted(xs)[-1]; ph=(tx/"phase").read_text().strip()
 if ph not in PHASES or ph=="committed": raise RuntimeError("no valid open transaction")
 return tx
def rollback(a,tx):
 phase(tx,"rollback-needed")
 before=(tx/"before-receipt.json").read_bytes(); d=receipt(tx/"before-receipt.json")
 if d["release_nar_hash"]!=a.old_nar: raise RuntimeError("beforeimage authorization mismatch")
 try: adapter(a,"stop")
 except RuntimeError: pass
 replace(a.receipt,before)
 adapter(a,"activate",a.old_system,a.old_nar)
 adapter(a,"start"); adapter(a,"ready",a.old_nar)
 if adapter(a,"inspect")["service_nar"]!=a.old_nar: raise RuntimeError("rollback runtime mismatch")
 phase(tx,"committed")
def promote(a):
 old=a.receipt.read_bytes(); d=receipt(a.receipt); verify_binding(d,a)
 if d["release_nar_hash"]!=a.old_nar: raise RuntimeError("old NAR not explicitly authorized")
 s=adapter(a,"inspect")
 if not s["active"] or s["system"]!=a.old_system or s["service_nar"]!=a.old_nar: raise RuntimeError("live writer baseline mismatch")
 tx=new_tx(a,old)
 try:
  adapter(a,"stop"); phase(tx,"old-stopped"); crash(a,"after_stop")
  d["release_nar_hash"]=a.new_nar
  if adapter(a,"inspect").get("fail")=="stage": raise RuntimeError("injected stage failure")
  replace(a.receipt,json.dumps(d,sort_keys=True).encode()+b"\n"); phase(tx,"receipt-staged"); crash(a,"after_receipt")
  adapter(a,"activate",a.new_system,a.new_nar); phase(tx,"new-activated"); crash(a,"after_activate")
  adapter(a,"start"); adapter(a,"ready",a.new_nar)
  s=adapter(a,"inspect")
  if not s["active"] or s["system"]!=a.new_system or s["service_nar"]!=a.new_nar: raise RuntimeError("candidate runtime mismatch")
  phase(tx,"committed")
 except BaseException:
  rollback(a,tx); raise

def main():
 p=argparse.ArgumentParser(); P=lambda *x,**k:p.add_argument(*x,**k)
 for x in ("receipt","database","encryption-material","journal-dir","adapter","adapter-state"): P("--"+x,required=True,type=Path)
 for x in ("old-nar","new-nar","old-system","new-system"): P("--"+x,required=True)
 P("--recover",action="store_true"); P("--crash-at",choices=("after_stop","after_receipt","after_activate")); a=p.parse_args()
 a.journal_dir.mkdir(mode=0o700,parents=True,exist_ok=True)
 if a.recover:
  if not (a.journal_dir/"promotion.lock").is_dir(): raise RuntimeError("recovery lock missing")
  rollback(a,latest_open(a))
 else:
  lock(a); promote(a)
if __name__=="__main__":
 try: main()
 except Exception as e: print(f"promotion failed: {e}",file=sys.stderr); sys.exit(1)
