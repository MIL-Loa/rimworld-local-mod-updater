import tempfile, unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch
import updater_browser_pages as pages
import updater_loverslab_browser as browser
from updater_i18n import use_language

class AccountStatusTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base=Path(t.name)/'LoversLab'
        (self.base/'Edge'/'Default').mkdir(parents=True)
        self.browsers=[('Edge',Path('edge.exe')),('Chrome',Path('chrome.exe'))]
        self.addCleanup(use_language,'ko')
        use_language('ko')

    def read(self, results, visible=False):
        b=Mock()
        states=iter(results)
        b.evaluate.side_effect=lambda *_: next(states,results[-1])
        clock=[0.0]
        def wait(sec):clock[0]+=sec
        with patch.object(pages.time,'monotonic',side_effect=lambda:clock[0]),patch.object(pages.time,'sleep',side_effect=wait):
            return pages.read_account(b,'session',visible)

    def test_wait_for_late_header(self):
        self.assertEqual(self.read([None,{'state':'loading'},{'state':'unknown'},{'state':'member','name':'  test  '}]),('member','test'))
    def test_guest_then_member(self):
        self.assertEqual(self.read([{'state':'guest'}]*2+[{'state':'member','name':'테스트'}]),('member','테스트'))
    def test_empty_page_not_logged_in(self):
        self.assertEqual(self.read([None,{'state':'unknown'}]),('unknown',''))
    def test_login_page(self):
        self.assertEqual(self.read([{'state':'guest'}]),('guest',''))
    def test_verification(self):
        self.assertEqual(self.read([{'state':'verification'}]),('verification',''))
        self.assertEqual(self.read([{'state':'verification'}]*7+[{'state':'member','name':'ok'}],True),('member','ok'))
        self.assertEqual(self.read([{'state':'verification'}],True),('verification',''))
    def test_visible_status_same_profile(self):
        seen=[]
        @contextmanager
        def context(exe,profile,visible):
            seen.append((exe,profile,visible))
            yield Mock()
        with patch.object(pages,'account_folder',return_value=self.base),patch.object(browser,'installed_browsers',return_value=self.browsers),patch.object(pages,'account_browser',context),patch.object(pages,'read_page',side_effect=[('unknown',''),('member','')]):
            self.assertEqual(pages.loverslab_account_status(Mock()),'로그인됨 · 계정명 미표시')
            self.assertEqual(seen,[(Path('edge.exe'),self.base/'Edge',False),(Path('edge.exe'),self.base/'Edge',True)])
    def test_login_and_status_consistency(self):
        (self.base/'Chrome'/'Default').mkdir(parents=True)
        (self.base/'last-browser-profile').write_text('Chrome')
        with patch.object(pages,'account_folder',return_value=self.base),patch.object(browser,'installed_browsers',return_value=self.browsers),patch.object(pages.subprocess,'run',return_value=Mock(returncode=0)) as run:
            pages.connect_loverslab_account(Mock())
            args=run.call_args.args[0]
            self.assertIn('--profile-directory=Default',args)
            self.assertIn('--user-data-dir='+str(self.base/'Chrome'),args)
            self.assertFalse(any('debugging' in arg for arg in args))
            self.assertEqual(pages.profile_for(self.base),browser.dedicated_profiles(self.base)[0][1:])
            self.assertEqual(pages.profile_for(self.base)[1],self.base/'Chrome')
    def test_missing_profile(self):
        with patch.object(pages,'account_folder',return_value=self.base/'empty'),patch.object(browser,'installed_browsers',return_value=self.browsers),patch.object(pages,'account_browser') as launch:
            self.assertEqual(pages.loverslab_account_status(),'로그인 필요')
            launch.assert_not_called()
    def test_messaging(self):
        for lang in ('en','ko'):
            use_language(lang)
            for state,name in [('guest',''),('verification',''),('member','Test'),('member',''),('unknown','')]:
                with patch.object(pages,'browser_page',return_value=(state,name)):
                    label=pages.loverslab_account_status()
                    if lang=='en': self.assertNotRegex(label, "[가-힣]")
                    self.assertEqual(label.startswith('로그인됨' if lang=='ko' else 'Signed in'),state=='member')
    def test_redirect(self):
        self.assertTrue(pages.accepted_page('account','','https://www.loverslab.com/settings/account/'))
        self.assertFalse(pages.accepted_page('account','','https://www.loverslab.com.evil.invalid/settings/'))
        self.assertFalse(pages.accepted_page('account','','https://www.loverslab.com/files/'))
