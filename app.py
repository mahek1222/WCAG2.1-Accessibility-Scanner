import asyncio
import json
import re
import time
import queue
import threading
from datetime import datetime
from urllib.parse import urljoin, urlparse
from flask import Flask, render_template_string, request, jsonify, Response
from playwright.async_api import async_playwright
from axe_playwright_python.async_playwright import Axe
import ollama

app = Flask(__name__)

# Clean AI text 
def clean_ai_text(text):
    def escape_code_block(match):
        inner = match.group(1)
        inner = inner.replace('&', '&amp;')
        inner = inner.replace('<', '&lt;')
        inner = inner.replace('>', '&gt;')
        return f'<div class="code-block">{inner}</div>'
    text = re.sub(r'```html?\n?(.*?)```', escape_code_block,
                  text, flags=re.DOTALL)
    text = re.sub(r'```\n?(.*?)```', escape_code_block,
                  text, flags=re.DOTALL)
    text = re.sub(r'\*\*(.*?)\*\*', r'<b>\1</b>', text)
    text = re.sub(r'\*(.*?)\*',     r'<i>\1</i>', text)
    text = text.replace('\n', '<br>')
    return text

# Login config for known sites 
LOGIN_CONFIGS = {
    'the-internet.herokuapp.com': {
        'login_url':       'https://the-internet.herokuapp.com/login',
        'username_sel':    '#username',
        'password_sel':    '#password',
        'submit_sel':      'button[type="submit"]',
        'username':        'tomsmith',
        'password':        'SuperSecretPassword!',
        'success_marker':  '/secure',
    }
}

def get_login_config(url):
    domain = urlparse(url).netloc
    for key, config in LOGIN_CONFIGS.items():
        if key in domain:
            return config
    return None

# Perform login 
async def do_login(page, config):
    try:
        await page.goto(config['login_url'], timeout=30000,
                        wait_until='domcontentloaded')
        await asyncio.sleep(1)
        await page.fill(config['username_sel'], config['username'])
        await page.fill(config['password_sel'], config['password'])
        await page.click(config['submit_sel'])
        await asyncio.sleep(2)

        current = page.url
        if config['success_marker'] in current:
            print('Login successful')
            return True
        else:
            print(f'Login may have failed. Current URL: {current}')
            return True   # continue anyway
    except Exception as e:
        print(f'Login error: {e}')
        return False

# Crawl all links 
async def crawl_links(start_url, max_pages=10):
    parsed_base = urlparse(start_url)
    base_domain = parsed_base.netloc
    found       = [start_url]
    login_cfg   = get_login_config(start_url)

    skip_ext = [
        '.pdf','.jpg','.jpeg','.png','.gif','.svg',
        '.zip','.doc','.docx','.mp4','.mp3','.avi',
        '.css','.js','.xml','.ico','.woff','.woff2',
        '.ttf','.eot','.map'
    ]

    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            ctx     = await browser.new_context(
                user_agent=(
                    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                    'AppleWebKit/537.36 (KHTML, like Gecko) '
                    'Chrome/120.0.0.0 Safari/537.36'
                )
            )
            page = await ctx.new_page()

            # Login first if needed
            if login_cfg:
                print('Logging in before crawling...')
                await do_login(page, login_cfg)

            # Visit start URL
            await page.goto(start_url, timeout=60000,
                            wait_until='domcontentloaded')
            await asyncio.sleep(3)

            # Scroll down to trigger lazy-loaded links
            await page.evaluate(
                'window.scrollTo(0, document.body.scrollHeight)'
            )
            await asyncio.sleep(1)
            await page.evaluate('window.scrollTo(0, 0)')
            await asyncio.sleep(1)

            # Get all links
            links = await page.eval_on_selector_all(
                'a[href]',
                '''els => els.map(e => {
                    try {
                        const url = new URL(e.href);
                        return url.href;
                    } catch(err) { return null; }
                })'''
            )

            # Also check nav, menu, sidebar links specifically
            nav_links = await page.eval_on_selector_all(
                'nav a[href], .nav a[href], .menu a[href], '
                '.navbar a[href], header a[href], '
                '.sidebar a[href], footer a[href]',
                '''els => els.map(e => {
                    try { return new URL(e.href).href; }
                    catch(err) { return null; }
                })'''
            )

            all_links = list(set(links + nav_links))
            print(f'Raw links found: {len(all_links)}')

            for link in all_links:
                if not link:
                    continue

                # Skip non-http
                if not link.startswith('http'):
                    continue

                parsed = urlparse(link)

                # Same domain only
                if parsed.netloc != base_domain:
                    continue

                # Skip file extensions
                path_lower = parsed.path.lower()
                if any(path_lower.endswith(e) for e in skip_ext):
                    continue

                # Skip mailto tel javascript
                if link.startswith(('mailto:','tel:','javascript:')):
                    continue

                # Skip fragment-only links
                if parsed.path == parsed_base.path and parsed.query == '':
                    continue

                # Build clean URL
                clean = (parsed.scheme + '://' +
                         parsed.netloc + parsed.path)
                clean = clean.rstrip('/')
                if parsed.query:
                    clean += '?' + parsed.query

                if not clean or clean in found:
                    continue
                if clean == start_url.rstrip('/'):
                    continue

                found.append(clean)
                print(f'  Page found: {clean}')

                if len(found) >= max_pages:
                    break

            await browser.close()

    except Exception as e:
        print(f'Crawl error: {e}')

    print(f'Total pages to scan: {len(found)}')
    return found[:max_pages]

