import importlib.util, json
from pathlib import Path
P=Path(__file__).parents[1]/"scripts/quality/exact_source_lineage.py"
s=importlib.util.spec_from_file_location("lineage",P)
assert s is not None and s.loader is not None
m=importlib.util.module_from_spec(s); s.loader.exec_module(m)

def test_vlq_named_tiny_and_bias():
    sm={"version":3,"sources":["a.ts"],"sourcesContent":["hello"],"names":[],"mappings":"AAAA,CAAC"}
    rows=m.segments(sm); assert m.lookup(rows,0,1)["source_column"]==1

def test_indexed_sections():
    one={"version":3,"sources":["a"],"sourcesContent":["x"],"names":[],"mappings":"AAAA"}
    rows=m.segments({"version":3,"sections":[{"offset":{"line":2,"column":3},"map":one}]})
    assert (rows[0]["generated_line"],rows[0]["generated_column"])==(2,3)

def test_gaps_unmapped_and_off_by_one():
    sm={"version":3,"sources":["a"],"sourcesContent":["x"],"names":[],"mappings":"A,CAAA;;"}
    rows=m.segments(sm); assert m.lookup(rows,0,0) is None; assert m.lookup(rows,1,0) is None
    try: m.byte_col_to_char("x",0); assert False
    except ValueError: pass

def test_unicode_byte_columns_and_split_rejected():
    assert m.byte_col_to_char("éx",3)==1
    try: m.byte_col_to_char("éx",2); assert False
    except ValueError: pass

def test_invalid_and_missing_content():
    for sm in [
      {"version":3,"sources":["a"],"sourcesContent":[],"mappings":"AAAA"},
      {"version":3,"sources":["a"],"sourcesContent":["x"],"mappings":"!"},
      {"version":3,"sections":[{"offset":{"line":0,"column":0},"url":"evil.map"}]},
    ]:
      try: m.segments(sm); assert False
      except ValueError: pass

def test_path_traversal():
    for p in ("../x","/x","a/../../b"):
      try: m.safe_rel(p); assert False
      except ValueError: pass

def test_terminal_map_normalization_only():
    assert m.normalized_js(b"x\n//# sourceMappingURL=x.map\n")==b"x"
    assert m.normalized_js(b"//# sourceMappingURL=x.map\nx")!=b"x"
