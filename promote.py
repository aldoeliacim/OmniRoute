#!/usr/bin/env python3
"""Fail-closed, crash-recoverable receipt/runtime promotion coordinator."""
import argparse, fcntl, hashlib, json, os, signal, stat, subprocess, sys, time
from pathlib import Path

PHASES={"prepared","old-stopped","receipt-staged","new-activated","rollback-needed","committed"}
ACTIVE_CHILD=None
class Interrupted(RuntimeError): pass

def sync_dir(p):
 fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
 try: os.fsync(fd)
 finally: os.close(fd)
def exclusive(path,data,mode=0o600):
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
 with os.fdopen(fd,"wb") as f: f.write(data); f.flush(); os.fsync(f.fileno())
 sync_dir(path.parent)
def replace(path,data,mode=None,uid=None,gid=None):
 st=path.stat(follow_symlinks=False); mode=stat.S_IMODE(st.st_mode) if mode is None else mode
 uid=st.st_uid if uid is None else uid; gid=st.st_gid if gid is None else gid
 tmp=path.parent/(f".{path.name}.promote.{os.getpid()}")
 fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
 try:
  os.fchown(fd,uid,gid); os.write(fd,data); os.fsync(fd)
 finally: os.close(fd)
 os.replace(tmp,path); sync_dir(path.parent)
def phase(tx,p):
 if p not in PHASES: raise RuntimeError("invalid phase")
 path=tx/"phase"; data=(p+"\n").encode()
 if path.exists(): replace(path,data,0o600)
 else: exclusive(path,data,0o600)
def load_json(path):
 with path.open("r") as f: return json.load(f)
def receipt(path):
 d=load_json(path); required={"version","release_nar_hash","source_fenced","integrity_verified","database","encryption_material","encryption_material_sha256"}
 if set(d)!=required or d["version"]!=1 or d["source_fenced"] is not True or d["integrity_verified"] is not True: raise RuntimeError("invalid receipt schema/flags")
 return d
def verify_binding(d,a):
 for key,path in (("database",a.database),("encryption_material",a.encryption_material)):
  s=path.stat(); x=d[key]
  if x!={"device":s.st_dev,"inode":s.st_ino}: raise RuntimeError(key+" identity mismatch")
 if hashlib.sha256(a.encryption_material.read_bytes()).hexdigest()!=d["encryption_material_sha256"]: raise RuntimeError("encryption digest mismatch")