# Scan one page 
async def scan_one(url, login_cfg=None):
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            ctx     = await browser.new_context(
                user_agent=(
                    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                    'AppleWebKit/537.36 (KHTML, like Gecko) '
                    'Chrome/120.0.0.0 Safari/537.36'
                )
            )
            page = await ctx.new_page()

            # Login if needed
            if login_cfg:
                await do_login(page, login_cfg)

            await page.goto(url, timeout=60000,
                            wait_until='domcontentloaded')
            await asyncio.sleep(2)

            # Check if redirected to login page
            current = page.url
            if ('login' in current or 'signin' in current or
                    'auth' in current):
                await browser.close()
                return [], 'login_required'

            axe        = Axe()
            results    = await axe.run(page)
            violations = results.response.get('violations', [])
            for v in violations:
                v['source_url'] = url

            await browser.close()
            return violations, None

    except Exception as e:
        return [], str(e)

# AI analysis 
def analyse(violations, max_count=5):
    for v in violations[:max_count]:
        html_s = ''
        if v.get('nodes'):
            html_s = v['nodes'][0].get('html', '')[:1000]
        prompt = (
            f'WCAG rule: {v["id"]}\n'
            f'Impact: {v["impact"]}\n'
            f'Issue: {v["help"]}\n'
            f'HTML: {html_s}\n\n'
            'Give:\n'
            '1) Plain-English explanation (2 sentences)\n'
            '2) Who is affected\n'
            '3) Code fix (before/after)\n'
            'Max 120 words total.'
        )
        try:
            r = ollama.chat(
                model='llama3.2',
                messages=[{'role': 'user', 'content': prompt}]
            )
            v['ai_explanation'] = r['message']['content']
        except Exception as e:
            v['ai_explanation'] = f'AI unavailable: {e}'
    return violations

# Build violation cards 
def build_cards(violations, login_required=False):
    if login_required:
        return """
<div style='padding:14px;background:#FFF8EE;border-radius:8px;
            border-left:4px solid #E67E22;font-size:13px;color:#7A4800;'>
  <b>Login required</b> -- This page requires authentication.
  Use the login feature to scan protected pages.
</div>"""

    if not violations:
        return ("<div class='no-viol'>"
                "No violations found on this page.</div>")

    html = ''
    for v in violations:
        ai_html = clean_ai_text(
            v.get('ai_explanation', 'No AI analysis available.'))
        html += f"""
<div class='card {v["impact"]}'>
  <div class='card-header'>
    <span class='badge {v["impact"]}'>{v["impact"].upper()}</span>
    <strong>{v["id"]}</strong>
  </div>
  <p class='rule'>{v["help"]}</p>
  <div class='ai-box'>
    <div class='ai-label'>AI Analysis</div>
    {ai_html}
  </div>
</div>"""
    return html

