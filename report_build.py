"""Validate complete weekly-report sets before any attachment can leave the runner."""
from datetime import date
import json
from pathlib import Path
import re
import subprocess
import time

from PIL import Image


MAX_REPORT_BYTES = 8 * 1024 * 1024
HTML_KINDS = ('short','full','short_email','full_email')


def validate_reports(files, start, end):
    last = date.fromisoformat(end)
    first = date.fromisoformat(start) if start else None
    if first and first > last:
        raise ValueError('Invalid report period')
    first_label = first.strftime('%d.%m' if first.year == last.year else '%d.%m.%Y') if first else ''
    period = first_label + '–' + last.strftime('%d.%m.%Y')
    html_files = {}
    headlines = []
    for kind in ('png', *HTML_KINDS):
        if kind not in files:
            raise ValueError(f'Missing report artifact: {kind}')
        path = Path(files[kind])
        if period not in path.name:
            raise ValueError(f'Wrong report period: {kind}')
        if not 1000 <= path.stat().st_size <= MAX_REPORT_BYTES:
            raise ValueError(f'Invalid report size: {kind}')
        if kind == 'png':
            with Image.open(path) as image:
                if image.format != 'PNG' or not all(100 <= size <= 10000 for size in image.size):
                    raise ValueError('Invalid PNG format or dimensions')
                image.verify()
            with Image.open(path) as image:
                image.load()
            continue
        content = path.read_text(encoding='utf-8-sig')
        if (path.suffix.lower() != '.html' or not re.match(r'\s*(?:<!doctype\s+html\s*>\s*)?<html\b', content,re.I)
                or not re.search(r'</body>\s*</html>\s*$',content,re.I)):
            raise ValueError(f'Invalid or incomplete HTML report: {kind}')
        if kind.endswith('_email'):
            script = re.search(r'<script>\s*const REPORT\s*=\s*',content)
            if not script:
                raise ValueError(f'Interactive report is missing its data: {kind}')
            report,_ = json.JSONDecoder().raw_decode(content[script.end():])
            if not isinstance(report,dict) or not isinstance(report.get('meta'),dict):
                raise ValueError(f'Invalid interactive report metadata: {kind}')
            selected = report['meta'] if first else report.get('forecast') or {}
            if (not isinstance(selected,dict) or selected.get('week_end' if first else 'target_week_end')!=end
                    or first and selected.get('week_start')!=start):
                raise ValueError(f'Wrong embedded report period: {kind}')
            comment = report.get('commentary') or {}
            headline = comment.get('headline') if isinstance(comment,dict) else None
            omit = re.search(r'<script>const REPORT_OMIT = (\[.*?\]);</script>', content)
            hidden = json.loads(omit[1]) if omit else []
            if 'comment' not in hidden:
                if not isinstance(headline,str) or not headline.strip():
                    raise ValueError(f'Interactive report has no commentary: {kind}')
                headlines.append(headline)
        elif (not re.search(r'<svg\b',content,re.I) and 'data-report-rendered="true"' not in content
              or re.search(r'<script\b',content,re.I)):
            raise ValueError(f'Static report is missing graphs or contains an active script: {kind}')
        html_files[kind] = content
    if html_files['short'] == html_files['full'] or html_files['short_email'] == html_files['full_email']:
        raise ValueError('Short and full reports contain the same HTML')
    if len(set(headlines)) > 1:
        raise ValueError('Short and full reports contain different commentary')


def report_quality(broker, identity, mode, end, files, *, eligible):
    issues = files.get('block_issues')
    if not eligible or not issues:
        return
    try:
        result = broker.call('report-quality', json={**identity, 'mode':mode, 'end':end, 'issues':issues})
        print('Report quality diagnostic:', result.get('status', 'unknown'), flush=True)
    except Exception as error:
        # Never retry a potentially accepted notification or interrupt artifact delivery.
        print('Report quality diagnostic unconfirmed:', type(error).__name__, flush=True)


def build_verified_reports(render, start, end):
    for attempt in (1,2):
        stage='rendering'
        try:
            files = render()
            stage='verification'
            validate_reports(files, start, end)
            return files
        except (OSError,ValueError,RuntimeError,SyntaxError,subprocess.TimeoutExpired,Image.DecompressionBombError) as error:
            print(f'Report {stage} failed (attempt {attempt}/2): {type(error).__name__}',flush=True)
            if attempt == 2:
                raise
            time.sleep(2)
