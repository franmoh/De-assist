#!/usr/bin/env python3
"""
Analyze a PythonAnywhere-style access log and print a report:
  - overall request volume / status code breakdown
  - top requested paths
  - real vs. bot traffic split (by known scanner signatures + probed paths)
  - admin/staff panel access (who, when)
  - auth activity (signups, logins, logouts)
  - slowest requests
  - any 400s (DisallowedHost) that shouldn't be happening post-launch
  - unique visitor count + basic hourly traffic shape

Usage:
    python analyze_access_log.py /path/to/access.log
    cat access.log | python analyze_access_log.py -
"""
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime

LOG_RE = re.compile(
    r'(?P<ip>\S+) \S+ \S+ \[(?P<time>[^\]]+)\] '
    r'"(?P<method>\S+) (?P<path>\S+) \S+" '
    r'(?P<status>\d+) (?P<size>\d+) '
    r'"(?P<referer>[^"]*)" "(?P<agent>[^"]*)" '
    r'"(?P<ip2>[^"]*)"(?: response-time=(?P<rtime>[\d.]+))?'
)

# Paths/prefixes that only ever appear in vulnerability-scanning traffic —
# nothing legitimate in this app touches these.
BOT_PATH_SIGNATURES = (
    'wp-', '/wp/', 'wordpress', 'xmlrpc.php', '/feed/', '.env', '.git',
    '/wp-json', '/xmlrpc', 'wlwmanifest', '/shell', '/phpmyadmin',
    '/.well-known/security.txt', '/cgi-bin', '/config.php', '/id3/',
)
BOT_AGENT_SIGNATURES = (
    'python-requests', 'go-http-client', 'scan', 'checker', 'bot',
    'crawler', 'spider', 'nmap', 'nikto', 'sqlmap',
)
# Legit, known-good automated agents — don't lump these in with "bot noise"
BENIGN_AGENTS = ("let's encrypt", 'letsencrypt')

ADMIN_PREFIXES = ('/admin', '/staff/')
AUTH_PATHS = {'/login/': 'Login', '/signup/': 'Signup', '/logout/': 'Logout'}


def parse_time(raw):
    # Example: 24/Aug/2026:12:44:12 +0000
    try:
        return datetime.strptime(raw.split(' ')[0], '%d/%b/%Y:%H:%M:%S')
    except ValueError:
        return None