# Estimate scan time 
def estimate_time(pages_remaining, avg_time_per_page=35):
    """Returns human readable time estimate."""
    seconds = pages_remaining * avg_time_per_page
    if seconds < 60:
        return f'{seconds}s'
    mins = seconds // 60
    secs = seconds % 60
    if mins < 60:
        return f'{mins}m {secs}s'
    return f'{mins}m'

# SSE scan job 
scan_queues = {}

def run_scan_job(job_id, start_url):
    q         = scan_queues[job_id]
    login_cfg = get_login_config(start_url)

    def send(event, data):
        q.put(f"event: {event}\ndata: {json.dumps(data)}\n\n")

    try:
        # Phase 1 -- crawl
        send('progress', {
            'phase':   'crawling',
            'message': 'Discovering all pages on the website...',
            'percent': 5,
            'eta':     'Calculating...'
        })

        pages = asyncio.run(crawl_links(start_url, max_pages=10))
        total = len(pages)

        # Estimate: ~35 seconds per page (scan + AI)
        eta = estimate_time(total, avg_time_per_page=35)

        send('progress', {
            'phase':   'crawling',
            'message': f'Found {total} pages. Starting scan...',
            'percent': 10,
            'total':   total,
            'eta':     f'Estimated time: {eta}'
        })

        # Phase 2 -- scan each page
        all_results  = []
        tot_c = tot_s = tot_m = tot_n = 0
        page_times   = []

        for idx, page_url in enumerate(pages, 1):
            pct        = 10 + int((idx / total) * 80)
            remaining  = total - idx
            if page_times:
                avg = sum(page_times) / len(page_times)
                eta = estimate_time(remaining, avg_time_per_page=int(avg))
            else:
                eta = estimate_time(remaining, avg_time_per_page=35)

            send('progress', {
                'phase':   'scanning',
                'message': f'Scanning page {idx} of {total}: {page_url}',
                'percent': pct,
                'current': idx,
                'total':   total,
                'eta':     f'Est. remaining: {eta}'
            })

            t_start    = time.time()
            violations, error = asyncio.run(
                scan_one(page_url, login_cfg if login_cfg else None)
            )
            login_req  = (error == 'login_required')

            if not error and not login_req:
                send('progress', {
                    'phase':   'ai',
                    'message': (f'AI analysing violations on page '
                                f'{idx} of {total}...'),
                    'percent': pct,
                    'current': idx,
                    'total':   total,
                    'eta':     f'Est. remaining: {eta}'
                })
                violations = analyse(violations, max_count=5)

            elapsed = time.time() - t_start
            page_times.append(elapsed)

            c = sum(1 for v in violations if v['impact']=='critical')
            s = sum(1 for v in violations if v['impact']=='serious')
            m = sum(1 for v in violations if v['impact']=='moderate')
            n = sum(1 for v in violations if v['impact']=='minor')
            tot_c+=c; tot_s+=s; tot_m+=m; tot_n+=n

            page_data = {
                'url':           page_url,
                'critical':      c,
                'serious':       s,
                'moderate':      m,
                'minor':         n,
                'total':         c+s+m+n,
                'error':         error if not login_req else None,
                'login_required':login_req,
                'scan_time':     round(elapsed, 1),
                'cards_html':    build_cards(
                    violations, login_required=login_req)
            }
            all_results.append(page_data)
            send('page_done', page_data)

        # Done
        send('done', {
            'pages': all_results,
            'totals': {
                'critical': tot_c,
                'serious':  tot_s,
                'moderate': tot_m,
                'minor':    tot_n,
                'pages':    total,
                'login_used': login_cfg is not None
            }
        })

    except Exception as e:
        send('error', {'message': str(e)})
    finally:
        q.put(None)

