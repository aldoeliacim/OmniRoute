import importlib.util, io, os, secrets, subprocess, sys, tarfile, tempfile, unittest
from pathlib import Path

BASE=Path(__file__).parent
spec=importlib.util.spec_from_file_location('gate',BASE/'verify-secret-provenance.py')
assert spec is not None and spec.loader is not None
gate=importlib.util.module_from_spec(spec);spec.loader.exec_module(gate)
SCANNER=Path(os.environ.get('GITLEAKS','/home/hal/.local/bin/gitleaks'))
NODE=Path(os.environ.get('PROVENANCE_NODE','/run/current-system/sw/bin/node'))
PARSER=Path(os.environ.get('PROVENANCE_PARSER','/nix/store/90jcg19xa9lg2r0s6cr9098dxgp6hh5q-omniroute-runtime-cf690178-public-manifests/node_modules/@babel/parser/lib/index.js'))

class NativeProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(tempfile.mkdtemp(prefix='native-provenance-',dir=os.environ.get('TMPDIR',str(BASE))))
        self.release=self.root/'release';self.release.mkdir()
        self.original_hash=gate.ARCHIVE_SHA256
    def tearDown(self):
        setattr(gate,'ARCHIVE_SHA256',self.original_hash)
    def archive(self,member,content):
        path=self.root/('archive-'+secrets.token_hex(6)+'.tgz')
        with tarfile.open(path,'w:gz') as tar:
            if member:
                info=tarfile.TarInfo('package/'+member);info.size=len(content)
                tar.addfile(info,io.BytesIO(content))
        setattr(gate,'ARCHIVE_SHA256',gate.sha256(path))
        return path
    def check(self,archive):
        return gate.check(SCANNER,self.release,archive,BASE/'gitleaks-default.toml',BASE/'reviewed-source',NODE,PARSER,BASE/'classify-ast.cjs')
    def test_native_public_match_and_unknown_rejection(self):
        value=secrets.token_hex(32)
        content=('api_key = "'+value+'"\n').encode()
        (self.release/'fixture.py').write_bytes(content)
        result=self.check(self.archive('fixture.py',content))
        self.assertGreater(result['total'],0);self.assertEqual(result['total'],result['public_archive'])
        with self.assertRaises(ValueError):self.check(self.archive('fixture.py',b'unrelated public text'))
        with self.assertRaises(ValueError):self.check(self.archive('unrelated.py',content))
    def test_candidate_cannot_self_authorize_with_allow_comment(self):
        value=secrets.token_hex(32)
        content=('const api_key = "'+value+'"; // gitleaks:allow\n').encode()
        (self.release/'fixture.js').write_bytes(content)
        with self.assertRaisesRegex(ValueError,'unmatched findings'):
            self.check(self.archive(None,b''))
    def test_caller_ignore_file_cannot_hide_candidate_secret(self):
        value=secrets.token_hex(32)
        (self.release/'fixture.js').write_text('const api_key = "'+value+'";\n')
        found=subprocess.run([str(SCANNER),'dir',str(self.release),'--config',str(BASE/'gitleaks-default.toml'),
                              '--no-banner','--report-format=json','--report-path=-'],capture_output=True,check=False)
        import json
        rows=json.loads(found.stdout)
        self.assertEqual(found.returncode,1)
        self.assertEqual(len(rows),1)
        (self.root/'.gitleaksignore').write_text(rows[0]['Fingerprint']+'\n')
        previous=Path.cwd()
        try:
            os.chdir(self.root)
            with self.assertRaisesRegex(ValueError,'unmatched findings'):
                self.check(self.archive(None,b''))
        finally:
            os.chdir(previous)
    def test_internal_link_target_injection_is_scanned(self):
        target=self.release/'targets'/'fixture.js';target.parent.mkdir()
        target.write_text('const api_key = "'+secrets.token_hex(32)+'";\n')
        (self.release/'alias.js').symlink_to('targets/fixture.js')
        (self.release/'alias-directory').symlink_to('targets',target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'unmatched findings'):
            self.check(self.archive(None,b''))
    def test_nonempty_ignore_policy_is_not_admitted(self):
        config=self.root/'gitleaks-default.toml';config.write_bytes((BASE/'gitleaks-default.toml').read_bytes())
        config.with_name('gitleaks-empty.ignore').write_text('hidden:generic-api-key:1\n')
        with self.assertRaisesRegex(ValueError,'untrusted ignore policy'):
            gate.scanner_command(SCANNER,self.release,config)
    def test_same_path_copied_value_is_rejected_by_real_gate(self):
        value=secrets.token_hex(32)
        original=('api_key = "'+value+'"\n').encode()
        (self.release/'fixture.py').write_bytes(original+b'\n'+original)
        with self.assertRaises(ValueError):self.check(self.archive('fixture.py',original))
    def test_redacted_and_incomplete_rows_rejected(self):
        for value in ('REDACTED','',None):
            with self.subTest(value=value),self.assertRaises(ValueError):
                gate.validate_row({'Secret':value},self.release)
    def test_scanner_failure_is_not_treated_as_empty_success(self):
        fake=self.root/'scanner-failure';fake.write_text(f'#!{sys.executable}\nraise SystemExit(2)\n');fake.chmod(0o700)
        archive=self.archive(None,b'')
        with self.assertRaises(ValueError):
            gate.check(fake,self.release,archive,BASE/'gitleaks-default.toml',BASE/'reviewed-source',NODE,PARSER,BASE/'classify-ast.cjs')
    def test_symlink_finding_rejected(self):
        target=self.root/'target.py';target.write_text('synthetic')
        link=self.release/'fixture.py';link.symlink_to(target)
        row={'Secret':'synthetic-value','Match':'synthetic-value','RuleID':'generic-api-key','File':str(link),'StartLine':1,'EndLine':1,'StartColumn':1,'EndColumn':1}
        with self.assertRaises(ValueError):gate.validate_row(row,self.release)
    def test_empty_release(self):
        result=self.check(self.archive(None,b''))
        self.assertEqual(result['total'],0);self.assertEqual(result['unknown'],0)

if __name__=='__main__':unittest.main()
