from pathlib import Path
from unittest.mock import Mock,patch
import tempfile,zipfile,unittest,runpy,json,time,tkinter as tk,threading,io
import updater_core as c
import updater_catalog as cat
import updater_browser_pages as pages
from dataclasses import replace
from updater_i18n import use_language
from verify_release import verify

App=runpy.run_path(str(Path(__file__).resolve().parents[1]/'updater.pyw'))['UpdaterApp']
ns=App.__init__.__globals__
TALOS='gitgud.io/Talos/sizedapparel-realistic-body'
OLD='bebbd56fe32f4ea15330c08173b9685653d14be8'
NEW='58e2ce8d7488523357c20103f133443f56297410'
OLD_COMMIT={'id':OLD,'committed_date':'2026-09-13T20:19:53+08:00'}
NEW_COMMIT={'id':NEW,'committed_date':'2026-12-19T14:03:40+08:00'}
PROJECT={'id':43440,'default_branch':'master','path_with_namespace':TALOS.split('/',1)[1]}

def read_remote(branch=NEW_COMMIT,tip=NEW_COMMIT,history=NEW_COMMIT):
    with patch.object(c,'api_json',side_effect=[PROJECT,{'commit':branch},tip,[history]]) as api:
        value=c.lookup('https://'+TALOS)
        assert api.call_args_list[1].args[0].endswith('/branches/master')
        assert api.call_args_list[2].args[0].endswith('/commits/master?stats=false')
        return value

class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
    def test_verified_id(self):
        for a,b in ((OLD_COMMIT,NEW_COMMIT),(NEW_COMMIT,OLD_COMMIT),(NEW_COMMIT,NEW_COMMIT)):
            r=read_remote(a,b)
            self.assertEqual(r.assets[0].key,'commit:'+NEW)
            self.assertTrue(r.assets[0].url.endswith('archive.zip?sha='+NEW))
            self.assertIn(NEW[:8],r.label)
            self.assertEqual(r.date,NEW_COMMIT['committed_date'])
    def test_conflict(self):
        with self.assertRaises(c.UpdateError):
            read_remote(OLD_COMMIT,NEW_COMMIT,{'id':'c'*40})
    def test_bad_respond(self):
        with self.assertRaises(c.UpdateError):
            read_remote(NEW_COMMIT,{'id':'58e2ce8d'})
    def test_cache_headers(self):
        opener=Mock()
        opener.open.return_value=io.BytesIO(b'{}')
        with patch.object(c.urllib.request,'build_opener',return_value=opener):
            c.api_json('test',host='gitgud.io')
        self.assertEqual(opener.open.call_args.args[0].get_header("Cache-control"),'no-cache')
    def test_error_never_green(self):
        app=App.__new__(App)
        entry=cat.Registration(TALOS,'m',remote=read_remote())
        installed=[cat.LocalMod(self.path,'m','mod',{'repo':TALOS,'key':'commit:'+NEW})]
        app.pending_heads=set()
        app.lookup_errors={entry.key}
        self.assertEqual(app.registry_status(entry,installed,True),'최신 여부 확인 불가')
        app.lookup_errors.clear()
        self.assertEqual(app.registry_status(entry,installed,True),'최신 배포 설치됨')
        token=threading.Event()
        token.set()
        self.assertFalse(app.accept_head(token,(entry.key,None)))
    def test_integrity(self):
        import hashlib
        names=['updater.pyw','updater_core.py','verify_release.py','Run-Updater.cmd']
        for f in names:(self.path/f).write_bytes(b'ok')
        m=self.path/'SHA256SUMS.txt'
        m.write_text(''.join(hashlib.sha256(b'ok').hexdigest()+'  '+f+'\n' for f in names))
        verify(self.path)
        extra=self.path/'bad.dll'
        extra.write_bytes(b'bad')
        with self.assertRaises(ValueError): verify(self.path)
        extra.unlink()
        (self.path/'updater_core.py').write_bytes(b'altered')
        with self.assertRaises(ValueError): verify(self.path)
    def test_page_scope(self):
        self.assertTrue(pages.accepted_page('account','','https://www.loverslab.com/settings/'))
        self.assertFalse(pages.accepted_page('account','','https://bad.example/settings/'))
        self.assertFalse(pages.accepted_page('metadata','loverslab.com/files/file/12','https://www.loverslab.com/files/file/13/'))
        self.assertFalse(pages.accepted_page('community','arca.live/b/abc/123','https://arca.live/b/abc/124'))
    def test_existing_browser_account(self):
        b=Mock()
        b.call.return_value={}
        b.evaluate.return_value={'state':'member','name':'display'}
        with patch.object(pages,'blank_page',return_value='tab'),patch.object(pages.time,'sleep'):
            self.assertEqual(pages.read_page(b,'https://www.loverslab.com/settings/','','account'),('member','display'))
    def test_batch(self):
        entry=cat.Registration(TALOS,'m',remote=read_remote(OLD_COMMIT,OLD_COMMIT))
        local=cat.LocalMod(self.path,'m','mod',{'repo':TALOS,'key':'commit:'+OLD})
        r=read_remote()
        with patch.object(cat,'lookup',return_value=r),patch.object(cat,'update',return_value=('m',self.path)) as install:
            result=cat.batch_install_entry(self.path,entry,[local],1,Mock())
            self.assertEqual(result.outcome,'업데이트')
            self.assertEqual(install.call_args.args[2].key,'commit:'+NEW)
