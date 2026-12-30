"""Send the full weekly HTML report through a privately configured SMTP account."""
import base64
import json
import os
import smtplib
import ssl
from contextlib import contextmanager
from datetime import date
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

MONTHS = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря')


def gmail_connection():
    """Try the alternate transport only before any authentication or delivery."""
    context=ssl.create_default_context()
    hostname='smtp.gmail.com'
    try:
        smtp=smtplib.SMTP_SSL(hostname,465,timeout=15,context=context)
        smtp.port=465
        return smtp
    except (OSError,smtplib.SMTPServerDisconnected):
        smtp=smtplib.SMTP(hostname,587,timeout=15)
        try:
            smtp.starttls(context=context)
        except Exception:
            smtp.close()
            raise
        smtp.port=587
        return smtp


@contextmanager
def authenticated_gmail(config):
    """Reconnect only while establishing the session, before reserving a send."""
    for attempt in (1,2):
        smtp=None
        try:
            smtp=gmail_connection()
            smtp.login(config['sender'],config['app_password'])
        except (OSError,smtplib.SMTPServerDisconnected,smtplib.SMTPResponseException) as error:
            if smtp is not None:smtp.close()
            if (attempt==2 or isinstance(error,ssl.SSLCertVerificationError)
                    or isinstance(error,smtplib.SMTPResponseException) and not 400<=error.smtp_code<500):
                raise
            print('Gmail connection interrupted before delivery; reconnecting once',flush=True)
        else:
            with smtp as connected:
                yield connected
            return


def period(start, end):
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if first > last:
        raise ValueError('Invalid reporting period')
    if first.year == last.year and first.month == last.month:
        return f'{first.day}–{last.day} {MONTHS[last.month-1]} {last.year}'
    if first.year == last.year:
        return f'{first.day} {MONTHS[first.month-1]} — {last.day} {MONTHS[last.month-1]} {last.year}'
    return f'{first:%d.%m.%Y} — {last:%d.%m.%Y}'


def message(sender, recipients, mode, data, files, *, model_note=None):
    if not recipients:
        raise ValueError('No report email recipients configured')
    span = period(data['start'], data['end'])
    if mode == 'forecast':
        fmt = lambda value: f'{float(value):+.2f}%'.replace('.', ',')
        subject = f'Недельная инфляция • предварительный прогноз за {span}'
        asof = date.fromisoformat(data['asof'])
        body = (f'Направляем предварительный прогноз недельной инфляции за {span}.\n\n'
                f'Ожидаемый прирост цен — {fmt(data["point"])}. '
                f'Прогнозный интервал 80% — от {fmt(data["lo80"])} до {fmt(data["hi80"])}. '
                f'Расчёт выполнен по данным на {asof:%d.%m.%Y}.')
    elif mode == 'actual':
        subject = f'Недельная инфляция • фактический выпуск за {span}'
        body = f'Направляем отчёт по недельной инфляции за {span} на основе опубликованных данных Росстата.'
    else:
        raise ValueError('Invalid report email mode')
    mail = EmailMessage()
    mail['From'] = sender
    mail['To'] = ', '.join(recipients)
    mail['Date'] = formatdate(localtime=False)
    mail['Message-ID'] = make_msgid(domain=sender.rsplit('@', 1)[-1])
    mail['Subject'] = subject
    attachments = 'Во вложении полный отчёт в HTML. Скачайте его и откройте в браузере.'
    if model_note:
        attachments += ' Также прилагаем описание расчёта месячной инфляции в PDF.'
    mail.set_content('Коллеги, добрый день!\n\n' + body + '\n\n' + attachments + '\n\nАвтоматическая рассылка по недельной инфляции.')
    path = files['full_email'] if 'full_email' in files else files['full']
    content = path.read_bytes()
    header = content[:128].removeprefix(b'\xef\xbb\xbf').lstrip().lower()
    if path.suffix.lower() != '.html' or not header.startswith((b'<!doctype html',b'<html')):
        raise ValueError('Invalid full HTML attachment')
    mail.add_attachment(content, maintype='text', subtype='html', filename=path.name)
    if model_note:
        name = model_note['name']
        pdf = base64.b64decode(model_note['content'],validate=True)
        if not name.endswith('.pdf') or not pdf.startswith(b'%PDF-') or len(pdf)>120000:
            raise ValueError('Invalid one-time PDF attachment')
        mail.add_attachment(pdf,maintype='application',subtype='pdf',filename=name)
    return mail


def send_report(broker, identity, mode, data, files, *, eligible):
    raw = os.environ.get('REPORT_EMAIL_SMTP')
    if not eligible or not raw:
        return
    ticket = {**identity, 'mode':mode}
    try:
        config = json.loads(raw)
        recipients = json.loads(os.environ['REPORT_EMAIL_RECIPIENTS'])
        if not isinstance(recipients, list) or not recipients:
            raise ValueError('No report email recipients configured')
        claim = broker.call('email-status', json=ticket)
        if claim['status'] != 'ready':
            return
        artifacts = files()
        if not {'full_email','full'}.intersection(artifacts):
            print('Report email skipped: full HTML unavailable',flush=True)
            return
        note = claim.get('model_note') if mode=='actual' else None
        mail = message(config['sender'], recipients, mode, data, artifacts, model_note=note)
        with authenticated_gmail(config) as smtp:
            reservation = {**ticket,'with_model_note':True} if note else ticket
            if broker.call('email-reserve', json=reservation)['status'] != 'reserved':
                return
            try:
                refused = smtp.send_message(mail, from_addr=config['sender'], to_addrs=recipients)
                status = 'partial' if refused else 'accepted'
            except (smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError):
                status = 'rejected'
            except Exception:
                status = 'uncertain'
            broker.call('email-result', json={**ticket,'status':status})
            if status == 'accepted':
                types = ', '.join(part.get_content_type() for part in mail.iter_attachments())
                print('Gmail accepted report email. Attachments:', types, flush=True)
            else:
                print('Report email:',status,flush=True)
    except Exception as error:
        print('Report email could not be confirmed:',type(error).__name__,flush=True)
