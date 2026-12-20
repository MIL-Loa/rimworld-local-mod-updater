from dataclasses import replace
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import updater_auto as auto
import updater_catalog as cat
import updater_core as core
import updater_tools as tools
from updater_discovery import SourceCandidate
from updater_i18n import tr

REPO = "gitgud.io/example/demo"
ASSET = core.Asset("demo.zip","", "commit:" + "a"*40)
REMOTE = core.Remote(REPO,"master","2026-12-19T10:00:00Z",(ASSET,))
ENTRY = cat.Registration(REPO, "test.mod", "Demo", remote=REMOTE)
ABOUT = b"<ModMetaData><packageId>test.mod</packageId><name>Demo</name></ModMetaData>"


class Tests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base=Path(t.name)
        self.mods=self.base/"steamapps/common/RimWorld/Mods"
        self.mods.mkdir(parents=True)
        self.zip=self.base/"demo.zip"
        with ZipFile(self.zip,"w") as archive:
            archive.writestr("demo/About/About.xml",ABOUT)
            archive.writestr("demo/Defs/Test.xml",b"<Defs/>")
        self.addCleanup(patch.stopall)
        patch.object(core,"ensure_game_closed").start()
        patch.object(cat,"ensure_game_closed").start()
        patch.object(core,"download",side_effect=lambda a,d,p:d.write_bytes(self.zip.read_bytes())).start()
        self.lookup=patch.object(cat,"lookup",return_value=REMOTE).start()

    def install(self,**kw):
        return core.update(str(self.mods),REMOTE,ASSET,expected_package_id="test.mod",**kw)

    def test_scan_preview_and_repair(self):
        self.install(install_new=True)
        mod=cat.scan_local(self.mods)[0]
        self.assertFalse(any(core.integrity(mod.folder)))
        f=mod.folder/"Defs/Test.xml"
        f.unlink()
        custom=mod.folder/"custom.xml"
        custom.write_text("custom")
        self.assertEqual(core.integrity(mod.folder),(["Defs/Test.xml"],[],["custom.xml"]))
        self.assertEqual(self.install(preview=True),(["custom.xml"],[],["Defs/Test.xml"]))
        self.assertTrue(custom.exists())
        _,backup=self.install(force=True)
        self.assertEqual((backup/"custom.xml").read_text(),"custom")
        self.assertEqual(f.read_bytes(),b"<Defs/>")
        self.assertFalse(any(core.integrity(mod.folder)))

    def test_manual_relink_no_overwrite(self):
        self.install(install_new=True,local_zip=self.zip)
        mod=cat.scan_local(self.mods)[0]
        f=mod.folder/"Defs/Test.xml"
        f.write_bytes(b"local")
        self.assertEqual(cat.batch_install(self.mods,[ENTRY],Mock())[0].outcome,tr("건너뜀"))
        self.assertEqual(f.read_bytes(),b"local")
        f.write_bytes(b"<Defs/>")
        self.assertEqual(cat.batch_install(self.mods,[ENTRY],Mock())[0].outcome,tr("최신"))
        self.assertEqual(core.load_marker(mod.folder)["key"],ASSET.key)
        self.assertEqual(tools.backup_stats(str(self.mods),3,30)[0],0)

    def test_disk(self):
        with patch.object(core.shutil,"disk_usage",return_value=Mock(free=5)):
            with self.assertRaises(core.UpdateError):
                self.install(install_new=True)
        self.assertFalse(cat.scan_local(self.mods))

    def test_targeted_install_cannot_hide_duplicate(self):
        duplicate = replace(ENTRY,repo="other/repo")
        results = cat.batch_install(self.mods,[ENTRY],Mock(),all_entries=[ENTRY,duplicate])
        self.assertIsNone(results[0].lookup_ok)
        self.lookup.assert_not_called()

    def test_pin_and_date(self):
        pinned=replace(ENTRY,pinned=True,checked_at="2026-12-11T00:00:00Z")
        path=self.base/"settings.json"
        cat.save_settings(path,str(self.mods),{pinned.key:pinned})
        item=cat.load_settings(path)[1][pinned.key]
        self.assertTrue(item.pinned)
        self.assertEqual(item.checked_at,pinned.checked_at)
        cat.batch_install(self.mods,[item],Mock())
        self.lookup.assert_not_called()

    def test_cancel(self):
        event=Event()
        def fake_download(asset,dst,progress):
            event.set()
            progress("stop")
        with patch.object(core,"download",side_effect=fake_download):
            results=cat.batch_install(self.mods,[ENTRY,replace(ENTRY,package_id="another")],Mock(),cancel=event)
        self.assertEqual([r.outcome for r in results],[tr("취소")])
        self.assertFalse(cat.scan_local(self.mods))

    def test_project_cache_preserves_tip(self):
        project={"id":5,"default_branch":"master"}
        tip={"id":"1"*40,"committed_date":REMOTE.date}
        later=dict(tip,id="2"*40)
        core._projects.clear()
        self.addCleanup(core._projects.clear)
        with patch.object(core,"_api_once",side_effect=[project,{"commit":tip},tip,{"commit":later},later]) as api:
            self.assertNotEqual(core.lookup(ENTRY.url),core.lookup(ENTRY.url))
            self.assertEqual(api.call_count,5)
    def test_retry(self):
        error=core.UpdateError("retry")
        error.__cause__=TimeoutError()
        with patch.object(core,"_api_once",side_effect=[error,{}]) as call,patch.object(core.time,"sleep"):
            self.assertEqual(core.api_json("test"),{})
            self.assertEqual(call.call_count,2)

    def test_retention(self):
        self.install(install_new=True)
        for i in range(4):
            self.install(force=True)
            b=core.list_backups(str(self.mods))[0]
            meta=b.directory/"backup.json"
            data=json.loads(meta.read_bytes())
            data["saved_at"]=(datetime.now(timezone.utc)-timedelta(days=60-i)).isoformat()
            meta.write_text(json.dumps(data))
        self.assertEqual(len(tools.backup_stats(str(self.mods),2,30)[2]),2)
        self.assertEqual(tools.prune(str(self.mods),2,90),0)
        self.assertEqual(tools.prune(str(self.mods),2,30),2)
        self.assertEqual(tools.prune(str(self.mods),0,1),1)
        self.assertEqual(len(core.list_backups(str(self.mods))),1)

    def test_compatibility(self):
        self.install(install_new=True)
        mod=cat.scan_local(self.mods)[0]
        workshop=self.mods.parents[2]/"workshop/content/294100/123/About"
        workshop.mkdir(parents=True)
        (workshop/"About.xml").write_bytes(ABOUT)
        (mod.folder/"About/About.xml").write_bytes(ABOUT.replace(b"</ModMetaData>",b"""<supportedVersions><li>1.6</li></supportedVersions>
             <modDependencies><li><packageId>need.lib</packageId></li></modDependencies>
             <incompatibleWith><li>test.mod</li></incompatibleWith></ModMetaData>"""))
        cases=tools.compatibility(self.mods,"1.7",Mock())
        self.assertEqual(len(cases),4)
        self.assertTrue(any("Workshop" in line for line in cases))

    def test_compare(self):
        self.install(install_new=True)
        local=cat.scan_local(self.mods)[0]
        new=replace(REMOTE,assets=(replace(ASSET,key="commit:"+"b"*40),))
        with patch.object(tools,"api_json",return_value={"commits":[{"title":"test"}],"diffs":[{"new_path":"new.xml","new_file":True}]}):
            self.assertIn("added · new.xml",tools.history(ENTRY,local,new))