#HTML 
MAIN_PAGE = """<!DOCTYPE html>
<html lang='en'>
<head>
<meta charset='UTF-8'>
<meta name='viewport' content='width=device-width,initial-scale=1'>
<title>WCAG 2.1 AI Scanner</title>
<style>
  * { box-sizing:border-box; margin:0; padding:0; }
  body {
    font-family: Arial, sans-serif;
    background: #F0EFF8;
    color: #1a1a1a;
    min-height: 100vh;
  }

  .topbar {
    background: #534AB7;
    color: white;
    padding: 16px 32px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    position: sticky;
    top: 0;
    z-index: 100;
    box-shadow: 0 2px 8px rgba(0,0,0,0.2);
  }
  .topbar h1  { font-size: 18px; }
  .topbar .sub { font-size: 11px; opacity:0.75; margin-top:2px; }
  .login-badge {
    background: #2E6B0A;
    color: white;
    font-size: 11px;
    padding: 4px 12px;
    border-radius: 20px;
    font-weight: bold;
    display: none;
  }

  .scan-box {
    background: white;
    border-radius: 12px;
    padding: 24px 28px;
    margin: 24px auto;
    max-width: 940px;
    box-shadow: 0 2px 12px rgba(0,0,0,0.08);
  }
  .scan-box label {
    display: block;
    font-size: 13px;
    font-weight: bold;
    color: #534AB7;
    margin-bottom: 10px;
  }
  .input-row {
    display: flex;
    gap: 10px;
  }
  .input-row input {
    flex: 1;
    padding: 11px 14px;
    border: 2px solid #DDD;
    border-radius: 8px;
    font-size: 14px;
    outline: none;
    transition: border 0.2s;
  }
  .input-row input:focus { border-color:#534AB7; }
  .input-row button {
    background: #534AB7;
    color: white;
    border: none;
    padding: 11px 26px;
    border-radius: 8px;
    font-size: 14px;
    font-weight: bold;
    cursor: pointer;
    white-space: nowrap;
    transition: background 0.2s;
  }
  .input-row button:hover    { background:#3f38a0; }
  .input-row button:disabled { background:#AAA; cursor:not-allowed; }

  .hint { font-size:11px; color:#999; margin-top:7px; }

  /* Login tip */
  .login-tip {
    display: none;
    margin-top: 12px;
    background: #E8F7F2;
    border: 1px solid #0F6E56;
    border-radius: 8px;
    padding: 10px 14px;
    font-size: 12px;
    color: #0F6E56;
  }

  /* Progress */
  .progress-wrap { display:none; margin-top:18px; }
  .progress-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 7px;
    gap: 12px;
  }
  .progress-label { font-size:13px; color:#534AB7; flex:1; }
  .progress-right { text-align:right; flex-shrink:0; }
  .progress-pct {
    font-size: 22px;
    font-weight: bold;
    color: #534AB7;
  }
  .progress-eta {
    font-size: 11px;
    color: #888;
    margin-top: 2px;
  }
  .bar-wrap {
    background: #EEE;
    border-radius: 8px;
    height: 12px;
    overflow: hidden;
    margin-bottom: 6px;
  }
  .bar-fill {
    height: 12px;
    background: linear-gradient(90deg, #534AB7, #8B81E0);
    border-radius: 8px;
    width: 0%;
    transition: width 0.5s ease;
  }
  .page-counter { font-size:11px; color:#888; text-align:right; }

  /* Dashboard */
  .dashboard { max-width:940px; margin:0 auto 48px; }

  .overall-stats {
    display: grid;
    grid-template-columns: repeat(5,1fr);
    gap: 10px;
    margin-bottom: 14px;
  }
  .ostat {
    background: white;
    border: 1px solid #DDD;
    border-radius: 8px;
    padding: 14px 10px;
    text-align: center;
    box-shadow: 0 1px 4px rgba(0,0,0,0.05);
  }
  .ostat .onum {
    font-size: 22px;
    font-weight: bold;
    display: block;
  }
  .ostat .olbl { font-size:11px; color:#666; margin-top:3px; }
  .ostat.pages    .onum { color:#534AB7; }
  .ostat.critical .onum { color:#8B3120; }
  .ostat.serious  .onum { color:#7A4800; }
  .ostat.moderate .onum { color:#1A5599; }
  .ostat.minor    .onum { color:#2E6B0A; }

  .dash-title {
    font-size:13px; color:#555;
    margin-bottom:12px; padding:0 2px;
  }

  /* Page rows */
  .page-row {
    background: white;
    border: 1px solid #DDD;
    border-radius: 10px;
    margin-bottom: 8px;
    overflow: hidden;
    box-shadow: 0 1px 4px rgba(0,0,0,0.05);
    transition: box-shadow 0.2s;
  }
  .page-row:hover {
    box-shadow: 0 2px 10px rgba(83,74,183,0.15);
  }
  .page-header {
    display: flex;
    align-items: center;
    padding: 13px 16px;
    cursor: pointer;
    gap: 12px;
    transition: background 0.15s;
    user-select: none;
  }
  .page-header:hover { background:#F8F7FF; }

  .page-num {
    width: 36px; height: 36px;
    border-radius: 8px;
    background: #534AB7;
    color: white;
    font-size: 13px;
    font-weight: bold;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .page-num.ok       { background:#2E6B0A; }
  .page-num.err      { background:#8B3120; }
  .page-num.locked   { background:#7A4800; }
  .page-num.scanning {
    background:#7A4800;
    animation: pulse 1s infinite;
  }
  @keyframes pulse {
    0%,100% { opacity:1; }
    50%      { opacity:0.5; }
  }

  .page-info { flex:1; min-width:0; }
  .page-url-text {
    font-size: 13px;
    font-weight: bold;
    color: #1a1a1a;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .page-sub-text { font-size:11px; color:#888; margin-top:2px; }
  .page-scan-time {
    font-size: 10px;
    color: #AAA;
    margin-top: 1px;
  }

  .page-badges {
    display: flex;
    gap: 5px;
    flex-wrap: wrap;
    flex-shrink: 0;
  }
  .mbadge {
    font-size: 11px;
    font-weight: bold;
    padding: 3px 9px;
    border-radius: 20px;
    color: white;
    white-space: nowrap;
  }
  .mbadge.critical { background:#C0392B; }
  .mbadge.serious  { background:#E67E22; }
  .mbadge.moderate { background:#2980B9; }
  .mbadge.minor    { background:#27AE60; }
  .mbadge.none     { background:#2E6B0A; }
  .mbadge.scanning { background:#7A4800; }
  .mbadge.error    { background:#8B3120; }
  .mbadge.locked   { background:#7A4800; }

  .chevron {
    font-size:12px; color:#AAA;
    transition: transform 0.25s;
    flex-shrink: 0;
    margin-left: 4px;
  }
  .chevron.open { transform:rotate(90deg); }

  .page-report {
    display: none;
    border-top: 1px solid #EEE;
    padding: 18px 16px;
    background: #FAFAF9;
  }
  .page-report.open { display:block; }

  /* Violation cards */
  .card {
    border: 1px solid #DDD;
    border-radius: 8px;
    margin: 10px 0;
    overflow: hidden;
    background: white;
  }
  .card.critical { border-left:5px solid #C0392B; }
  .card.serious  { border-left:5px solid #E67E22; }
  .card.moderate { border-left:5px solid #2980B9; }
  .card.minor    { border-left:5px solid #27AE60; }
  .card-header {
    padding: 10px 14px;
    background: #F9F9F7;
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .badge {
    font-size:11px; font-weight:bold;
    padding:2px 8px; border-radius:4px; color:white;
  }
  .badge.critical { background:#C0392B; }
  .badge.serious  { background:#E67E22; }
  .badge.moderate { background:#2980B9; }
  .badge.minor    { background:#27AE60; }
  .rule { padding:7px 14px; color:#444; font-size:13px; }
  .ai-box {
    margin: 0 14px 14px;
    background: #E8F7F2;
    padding: 11px 13px;
    border-radius: 6px;
    font-size: 13px;
    line-height: 1.7;
    border-left: 3px solid #0F6E56;
  }
  .ai-label {
    font-size:10px; font-weight:bold;
    text-transform:uppercase;
    letter-spacing:0.06em;
    color:#0F6E56; margin-bottom:5px;
  }
  .code-block {
    background: #F0F0EE;
    font-family: monospace;
    font-size: 11px;
    padding: 7px 10px;
    border-radius: 4px;
    margin: 5px 0;
    overflow-x: auto;
    white-space: pre-wrap;
  }
  .no-viol {
    color:#2E6B0A; font-size:13px;
    padding:8px 0; font-weight:bold;
  }
  .error-box {
    background:#FFF2EF;
    border:1px solid #C0392B;
    border-radius:8px;
    padding:14px 18px;
    color:#8B3120; font-size:13px;
    margin-top:12px;
  }
</style>
</head>
<body>

<div class='topbar'>
  <div>
    <h1>WCAG 2.1 AI Accessibility Scanner</h1>
    <div class='sub'>
      Auto-crawls all pages + AI violation analysis via Llama 3.2
    </div>
  </div>
  <div class='login-badge' id='loginBadge'>
    Logged in as tomsmith
  </div>
</div>

<div class='scan-box'>
  <label>Enter website URL to scan all pages</label>
  <div class='input-row'>
    <input type='text' id='urlInput'
           placeholder='https://example.com'
           value='https://www.vgecg.ac.in'/>
    <button id='scanBtn' onclick='startScan()'>
      Scan All Pages
    </button>
  </div>
  <div class='hint'>
    Discovers all pages automatically.
    Try <b>the-internet.herokuapp.com</b> to demo login scanning.
  </div>

  <div class='login-tip' id='loginTip'>
    Login detected for this site. Will automatically log in as
    <b>tomsmith</b> before scanning protected pages.
  </div>

  <div class='progress-wrap' id='progressWrap'>
    <div class='progress-header'>
      <div class='progress-label' id='progLabel'>Starting...</div>
      <div class='progress-right'>
        <div class='progress-pct' id='progPct'>0%</div>
        <div class='progress-eta' id='progEta'></div>
      </div>
    </div>
    <div class='bar-wrap'>
      <div class='bar-fill' id='barFill'></div>
    </div>
    <div class='page-counter' id='pageCounter'></div>
  </div>
</div>

<div class='dashboard' id='dashboard'></div>

<script>
let currentOpen = null;

// Show login tip if URL matches known login site
document.getElementById('urlInput').addEventListener('input', function() {
  const val = this.value.toLowerCase();
  const tip = document.getElementById('loginTip');
  tip.style.display =
    val.includes('herokuapp') ? 'block' : 'none';
});

function togglePage(id) {
  const report  = document.getElementById('rpt-' + id);
  const chevron = document.getElementById('chv-' + id);
  if (!report) return;
  const isOpen = report.classList.contains('open');

  // Close previous
  if (currentOpen !== null && currentOpen !== id) {
    const pr = document.getElementById('rpt-' + currentOpen);
    const pc = document.getElementById('chv-' + currentOpen);
    if (pr) pr.classList.remove('open');
    if (pc) pc.classList.remove('open');
  }

  report.classList.toggle('open',  !isOpen);
  chevron.classList.toggle('open', !isOpen);
  currentOpen = isOpen ? null : id;

  if (!isOpen) {
    setTimeout(() => {
      document.getElementById('row-' + id)
        .scrollIntoView({ behavior:'smooth', block:'nearest' });
    }, 100);
  }
}

function setProgress(pct, label, eta, current, total) {
  document.getElementById('barFill').style.width = pct + '%';
  document.getElementById('progLabel').textContent = label;
  document.getElementById('progPct').textContent   = pct + '%';
  document.getElementById('progEta').textContent   = eta || '';
  if (current && total) {
    document.getElementById('pageCounter').textContent =
      'Page ' + current + ' of ' + total;
  }
}

function makeBadges(pg) {
  if (pg.scanning)
    return "<span class='mbadge scanning'>Scanning...</span>";
  if (pg.login_required)
    return "<span class='mbadge locked'>Login required</span>";
  if (pg.error)
    return "<span class='mbadge error'>Error</span>";

  const t = (pg.critical||0)+(pg.serious||0)+
            (pg.moderate||0)+(pg.minor||0);
  if (t === 0)
    return "<span class='mbadge none'>No violations</span>";

  let b = '';
  if (pg.critical) b += `<span class='mbadge critical'>${pg.critical} Critical</span>`;
  if (pg.serious)  b += `<span class='mbadge serious'>${pg.serious} Serious</span>`;
  if (pg.moderate) b += `<span class='mbadge moderate'>${pg.moderate} Moderate</span>`;
  if (pg.minor)    b += `<span class='mbadge minor'>${pg.minor} Minor</span>`;
  return b;
}

function addPageRow(pg, idx) {
  const dash     = document.getElementById('dashboard');
  const shortUrl = pg.url.replace(/^https?:\\/\\//, '').replace(/\\/$/, '');
  const total    = (pg.critical||0)+(pg.serious||0)+
                   (pg.moderate||0)+(pg.minor||0);

  let numClass = '';
  let numText  = idx + 1;
  if (pg.scanning)       { numClass='scanning'; numText='...'; }
  else if (pg.login_required) { numClass='locked';   numText='🔒'; }
  else if (pg.error)     { numClass='err';      numText='!'; }
  else if (total === 0)  { numClass='ok';       numText='✓'; }

  const subText = pg.scanning      ? 'Scanning...'
                : pg.login_required ? 'Login required'
                : pg.error          ? 'Failed to scan'
                : total + ' violations found';

  const timeText = pg.scan_time
    ? `Scanned in ${pg.scan_time}s` : '';

  const row = document.createElement('div');
  row.className = 'page-row';
  row.id        = 'row-' + idx;
  row.innerHTML = `
<div class='page-header' onclick='togglePage(${idx})'>
  <div class='page-num ${numClass}' id='num-${idx}'>${numText}</div>
  <div class='page-info'>
    <div class='page-url-text'>${shortUrl}</div>
    <div class='page-sub-text'  id='sub-${idx}'>${subText}</div>
    <div class='page-scan-time' id='tim-${idx}'>${timeText}</div>
  </div>
  <div class='page-badges' id='bdg-${idx}'>${makeBadges(pg)}</div>
  <div class='chevron' id='chv-${idx}'>&#9654;</div>
</div>
<div class='page-report' id='rpt-${idx}'>
  ${pg.cards_html ||
    "<p style='padding:10px;color:#888'>Loading...</p>"}
</div>`;

  dash.appendChild(row);
}

function updatePageRow(pg, idx) {
  const total = (pg.critical||0)+(pg.serious||0)+
                (pg.moderate||0)+(pg.minor||0);

  const numEl = document.getElementById('num-' + idx);
  const subEl = document.getElementById('sub-' + idx);
  const timEl = document.getElementById('tim-' + idx);
  const rptEl = document.getElementById('rpt-' + idx);
  const bdgEl = document.getElementById('bdg-' + idx);

  let numClass = total===0 ? 'ok' : '';
  let numText  = total===0 ? '✓'  : total;
  if (pg.login_required) { numClass='locked'; numText='🔒'; }
  if (pg.error)          { numClass='err';    numText='!'; }

  if (numEl) {
    numEl.className   = 'page-num ' + numClass;
    numEl.textContent = numText;
  }
  if (subEl) {
    subEl.textContent = pg.login_required ? 'Login required'
                      : pg.error          ? 'Failed to scan'
                      : total + ' violations found';
  }
  if (timEl && pg.scan_time) {
    timEl.textContent = `Scanned in ${pg.scan_time}s`;
  }
  if (bdgEl) bdgEl.innerHTML = makeBadges(pg);
  if (rptEl) rptEl.innerHTML = pg.cards_html || '';
}

function updateStats(totals) {
  const el = document.getElementById('overallStats');
  if (!el) return;
  const loginNote = totals.login_used
    ? "<span style='font-size:11px;color:#2E6B0A;margin-left:8px;'>" +
      "Login used</span>" : '';
  el.innerHTML = `
    <div class='ostat pages'>
      <span class='onum'>${totals.pages}</span>
      <div class='olbl'>Pages Scanned</div>
    </div>
    <div class='ostat critical'>
      <span class='onum'>${totals.critical}</span>
      <div class='olbl'>Critical</div>
    </div>
    <div class='ostat serious'>
      <span class='onum'>${totals.serious}</span>
      <div class='olbl'>Serious</div>
    </div>
    <div class='ostat moderate'>
      <span class='onum'>${totals.moderate}</span>
      <div class='olbl'>Moderate</div>
    </div>
    <div class='ostat minor'>
      <span class='onum'>${totals.minor}</span>
      <div class='olbl'>Minor</div>
    </div>`;
}

async function startScan() {
  const url = document.getElementById('urlInput').value.trim();
  if (!url) { alert('Please enter a URL'); return; }

  // Reset
  document.getElementById('scanBtn').disabled    = true;
  document.getElementById('progressWrap').style.display = 'block';
  document.getElementById('loginBadge').style.display   = 'none';
  document.getElementById('dashboard').innerHTML =
    "<div id='overallStats' class='overall-stats'></div>" +
    "<div class='dash-title' id='dashTitle'>Discovering pages...</div>";
  currentOpen = null;

  setProgress(5, 'Discovering all pages...', '', null, null);

  const evtSource = new EventSource(
    '/scan_stream?url=' + encodeURIComponent(url)
  );

  let pageIndex = {};
  let rowCount  = 0;

  evtSource.addEventListener('progress', e => {
    const d = JSON.parse(e.data);
    setProgress(d.percent, d.message,
                d.eta || '', d.current, d.total);

    // Add placeholder row when scan of a page starts
    if (d.phase === 'scanning' && d.current) {
      const pgUrl = d.message.split(': ').slice(2).join(': ');
      if (pgUrl && !(pgUrl in pageIndex)) {
        pageIndex[pgUrl] = rowCount;
        addPageRow({ url:pgUrl, scanning:true }, rowCount);
        rowCount++;
      }
    }
  });

  evtSource.addEventListener('page_done', e => {
    const pg = JSON.parse(e.data);
    if (pg.url in pageIndex) {
      updatePageRow(pg, pageIndex[pg.url]);
    } else {
      pageIndex[pg.url] = rowCount;
      addPageRow(pg, rowCount);
      rowCount++;
    }
  });

  evtSource.addEventListener('done', e => {
    const d = JSON.parse(e.data);
    setProgress(100, 'Scan complete!', '', null, null);
    document.getElementById('pageCounter').textContent =
      d.totals.pages + ' pages scanned';
    document.getElementById('dashTitle').textContent =
      d.totals.pages +
      ' pages scanned  --  Click any page to see violations';
    updateStats(d.totals);

    // Show login badge if login was used
    if (d.totals.login_used) {
      document.getElementById('loginBadge').style.display = 'block';
    }
    document.getElementById('scanBtn').disabled = false;
    evtSource.close();
  });

  evtSource.addEventListener('error', e => {
    try {
      const d = JSON.parse(e.data);
      document.getElementById('dashboard').innerHTML +=
        `<div class='error-box'><b>Error:</b> ${d.message}</div>`;
    } catch(_) {}
    document.getElementById('scanBtn').disabled = false;
    evtSource.close();
  });

  evtSource.onerror = () => {
    document.getElementById('scanBtn').disabled = false;
    evtSource.close();
  };
}

document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('urlInput')
    .addEventListener('keypress', e => {
      if (e.key === 'Enter') startScan();
    });
});
</script>
</body>
</html>"""

# Routes 
@app.route('/')
def index():
    return render_template_string(MAIN_PAGE)

@app.route('/scan_stream')
def scan_stream():
    url = request.args.get('url', '').strip()
    if not url:
        return Response('data: {"error":"No URL"}\n\n',
                        mimetype='text/event-stream')
    if not url.startswith('http'):
        url = 'https://' + url

    job_id = str(time.time())
    q = queue.Queue()
    scan_queues[job_id] = q

    t = threading.Thread(
        target=run_scan_job,
        args=(job_id, url),
        daemon=True
    )
    t.start()

    def stream():
        while True:
            msg = q.get()
            if msg is None:
                break
            yield msg
        scan_queues.pop(job_id, None)

    return Response(
        stream(),
        mimetype='text/event-stream',
        headers={
            'Cache-Control':    'no-cache',
            'X-Accel-Buffering':'no'
        }
    )

if __name__ == '__main__':
    print('=' * 50)
    print('  WCAG 2.1 AI Accessibility Scanner')
    print('  Open browser: http://localhost:5000')
    print('  Make sure: ollama serve is running!')
    print('=' * 50)
    app.run(debug=False, port=5000, threaded=True)
