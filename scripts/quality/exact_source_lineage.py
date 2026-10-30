#!/usr/bin/env python3
"""Fail-closed exact occurrence lineage for gitleaks findings (never emits plaintext)."""
from __future__ import annotations
import argparse, base64, hashlib, hmac, json, os, posixpath, re, stat, tarfile
from bisect import bisect_right
from pathlib import Path, PurePosixPath

B64 = {c:i for i,c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")}

def sha(b: bytes) -> str: return hashlib.sha256(b).hexdigest()
def payload_digest(key: bytes, value: str) -> str: return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()

def vlq(segment: str) -> list[int]:
    out=[]; value=shift=0
    for c in segment:
        if c not in B64: raise ValueError("invalid base64 VLQ character")
        digit=B64[c]; value |= (digit & 31) << shift
        if digit & 32: shift += 5; continue
        out.append(-(value >> 1) if value & 1 else value >> 1); value=shift=0
    if shift: raise ValueError("unterminated base64 VLQ")
    return out

def basic_segments(m: dict, line_off=0, col_off=0):
    if m.get("version") != 3: raise ValueError("source map version is not 3")
    sources=m.get("sources"); contents=m.get("sourcesContent")
    if not isinstance(sources,list) or not isinstance(contents,list) or len(sources)!=len(contents):
        raise ValueError("complete embedded sourcesContent required")
    src=src_line=src_col=name=0; rows=[]
    for li,line in enumerate(m.get("mappings","").split(";")):
        gen=0
        for raw in line.split(",") if line else []:
            v=vlq(raw)
            if len(v) not in (1,4,5): raise ValueError("invalid mapping segment arity")
            gen += v[0]
            rec={"generated_line":line_off+li,"generated_column":gen+(col_off if li==0 else 0),"source":None}
            if len(v)>1:
                src += v[1]; src_line += v[2]; src_col += v[3]
                if not 0 <= src < len(sources) or src_line<0 or src_col<0: raise ValueError("mapping index underflow/overflow")
                rec.update(source=sources[src], source_content=contents[src], source_line=src_line, source_column=src_col)
                if len(v)==5: name += v[4]
            rows.append(rec)
    return rows

def segments(m: dict, line_off=0, col_off=0):
    if "sections" not in m: return basic_segments(m,line_off,col_off)
    if m.get("version") != 3 or not isinstance(m["sections"],list): raise ValueError("invalid indexed map")
    out=[]; previous=(-1,-1)
    for sec in m["sections"]:
        off=sec.get("offset",{}); cur=(off.get("line"),off.get("column"))
        if not all(isinstance(x,int) and x>=0 for x in cur) or cur<=previous: raise ValueError("unordered indexed sections")
        if "map" not in sec or "url" in sec: raise ValueError("embedded indexed section map required")
        out += segments(sec["map"],line_off+cur[0],(col_off+cur[1]) if cur[0]==0 else cur[1]); previous=cur
    return sorted(out,key=lambda x:(x["generated_line"],x["generated_column"]))

def lookup(rows, line0, col0):
    same=[r for r in rows if r["generated_line"]==line0]
    i=bisect_right([r["generated_column"] for r in same],col0)-1
    if i<0 or same[i]["source"] is None: return None
    # Standard greatest-lower-bound bias. Caller must still prove exact occurrence.
    return same[i]

def byte_col_to_char(line: str, one_col: int) -> int:
    if one_col<1: raise ValueError("columns are one-based")
    raw=line.encode(); n=one_col-1
    if n>len(raw): raise ValueError("column beyond line")
    try: return len(raw[:n].decode())
    except UnicodeDecodeError as e: raise ValueError("column splits UTF-8 sequence") from e

def scanner_occurrence(raw: bytes, finding: dict) -> tuple[int,int]:
    """Return zero-based generated line/UTF-8 byte column of Secret inside exact Match span."""
    lines=raw.splitlines(keepends=True); sl=finding["StartLine"]-1; el=finding["EndLine"]-1
    if sl<0 or el>=len(lines) or el<sl: raise ValueError("scanner line range invalid")
    sc=finding["StartColumn"]-1; ec=finding["EndColumn"]
    if sc<0 or sc>len(lines[sl]) or ec<0 or ec>len(lines[el]): raise ValueError("scanner column range invalid")
    start=sum(map(len,lines[:sl]))+sc; end=sum(map(len,lines[:el]))+ec
    match=finding["Match"].encode(); secret=finding["Secret"].encode()
    # Scanner columns are not stable across Unicode/minified multiline records. Bind the payload
    # to the reported line, rule, and exact Match when available, requiring one occurrence.
    line_start=sum(map(len,lines[:sl])); line_hits=[]
    for x in re.finditer(re.escape(secret),lines[sl]): line_hits.append(line_start+x.start())
    if len(line_hits)!=1: raise ValueError("payload occurrence on scanner line is not unique")
    absolute=line_hits[0]
    if match and match not in raw[max(0,absolute-len(match)):absolute+len(secret)+len(match)]:
        raise ValueError("scanner Match is not associated with payload span")
    prefix=raw[:absolute]; line0=prefix.count(b"\n"); col0=len(prefix.rsplit(b"\n",1)[-1])
    return line0,col0

def safe_rel(path: str) -> str:
    path=path.split("-source/",1)[-1]
    p=PurePosixPath(path)
    if p.is_absolute() or ".." in p.parts or not p.parts: raise ValueError("unsafe path")
    return str(p)

def normalized_js(b: bytes) -> bytes:
    # Match the association contract exactly: remove only the final annotation
    # and its own line terminator, retaining the preceding line terminator.
    return re.sub(br'//# sourceMappingURL=[^\r\n]*(?:\r\n|\n)?\Z', b'', b)

def tar_members(path: Path):
    with tarfile.open(path,"r:*") as t:
        seen=set()
        for m in t:
            if not m.isfile(): continue
            n=safe_rel(m.name)
            if n in seen: raise ValueError("duplicate archive member")
            fh=t.extractfile(m)
            if fh is None: raise ValueError("archive member cannot be read")
            seen.add(n); yield n,fh.read()

def main():
    ap=argparse.ArgumentParser();
    for x in ("findings","associations","source","archive","key","output"): ap.add_argument("--"+x,required=True)
    ap.add_argument("--expected-source-nar"); ap.add_argument("--expected-archive-sha256"); ap.add_argument("--expected-next-version",required=True)
    a=ap.parse_args(); out=Path(a.output)
    if out.exists(): raise SystemExit("refusing to overwrite immutable record")
    key=Path(a.key).read_bytes(); findings=json.loads(Path(a.findings).read_text()); assoc=json.loads(Path(a.associations).read_text())
    source=Path(a.source); archive=Path(a.archive)
    archive_bytes=archive.read_bytes(); archive_sha=sha(archive_bytes)
    if a.expected_archive_sha256 and archive_sha!=a.expected_archive_sha256: raise SystemExit("archive hash mismatch")
    package=json.loads((source/"package.json").read_text()); nextver=package.get("dependencies",{}).get("next") or package.get("devDependencies",{}).get("next")
    if nextver != a.expected_next_version: raise SystemExit("pinned Next version mismatch")
    amap={x["path"]:x for x in assoc}; members=dict(tar_members(archive)); records=[]
    stats={"exact":0,"blocked":0,"non_server":0}
    for f in findings:
        rel=safe_rel(f["File"]); rule=f["RuleID"]; secret=f["Secret"]
        if rel not in amap: continue
        aa=amap[rel]; rec={"candidate_path":rel,"rule":rule,"payload_hmac_sha256":payload_digest(key,secret),"status":"blocked"}
        try:
            raw=(source/rel).read_bytes()
            li,byte_ci=scanner_occurrence(raw,f)
            line_bytes=raw.splitlines(keepends=True)[li]
            ci=byte_col_to_char(line_bytes.decode(),byte_ci+1)
            rec["candidate_sha256"]=sha(raw); rec["candidate_line"]=li+1
            if aa["category"] in ("chunks","ssr"):
                buildrel=aa["build_relpath"]; built=source/".build/next/server"/buildrel; sm=Path(str(built)+".map")
                b=built.read_bytes(); mb=sm.read_bytes()
                if sha(b)!=aa["build_js_sha256"] or sha(normalized_js(b))!=aa["normalized_js_sha256"] or sha(mb)!=aa["map_sha256"]: raise ValueError("diagnostic build/map hash mismatch")
                row=lookup(segments(json.loads(mb)),li,ci)
                if not row: raise ValueError("generated span unmapped")
                content=row["source_content"]
                if content is None: raise ValueError("missing embedded content")
                sl=row["source_line"]; sc=row["source_column"] + (ci-row["generated_column"])
                src_lines=content.splitlines(keepends=True)
                if sl>=len(src_lines) or sc<0 or not src_lines[sl][sc:].startswith(secret): raise ValueError("map granularity does not prove exact payload occurrence")
                candidates=[]
                for n,bm in members.items():
                    try: txt=bm.decode()
                    except UnicodeDecodeError: continue
                    if txt==content: candidates.append((n,bm))
                if len(candidates)!=1: raise ValueError("embedded source archive association not unique")
                n,bm=candidates[0]
                rec.update(status="exact",source_map_sha256=sha(mb),source_member=n,source_member_sha256=sha(bm),source_line=sl+1,source_column=sc+1)
                stats["exact"]+=1
            else:
                stats["non_server"]+=1
                n="package/"+rel.removeprefix("dist/") if rel.startswith("dist/") else "package/"+rel
                bm=members.get(n)
                if bm is None or secret.encode() not in bm: raise ValueError("no exact archive member occurrence")
                rec.update(status="exact-non-server",source_member=n,source_member_sha256=sha(bm)); stats["exact"]+=1
        except Exception as e:
            rec["blocker"]=str(e); stats["blocked"]+=1
        records.append(rec)
    doc={"schema":1,"source_root":str(source),"source_nar_expected":a.expected_source_nar,"archive_sha256":archive_sha,"next_version":nextver,"stats":stats,"records":records}
    out.parent.mkdir(parents=True,exist_ok=True); fd=os.open(out,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w") as fh: json.dump(doc,fh,sort_keys=True,separators=(",",":")); fh.write("\n")
    print(json.dumps({"output":str(out),"sha256":sha(out.read_bytes()),"stats":stats},sort_keys=True))
if __name__=="__main__": main()
