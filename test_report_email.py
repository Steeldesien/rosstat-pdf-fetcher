import tempfile
import unittest
import json
import base64
from pathlib import Path
from unittest.mock import Mock, patch

from report_email import message, send_report

PNG = bytes.fromhex(
    '89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c02'
    '0000000b4944415478da6364f80f00010501012718e3660000000049454e44ae426082'
)
SHORT = b'<!doctype html><html><body>short</body></html>'
FULL = b'<!doctype html><html><body>full</body></html>'


class ReportEmailTests(unittest.TestCase):
    def test_one_time_note_is_the_second_attachment(self):
        pdf=b'%PDF-1.7\n%%EOF\n'
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'full.html'
            path.write_bytes(FULL)
            mail=message('sender@example.com',['one@example.com'],'actual',
                         {'start':'2026-12-22','end':'2026-12-28'},{'full_email':path},
                         model_note={'name':'monthly.pdf','content':base64.b64encode(pdf).decode('ascii')})
        self.assertEqual([(part.get_filename(),part.get_payload(decode=True)) for part in mail.iter_attachments()],
                         [('full.html',FULL),('monthly.pdf',pdf)])

    def test_forecast_subject_body_and_exact_attachments(self):
        with tempfile.TemporaryDirectory() as folder:
            files = {}
            for kind,filename,content in [('png','summary.png',PNG),('short_email','short.html',SHORT),
                                          ('full','full-static.html',FULL),('full_email','full.html',FULL)]:
                path = Path(folder) / filename
                path.write_bytes(content)
                files[kind] = path
            mail = message('sender@example.com', ['one@example.com', 'two@example.com'], 'forecast',
                           {'start':'2026-11-10','end':'2026-11-16','asof':'2026-11-09','point':0.147,'lo80':0.043,'hi80':0.232}, files)
            self.assertEqual(mail['Subject'], 'Недельная инфляция • предварительный прогноз за 10–16 ноября 2026')
            self.assertIn('+0,15%', mail.get_body().get_content())
            self.assertIn('09.11.2026', mail.get_body().get_content())
            self.assertIsNone(mail['Bcc'])
            self.assertIsNone(mail['Cc'])
            self.assertEqual([address.addr_spec for address in mail['To'].addresses], ['one@example.com', 'two@example.com'])
            self.assertEqual([(p.get_filename(),p.get_content_type(),p.get_payload(decode=True)) for p in mail.iter_attachments()],
                             [('full.html','text/html',FULL)])
            self.assertIn('полный отчёт', mail.get_body().get_content())

    def test_rejects_non_html_attachment(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'full.html'
            path.write_bytes(PNG)
            with self.assertRaisesRegex(ValueError, 'Invalid full HTML attachment'):
                message('sender@example.com', ['one@example.com'], 'actual',
                        {'start':'2026-11-10','end':'2026-11-16'}, {'full':path})

    def test_manual_and_dry_runs_do_not_load_files_or_send(self):
        broker=Mock();files=Mock(side_effect=AssertionError('Attempt to render test email'))
        with patch.dict('os.environ',{'REPORT_EMAIL_SMTP':'configured'}):
            send_report(broker,{},'forecast',{},files,eligible=False)
            send_report(broker,{},'actual',{},files,eligible=False)
        broker.call.assert_not_called();files.assert_not_called()

    def test_scheduled_email_uses_private_recipients_and_reserves_before_sending(self):
        broker=Mock();broker.call.side_effect=[{'status':'ready'},{'status':'reserved'},{'status':'accepted'}]
        recipients=['two@example.com','one@example.com'];sender='sender@gmail.com'
        settings=json.dumps({'sender':sender,'recipients':['legacy@example.com'],'app_password':'fixture'})
        env={'REPORT_EMAIL_SMTP':settings,'REPORT_EMAIL_RECIPIENTS':json.dumps(recipients)}
        with tempfile.TemporaryDirectory() as folder,patch.dict('os.environ',env),patch('report_email.smtplib.SMTP_SSL') as connection:
            paths={kind:Path(folder)/filename for kind,filename in [('png','summary.png'),('short','short.html'),('full','full.html')]}
            for kind, path in paths.items():
                path.write_bytes({'png':PNG,'short':SHORT,'full':FULL}[kind])
            smtp=connection.return_value.__enter__.return_value
            def accept(mail,**kwargs):
                self.assertEqual([call.args[0] for call in broker.call.call_args_list],['email-status','email-reserve'])
                self.assertEqual(kwargs['to_addrs'],recipients)
                self.assertEqual(mail['Subject'],'Недельная инфляция • фактический выпуск за 27 октября — 2 ноября 2026')
                self.assertIn('Росстата',mail.get_body().get_content())
                self.assertEqual([address.addr_spec for address in mail['To'].addresses],recipients)
                self.assertEqual([part.get_filename() for part in mail.iter_attachments()],['full.html'])
                self.assertNotIn('legacy@example.com',str(mail))
                return {}
            smtp.send_message.side_effect=accept
            send_report(broker,{'job_id':'opaque'},'actual',{'start':'2026-10-27','end':'2026-11-02'},lambda:paths,eligible=True)
            smtp.send_message.assert_called_once()
            self.assertEqual(broker.call.call_args.kwargs['json']['status'],'accepted')

    def test_missing_production_recipient_secret_never_uses_old_addresses(self):
        broker = Mock()
        env = {
            'REPORT_EMAIL_SMTP': json.dumps({'recipients': ['legacy@example.com']}),
            'REPORT_EMAIL_RECIPIENTS': '',
        }
        with patch.dict('os.environ', env), patch('report_email.gmail_connection') as connection:
            send_report(broker, {}, 'actual', {}, Mock(), eligible=True)
        broker.call.assert_not_called()
        connection.assert_not_called()

    def test_missing_full_html_never_sends_other_attachments(self):
        broker=Mock();broker.call.return_value={'status':'ready'}
        env={'REPORT_EMAIL_SMTP':json.dumps({'sender':'sender@example.com'}),
             'REPORT_EMAIL_RECIPIENTS':json.dumps(['recipient@example.com'])}
        with patch.dict('os.environ',env),patch('report_email.gmail_connection') as connection:
            send_report(broker,{},'actual',{},lambda:{'png':Path('summary.png'),'short_email':Path('short.html')},eligible=True)
        connection.assert_not_called()
        self.assertEqual([call.args[0] for call in broker.call.call_args_list],['email-status'])
