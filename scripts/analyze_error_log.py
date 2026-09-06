#!/usr/bin/env python3
"""
Analyze a PythonAnywhere-style error.log and print a report:
  - overview (line count, time range, traceback count)
  - top exception types
  - top error locations (app-code frame, not venv/site-packages)
  - most recent tracebacks (full, for quick eyeballing)
  - critical keyword hits (MemoryError, OperationalError, DisallowedHost, etc.)
  - top repeated non-traceback lines (print()/warning noise)

error.log is free-form text (stderr), not a fixed record format, so this
groups lines into "events": either a Python traceback block, or a plain
line. Nothing here assumes a specific log line prefix — it tries a few
common timestamp shapes and falls back to "untimed" if none match.

Usage:
    python analyze_error_log.py /path/to/error.log
    cat error.log | python analyze_error_log.py -
"""
import re
import sys
from collections import Counter
from datetime import datetime

# A handful of timestamp shapes seen in Django/uwsgi/PythonAnywhere error logs.
TS_PATTERNS = [
    (re.compile(r'^\[(\d{2}/\w{3}/\d{4} \d{2}:\d{2}:\d{2})'), '%d/%b/%Y %H:%M:%S'),           # [24/Aug/2026 12:34:56
    (re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})'), '%Y-%m-%d %H:%M:%S'),               # 2026-08-24 12:34:56
    (re.compile(r'^\[(\w{3} \w{3} +\d{1,2} \d{2}:\d{2}:\d{2} \d{4})\]'), '%a %b %d %H:%M:%S %Y'),  # [Sun Aug 24 12:34:56 2026]
]

TRACEBACK_START = re.compile(r'^Traceback \(most recent call last\):')
FRAME_LINE = re.compile(r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+), in (?P<func>\S+)')
EXC_LINE = re.compile(r'^(?P<exc>[A-Za-z_][\w.]*(?:Error|Exception|Warning))\b:?(?P<msg>.*)$')

# Frames inside these path fragments are library/framework internals, not our code.
NOISY_PATH_FRAGMENTS = ('site-packages', '.venv', 'lib/python', '\\venv\\', '/venv/')

CRITICAL_KEYWORDS = (
    'MemoryError', 'OperationalError', 'IntegrityError', 'DisallowedHost',
    'Broken pipe', 'OSError', 'ConnectionError', 'Errno', 'HARAKIRI',
    'SIGKILL', 'DatabaseError', 'Timeout', 'PermissionError',
)


def parse_ts(line):
    for pat, fmt in TS_PATTERNS:
        m = pat.match(line)
        if m:
            try:
                return datetime.strptime(m.group(1), fmt)
            except ValueError:
                continue
    return None


def app_frame(frames):
    """Return the last frame that isn't inside a venv/site-packages — i.e. our code."""
    for f in reversed(frames):
        if not any(frag in f['file'] for frag in NOISY_PATH_FRAGMENTS):
            return f
    return frames[-1] if frames else None


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    src = sys.stdin if sys.argv[1] == '-' else open(sys.argv[1], encoding='utf-8', errors='replace')
    lines = src.read().splitlines()
    if src is not sys.stdin:
        src.close()

    total_lines = len(lines)
    first_ts, last_ts = None, None
    tracebacks = []       # list of dicts: {exc, msg, frames, block, ts}
    plain_lines = []      # non-traceback, non-blank lines
    critical_hits = []    # (ts_str, line) for lines matching CRITICAL_KEYWORDS

    last_seen_ts = None
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.rstrip('\n')

        ts = parse_ts(stripped)
        if ts:
            last_seen_ts = ts
            if first_ts is None or ts < first_ts:
                first_ts = ts
            if last_ts is None or ts > last_ts:
                last_ts = ts

        if TRACEBACK_START.match(stripped.lstrip()) or stripped.strip() == 'Traceback (most recent call last):':
            block = [stripped]
            frames = []
            j = i + 1
            while j < len(lines):
                nxt = lines[j]
                block.append(nxt)
                fm = FRAME_LINE.match(nxt)
                if fm:
                    frames.append(fm.groupdict())
                    j += 1
                    # Skip the source-line echo that usually follows a File line
                    if j < len(lines) and not FRAME_LINE.match(lines[j]) and not EXC_LINE.match(lines[j].strip()):
                        block.append(lines[j])
                        j += 1
                    continue
                em = EXC_LINE.match(nxt.strip())
                if em and not nxt.startswith(' '):
                    tracebacks.append({
                        'exc': em.group('exc'),
                        'msg': em.group('msg').strip(),
                        'frames': frames,
                        'block': block,
                        'ts': last_seen_ts,
                    })
                    j += 1
                    break
                if nxt.strip() == '':
                    j += 1
                    break
                j += 1
            i = j
            continue

        if stripped.strip():
            plain_lines.append(stripped)
            if any(kw in stripped for kw in CRITICAL_KEYWORDS):
                critical_hits.append((stripped[:30] if ts else '(no timestamp)', stripped))

        i += 1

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
    print(f'Tracebacks found       : {len(tracebacks)}')
    print(f'Other non-blank lines  : {len(plain_lines)}')

    if tracebacks:
        header('TOP EXCEPTION TYPES')
        exc_counts = Counter(t['exc'] for t in tracebacks)
        for exc, count in exc_counts.most_common(15):
            print(f'  {count:>5}  {exc}')

        header('TOP ERROR LOCATIONS (app code, not venv/site-packages)')
        loc_counts = Counter()
        for t in tracebacks:
            f = app_frame(t['frames'])
            if f:
                loc_counts[f"{f['file']}:{f['line']} (in {f['func']})"] += 1
        for loc, count in loc_counts.most_common(15):
            print(f'  {count:>5}  {loc}')

        header(f'MOST RECENT TRACEBACKS (last {min(5, len(tracebacks))})')
        for t in tracebacks[-5:]:
            ts_str = t['ts'].strftime('%Y-%m-%d %H:%M:%S') if t['ts'] else '(no timestamp)'
            f = app_frame(t['frames'])
            loc = f"{f['file']}:{f['line']} (in {f['func']})" if f else '(no app frame found)'
            print(f"\n  [{ts_str}] {t['exc']}: {t['msg'][:120]}")
            print(f'    at {loc}')

    if critical_hits:
        header(f'CRITICAL KEYWORD HITS ({len(critical_hits)})')
        print('Lines mentioning MemoryError, OperationalError, DisallowedHost, timeouts, etc.\n')
        for _, line in critical_hits[:20]:
            print(f'  {line[:140]}')
        if len(critical_hits) > 20:
            print(f'  ... and {len(critical_hits) - 20} more')

    if plain_lines:
        header('TOP REPEATED NON-TRACEBACK LINES (noise / print() spam)')
        # Normalize by stripping leading timestamps so repeated messages collapse together.
        def normalize(l):
            for pat, _ in TS_PATTERNS:
                l = pat.sub('', l)
            return l.strip()[:160]
        norm_counts = Counter(normalize(l) for l in plain_lines if normalize(l))
        for line, count in norm_counts.most_common(15):
            if count > 1:
                print(f'  {count:>5}x  {line}')


if __name__ == '__main__':
    main()