def is_bot(path, agent):
    p, a = path.lower(), agent.lower()
    if any(sig in a for sig in BENIGN_AGENTS):
        return False
    if any(sig in p for sig in BOT_PATH_SIGNATURES):
        return True
    if any(sig in a for sig in BOT_AGENT_SIGNATURES):
        return True
    return False


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    src = sys.stdin if sys.argv[1] == '-' else open(sys.argv[1], encoding='utf-8', errors='replace')

    total = 0
    unparsed = 0
    status_counts = Counter()
    path_counts = Counter()
    ip_counts = Counter()
    bot_hits = []
    real_hits = []
    admin_hits = []
    auth_events = []
    slow_requests = []
    disallowed_400s = []
    hourly = Counter()
    first_ts, last_ts = None, None

    for line in src:
        m = LOG_RE.match(line.strip())
        if not m:
            unparsed += 1
            continue
        total += 1
        d = m.groupdict()
        status = int(d['status'])
        path = d['path'].split('?')[0]
        agent = d['agent']
        ip = d['ip']
        rtime = float(d['rtime']) if d['rtime'] else None
        ts = parse_time(d['time'])

        status_counts[status] += 1
        path_counts[path] += 1
        ip_counts[ip] += 1

        if ts:
            if first_ts is None or ts < first_ts:
                first_ts = ts
            if last_ts is None or ts > last_ts:
                last_ts = ts
            hourly[ts.strftime('%Y-%m-%d %H:00')] += 1

        bot = is_bot(path, agent)
        (bot_hits if bot else real_hits).append(d)

        if not bot and any(path.startswith(p) for p in ADMIN_PREFIXES):
            admin_hits.append((d['time'], ip, path, status))

        if not bot and path in AUTH_PATHS and d['method'] == 'POST':
            auth_events.append((d['time'], ip, AUTH_PATHS[path], status))

        if rtime is not None and rtime >= 0.5:
            slow_requests.append((rtime, d['time'], path, status))

        if status == 400:
            disallowed_400s.append((d['time'], ip, d['referer'] or '-', agent))

    if src is not sys.stdin:
        src.close()

    # ── Report ──────────────────────────────────────────────────────────────
    W = 70
    def header(title):
        print('\n' + '=' * W)
        print(title)
        print('=' * W)

    header('OVERVIEW')
    print(f'Total requests parsed : {total}  ({unparsed} lines skipped/unparsed)')
    if first_ts and last_ts:
        print(f'Time range            : {first_ts} -> {last_ts}')
    print(f'Unique IPs             : {len(ip_counts)}')
    print(f'Real (non-bot) hits    : {len(real_hits)}')
    print(f'Bot/scanner hits       : {len(bot_hits)}  ({len(bot_hits) * 100 // max(total, 1)}% of total)')

    header('STATUS CODE BREAKDOWN')
    for status, count in status_counts.most_common():
        label = {200: 'OK', 301: 'Redirect', 302: 'Redirect', 304: 'Not Modified',
                  400: 'Bad Request', 403: 'Forbidden', 404: 'Not Found',
                  500: 'Server Error'}.get(status, '')
        print(f'  {status} {label:<14} {count}')

    header('TOP 15 REQUESTED PATHS (real traffic only)')
    real_path_counts = Counter(d['path'].split('?')[0] for d in real_hits)
    for path, count in real_path_counts.most_common(15):
        print(f'  {count:>5}  {path}')

    header('TOP 10 SOURCE IPs (all traffic)')
    for ip, count in ip_counts.most_common(10):
        tag = ' [bot]' if ip in {d['ip'] for d in bot_hits} and ip not in {d['ip'] for d in real_hits} else ''
        print(f'  {count:>5}  {ip}{tag}')

    if disallowed_400s:
        header(f'WARNING: {len(disallowed_400s)} x HTTP 400 (Bad Request - likely DisallowedHost)')
        print('These usually mean a request came in with a Host header not in ALLOWED_HOSTS.')
        print('If these stop appearing after your domain fix, that confirms it\'s resolved.\n')
        for time, ip, referer, agent in disallowed_400s[:10]:
            print(f'  {time}  ip={ip}  agent={agent[:50]}')
        if len(disallowed_400s) > 10:
            print(f'  ... and {len(disallowed_400s) - 10} more')

    if admin_hits:
        header(f'ADMIN / STAFF PANEL ACCESS ({len(admin_hits)} requests)')
        for time, ip, path, status in admin_hits[:20]:
            print(f'  {time}  {ip:<16} {status}  {path}')
        if len(admin_hits) > 20:
            print(f'  ... and {len(admin_hits) - 20} more')

    if auth_events:
        header(f'AUTH ACTIVITY ({len(auth_events)} events)')
        for time, ip, kind, status in auth_events:
            print(f'  {time}  {ip:<16} {kind:<8} status={status}')

    if slow_requests:
        header(f'SLOWEST REQUESTS (>= 0.5s, {len(slow_requests)} total)')
        for rtime, time, path, status in sorted(slow_requests, reverse=True)[:15]:
            print(f'  {rtime:.3f}s  {time}  {status}  {path}')

    header('HOURLY TRAFFIC SHAPE')
    for hour in sorted(hourly):
        bar = '#' * min(hourly[hour], 60)
        print(f'  {hour}  {hourly[hour]:>4}  {bar}')

    header('BOT/SCANNER SUMMARY')
    bot_path_counts = Counter(d['path'].split('?')[0] for d in bot_hits)
    for path, count in bot_path_counts.most_common(10):
        print(f'  {count:>5}  {path}')


if __name__ == '__main__':
    main()