class Discovery(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path=Path(t.name)/"cache.json"
        self.mods=[cat.LocalMod(Path("Private"),f"test.m{i}",f"Mod{i}",{"secret":"do not send"}) for i in range(12)]
        self.hit=SourceCandidate(REPO,ENTRY.url,tr("packageId 일치"),30)

    def run_search(self,**kw):
        return auto.discover_all(self.mods,[],Mock(),Event(),self.path,**kw)

    def test_key_not_required_ambiguous_rejected(self):
        with patch.object(auto,"discover_sources",return_value=((self.hit,self.hit),())),patch.object(auto,"suggest") as ask:
            self.assertFalse(self.run_search()[0])
            ask.assert_not_called()
    def test_skip_known_and_deduplicate(self):
        with patch.object(auto,"discover_sources",return_value=((self.hit,),())),patch.object(auto,"suggest") as ask:
            self.assertEqual(len(self.run_search(key="x")[0]),1)
            ask.assert_not_called()
    def test_one_call_cache_and_redaction(self):
        with patch.object(auto,"discover_sources",return_value=((),())),patch.object(auto,"suggest",return_value=(["demo"]*10,50)) as ask:
            self.assertEqual(self.run_search(key="key")[2],50)
            self.assertEqual(len(ask.call_args.args[0]),10)
            self.assertNotIn("Private",str(ask.call_args.args[0]))
            self.mods=self.mods[:10]
            self.run_search(key="key")
            ask.assert_called_once()
        self.assertNotIn("key",self.path.read_text())
        self.assertFalse(auto.safe_field("https://example.com"))
    def test_api_format(self):
        conn=Mock()
        response=conn.getresponse.return_value
        response.status=200
        response.read.return_value=json.dumps({"choices":[{"message":{"content":'{"q":["https://invalid/"]}'}}],"usage":{"total_tokens":83}}).encode()
        with patch.object(auto.api.http.client,"HTTPSConnection",return_value=conn):
            self.assertEqual(auto.suggest([["Title","test.mod"]],"secret",auto.DEFAULT_MODEL),([""],83))
        payload=json.loads(conn.request.call_args.args[2])
        self.assertFalse(payload["store"])
        self.assertLessEqual(payload["max_completion_tokens"],320)
        self.assertNotIn("secret",str(payload))
    def test_alias_must_verify(self):
        self.mods=self.mods[:1]
        def find(mod,*a,**kw):
            return ((self.hit,),()) if mod.name=="Demo" else ((),())
        with patch.object(auto,"discover_sources",side_effect=find),patch.object(auto,"suggest",return_value=(["Demo"],75)):
            results=self.run_search(key="x")
            self.assertEqual(results[0][0].repo,REPO)
            self.assertEqual(results[0][0].package_id,"test.m0")


class IntegrityBoundaries(unittest.TestCase):
    def test_reuse_preview_bytes(self):
        with tempfile.TemporaryDirectory() as t, patch.object(core,"ensure_game_closed"):
            mods=Path(t)/"Mods"
            mods.mkdir()
            def fetch(asset,dst,progress):
                with ZipFile(dst,"w") as z:
                    z.writestr("About/About.xml",ABOUT)
                    z.writestr("Defs/X.xml","<Defs/>")
            snapshot=[]
            def install(**kwargs):
                return core.update(str(mods),REMOTE,ASSET,expected_package_id="test.mod",**kwargs)
            with patch.object(core,"download",side_effect=fetch) as downloader:
                install(install_new=True)
                self.assertFalse(any(install(preview=True,snapshot=snapshot)))
                install(force=True,snapshot=snapshot)
                self.assertTrue(snapshot[0][0].closed)
                self.assertEqual(downloader.call_count,2)

    def test_cannot_register_a_made_up_url(self):
        with tempfile.TemporaryDirectory() as t:
            m=cat.LocalMod(Path("private"),"test.mod","Sample",{})
            fake=SourceCandidate(REPO,ENTRY.url,"unverified",10)
            with patch.object(auto,"discover_sources",return_value=((fake,),())),patch.object(auto,"suggest",return_value=(["Demo"],50)):
                found,*_=auto.discover_all([m],[],Mock(),Event(),Path(t)/"cache",key="xx")
                self.assertEqual(found,[])

    def test_no_model_call_after_cancel(self):
        stop=Event()
        stop.set()
        with tempfile.TemporaryDirectory() as t, patch.object(auto,"suggest") as ask:
            m=cat.LocalMod(Path("private"),"test.mod","Sample",{})
            auto.discover_all([m],[],Mock(),stop,Path(t)/"cache",key="xx")
            ask.assert_not_called()