def adapter(a,op,*xs):
 global ACTIVE_CHILD
 try:
  ACTIVE_CHILD=subprocess.Popen([str(a.adapter),str(a.adapter_state),op,*xs],text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  stdout,stderr=ACTIVE_CHILD.communicate(timeout=a.command_timeout); rc=ACTIVE_CHILD.returncode
 except subprocess.TimeoutExpired as e:
  ACTIVE_CHILD.kill(); ACTIVE_CHILD.communicate(); raise RuntimeError(f"adapter {op} timed out") from e
 finally: ACTIVE_CHILD=None
 if rc: raise RuntimeError(f"adapter {op} failed ({rc}): {stderr.strip()}")
 return json.loads(stdout) if stdout else None
def acquire(a):
 p=a.journal_dir/"promotion.lock"; fd=os.open(p,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
 try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError: os.close(fd); raise RuntimeError("promotion/recovery already active")
 os.ftruncate(fd,0); os.write(fd,f"pid={os.getpid()}\n".encode()); os.fsync(fd); return fd
def manifest(a,before):
 return {"version":1,"old_nar":a.old_nar,"new_nar":a.new_nar,"old_system":a.old_system,"new_system":a.new_system,
  "before_sha256":hashlib.sha256(before).hexdigest()}
def new_tx(a,before):
 tx=a.journal_dir/(time.strftime("%Y%m%dT%H%M%SZ",time.gmtime())+f"-{os.getpid()}"); tx.mkdir(mode=0o700); sync_dir(a.journal_dir)
 exclusive(tx/"before-receipt.json",before); exclusive(tx/"manifest.json",json.dumps(manifest(a,before),sort_keys=True).encode()+b"\n"); phase(tx,"prepared"); return tx
def validate_tx(a,tx):
 before=(tx/"before-receipt.json").read_bytes(); m=load_json(tx/"manifest.json")
 if m!=manifest(a,before): raise RuntimeError("journal manifest mismatch")
 d=receipt(tx/"before-receipt.json")
 if d["release_nar_hash"]!=a.old_nar: raise RuntimeError("beforeimage authorization mismatch")
 ph=(tx/"phase").read_text().strip()
 if ph not in PHASES: raise RuntimeError("invalid journal phase")
 return before,ph
def latest_open(a):
 xs=[]
 for p in a.journal_dir.iterdir():
  if p.is_dir() and (p/"phase").is_file():
   try:
    _,ph=validate_tx(a,p)
    if ph!="committed": xs.append(p)
   except Exception: raise RuntimeError(f"invalid recovery transaction: {p.name}")
 if len(xs)!=1: raise RuntimeError(f"expected exactly one open transaction, found {len(xs)}")
 return xs[0]
def assert_stopped(a):
 s=adapter(a,"inspect")
 if s.get("active") is not False: raise RuntimeError("writer stop not proven")
def rollback(a,tx):
 before,_=validate_tx(a,tx); phase(tx,"rollback-needed")
 adapter(a,"stop"); assert_stopped(a) # never mutate receipt/runtime unless writer is proven stopped
 replace(a.receipt,before)
 adapter(a,"activate",a.old_system,a.old_nar); adapter(a,"start"); adapter(a,"ready",a.old_nar)
 s=adapter(a,"inspect")
 if not s.get("active") or s.get("system")!=a.old_system or s.get("service_nar")!=a.old_nar: raise RuntimeError("rollback runtime mismatch")
 phase(tx,"committed")
def promote(a):
 old=a.receipt.read_bytes(); d=receipt(a.receipt); verify_binding(d,a)
 if d["release_nar_hash"]!=a.old_nar: raise RuntimeError("old NAR not explicitly authorized")
 s=adapter(a,"inspect")
 if not s.get("active") or s.get("system")!=a.old_system or s.get("service_nar")!=a.old_nar: raise RuntimeError("live writer baseline mismatch")
 tx=new_tx(a,old)
 try:
  adapter(a,"stop"); assert_stopped(a); phase(tx,"old-stopped")
  d["release_nar_hash"]=a.new_nar; replace(a.receipt,json.dumps(d,sort_keys=True).encode()+b"\n"); phase(tx,"receipt-staged")
  adapter(a,"activate",a.new_system,a.new_nar); phase(tx,"new-activated")
  adapter(a,"start"); adapter(a,"ready",a.new_nar); s=adapter(a,"inspect")
  if not s.get("active") or s.get("system")!=a.new_system or s.get("service_nar")!=a.new_nar: raise RuntimeError("candidate runtime mismatch")
  phase(tx,"committed")
 except BaseException:
  rollback(a,tx); raise

def main():
 p=argparse.ArgumentParser(); P=lambda *x,**k:p.add_argument(*x,**k)
 for x in ("receipt","database","encryption-material","journal-dir","adapter","adapter-state"): P("--"+x,required=True,type=Path)
 for x in ("old-nar","new-nar","old-system","new-system"): P("--"+x,required=True)
 P("--recover",action="store_true"); P("--command-timeout",type=float,default=30.0); a=p.parse_args()
 if a.command_timeout<=0: raise RuntimeError("invalid command timeout")
 a.journal_dir.mkdir(mode=0o700,parents=True,exist_ok=True); lockfd=acquire(a)
 def term(sig,frame):
  global ACTIVE_CHILD
  if ACTIVE_CHILD is not None:
   ACTIVE_CHILD.kill()
  raise Interrupted("termination requested")
 old=signal.signal(signal.SIGTERM,term)
 try:
  if a.recover: rollback(a,latest_open(a))
  else: promote(a)
 finally:
  signal.signal(signal.SIGTERM,old); os.close(lockfd)
if __name__=="__main__":
 try: main()
 except BaseException as e:
  if isinstance(e,KeyboardInterrupt): raise
  print(f"promotion failed: {e}",file=sys.stderr); sys.exit(1)
