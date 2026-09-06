#!/usr/bin/env python3
"""
Analyze a PythonAnywhere-style server.log (the uWSGI/app-server log — worker
lifecycle, not per-request access) and print a report:
  - overview (line count, time range)
  - worker lifecycle events: spawned / respawned / harakiri kills / SIGKILL
  - harakiri kills in detail (these mean a request ran past the time limit
    and got force-killed — a strong perf signal)
  - reload / restart events
  - top repeated lines (noise reduction)
  - any explicit ERROR/CRITICAL/WARNING lines pulled out separately

server.log format varies by app-server config, so this works by keyword
matching rather than a fixed record format.

Usage:
    python analyze_server_log.py /path/to/server.log
    cat server.log | python analyze_server_log.py -
"""
import re
import sys
from collections import Counter
from datetime import datetime

TS_PATTERNS = [
    (re.compile(r'^\[pid: \d+\|app: \d+\|req: [\d/]+\] \S+ \(\) \{.*?\} \[(\w{3} \w{3} +\d{1,2} \d{2}:\d{2}:\d{2} \d{4})\]'), '%a %b %d %H:%M:%S %Y'),
    (re.compile(r'^\[(\w{3} \w{3} +\d{1,2} \d{2}:\d{2}:\d{2} \d{4})\]'), '%a %b %d %H:%M:%S %Y'),
    (re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})'), '%Y-%m-%d %H:%M:%S'),
]

EVENT_PATTERNS = [
    ('worker_spawned',   re.compile(r'spawned uWSGI worker', re.I)),
    ('worker_respawned', re.compile(r'worker \d+.*respawn|respawning', re.I)),
    ('harakiri',         re.compile(r'harakiri', re.I)),
    ('sigkill',          re.compile(r'SIGKILL|killing.*worker|worker.*killed', re.I)),
    ('oom',              re.compile(r'out of memory|OOM|MemoryError', re.I)),
    ('reload',           re.compile(r'reload|Gracefully killing|binary reloading', re.I)),
    ('listen_queue',     re.compile(r'listen queue', re.I)),
]

SEVERITY_LINE = re.compile(r'\b(ERROR|CRITICAL|WARNING)\b')


def parse_ts(line):
    for pat, fmt in TS_PATTERNS:
        m = pat.match(line)
        if m:
            try:
                return datetime.strptime(m.group(1), fmt)
            except ValueError:
                continue
    return None


def classify(line):
    hits = []
    for name, pat in EVENT_PATTERNS:
        if pat.search(line):
            hits.append(name)
    return hits


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    src = sys.stdin if sys.argv[1] == '-' else open(sys.argv[1], encoding='utf-8', errors='replace')

    total_lines = 0
    first_ts, last_ts = None, None
    event_counts = Counter()
    event_lines = {name: [] for name, _ in EVENT_PATTERNS}
    severity_lines = []
    all_lines_for_noise = []

    last_seen_ts = None
    for raw in src:
        line = raw.rstrip('\n')
        if not line.strip():
            continue
        total_lines += 1
        all_lines_for_noise.append(line)

        ts = parse_ts(line)
        if ts:
            last_seen_ts = ts
            if first_ts is None or ts < first_ts:
                first_ts = ts
            if last_ts is None or ts > last_ts:
                last_ts = ts

        for name in classify(line):
            event_counts[name] += 1
            event_lines[name].append((last_seen_ts, line))

        if SEVERITY_LINE.search(line):
            severity_lines.append((last_seen_ts, line))

    if src is not sys.stdin:
        src.close()

    # ── Report ──────────────────────────────────────────────────────────────
    W = 70
    def header(title):
        print('\n' + '=' * W)
        print(title)
        print('=' * W)

    header('OVERVIEW')
    print(f'Total lines           : {total_lines}')
    if first_ts and last_ts:
        print(f'Time range            : {first_ts} -> {last_ts}')

    header('WORKER LIFECYCLE EVENT COUNTS')
    labels = {
        'worker_spawned':   'Workers spawned (normal startup)',
        'worker_respawned': 'Worker respawns (crashed and restarted)',
        'harakiri':         'Harakiri kills (request ran past time limit)',
        'sigkill':          'SIGKILL / forced worker kills',
        'oom':              'Out-of-memory events',
        'reload':           'Reload / graceful restart events',
        'listen_queue':     'Listen queue warnings (server overloaded)',
    }
    any_events = False
    for name, _ in EVENT_PATTERNS:
        count = event_counts.get(name, 0)
        if count:
            any_events = True
        print(f'  {count:>5}  {labels[name]}')
    if not any_events:
        print('\n  No lifecycle events matched - this log may use a different format,')
        print('  or the server has been running cleanly with no restarts/kills.')

    if event_counts.get('harakiri'):
        header(f"HARAKIRI KILLS ({event_counts['harakiri']}) - requests killed for running too long")
        print('Each of these means a request exceeded the configured time limit and was')
        print('force-terminated. If these cluster around specific times, cross-reference')
        print('with the slowest requests in the access log for that window.\n')
        for ts, line in event_lines['harakiri'][:15]:
            ts_str = ts.strftime('%Y-%m-%d %H:%M:%S') if ts else '(no timestamp)'
            print(f'  {ts_str}  {line[:140]}')
        if len(event_lines['harakiri']) > 15:
            print(f"  ... and {len(event_lines['harakiri']) - 15} more")

    if event_counts.get('worker_respawned'):
        header(f"WORKER RESPAWNS ({event_counts['worker_respawned']}) - worker crashed and was restarted")
        for ts, line in event_lines['worker_respawned'][:15]:
            ts_str = ts.strftime('%Y-%m-%d %H:%M:%S') if ts else '(no timestamp)'
            print(f'  {ts_str}  {line[:140]}')
        if len(event_lines['worker_respawned']) > 15:
            print(f"  ... and {len(event_lines['worker_respawned']) - 15} more")

    if event_counts.get('oom'):
        header(f"OUT-OF-MEMORY EVENTS ({event_counts['oom']})")
        for ts, line in event_lines['oom'][:15]:
            ts_str = ts.strftime('%Y-%m-%d %H:%M:%S') if ts else '(no timestamp)'
            print(f'  {ts_str}  {line[:140]}')

    if severity_lines:
        header(f'EXPLICIT ERROR/CRITICAL/WARNING LINES ({len(severity_lines)})')
        for ts, line in severity_lines[:20]:
            ts_str = ts.strftime('%Y-%m-%d %H:%M:%S') if ts else '(no timestamp)'
            print(f'  {ts_str}  {line[:140]}')
        if len(severity_lines) > 20:
            print(f'  ... and {len(severity_lines) - 20} more')

    header('TOP REPEATED LINES (noise reduction)')
    def normalize(l):
        for pat, _ in TS_PATTERNS:
            l = pat.sub('', l)
        # Strip common per-request variables (pid/req counters, byte sizes, timings)
        l = re.sub(r'\bpid: \d+', 'pid: N', l)
        l = re.sub(r'\breq: [\d/]+', 'req: N', l)
        l = re.sub(r'\d+(\.\d+)?\s*(msecs|bytes|ms)\b', 'N \\2', l)
        return l.strip()[:160]
    norm_counts = Counter(normalize(l) for l in all_lines_for_noise if normalize(l))
    for line, count in norm_counts.most_common(15):
        if count > 1:
            print(f'  {count:>5}x  {line}')


if __name__ == '__main__':
    main()
