import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import smtplib
import requests

from PIL import Image

from report_build import build_verified_reports


class ReportBuildTests(unittest.TestCase):
    def files(self, root):
        names = {kind: root / f'Report 01.12–07.12.2026 {kind}.{ext}'
                 for kind,ext in [('png','png'),('short','html'),('full','html'),
                                  ('short_email','html'),('full_email','html')]}
        Image.new('RGB',(420,900),'white').save(names['png'])
        for kind in ('short','full','short_email','full_email'):
            chart = ('<script>const REPORT = {"meta":{"week_start":"2026-12-01","week_end":"2026-12-07"},'
                     '"commentary":{"headline":"Динамика цен"}};</script>') if kind.endswith('_email') else '<svg></svg>'
            names[kind].write_text(f'<!doctype html><html><body>{kind}{chart}{"x"*1100}</body></html>',encoding='utf-8')
        return names

    def test_truncated_render_is_rebuilt_and_the_full_set_is_returned(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            def render():
                files=self.files(root)
                if build.call_count==1:
                    files['full'].write_text('<html><body>',encoding='utf-8')
                return files
            build=Mock(side_effect=render)
            with patch('report_build.time.sleep'):
                result=build_verified_reports(build,'2026-12-01','2026-12-07')
            self.assertEqual(build.call_count,2)
            self.assertIn('</html>',result['full'].read_text(encoding='utf-8'))

    def test_wrong_week_ends_with_an_error_after_two_attempts(self):
        with tempfile.TemporaryDirectory() as folder:
            build=Mock(return_value=self.files(Path(folder)))
            with patch('report_build.time.sleep'), self.assertRaisesRegex(ValueError,'period'):
                build_verified_reports(build,'2026-12-08','2026-12-14')
            self.assertEqual(build.call_count,2)

    def test_a_valid_set_is_not_regenerated(self):
        with tempfile.TemporaryDirectory() as folder:
            build=Mock(return_value=self.files(Path(folder)))
            build_verified_reports(build,'2026-12-01','2026-12-07')
            build.assert_called_once()

    def test_only_read_requests_reconnect_to_the_delivery_broker(self):
        from runner import Broker
        broker=Broker.__new__(Broker); broker.base='https://example.test'; broker.client=Mock()
        broker.client.headers={'Authorization':'test token'}
        broker.client.post.side_effect=requests.exceptions.ReadTimeout
        original=broker.client
        fresh=Mock(); fresh.post.return_value.json.return_value={'status':'ready'}
        with patch('runner.requests.Session',return_value=fresh) as factory:
            with self.assertRaises(requests.exceptions.ReadTimeout):
                broker.call('report-upload',files={})
            factory.assert_not_called()
            self.assertEqual(broker.call('engine-status',json={}),{'status':'ready'})
            factory.assert_called_once()
        original.close.assert_called_once()
        fresh.post.assert_called_once()

    def test_quality_diagnostics_are_off_in_dry_runs_and_not_retried_on_uncertainty(self):
        from report_build import report_quality
        broker=Mock()
        files={'block_issues':[{'file':'PNG','block':'forecast chart','stage':'render','reason':'bad field'}]}
        report_quality(broker,{'job_id':'x'},'forecast','2026-12-07',files,eligible=False)
        broker.call.assert_not_called()
        broker.call.side_effect=TimeoutError
        report_quality(broker,{'job_id':'x'},'forecast','2026-12-07',files,eligible=True)
        broker.call.assert_called_once_with('report-quality',json={'job_id':'x','mode':'forecast','end':'2026-12-07','issues':files['block_issues']})

    def test_gmail_reconnects_before_sending_but_not_after(self):
        from report_email import authenticated_gmail
        smtp=Mock(); smtp.__enter__=Mock(return_value=smtp); smtp.__exit__=Mock(return_value=False)
        with patch('report_email.gmail_connection',side_effect=[smtplib.SMTPServerDisconnected('gone'),smtp]) as connect:
            with self.assertRaises(smtplib.SMTPServerDisconnected):
                with authenticated_gmail({'sender':'test','app_password':'test'}) as active:
                    self.assertIs(active,smtp)
                    raise smtplib.SMTPServerDisconnected('delivery outcome unknown')
        self.assertEqual(connect.call_count,2)
        smtp.login.assert_called_once()


if __name__=='__main__':
    unittest.main()
