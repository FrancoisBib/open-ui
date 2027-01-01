#!/usr/bin/env python3
"""Query an online Open UI gallery. Standard library only."""
import argparse, base64, gzip, json, netrc, re, sys, tempfile, time
import urllib.error, urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit

HERE = Path(__file__).resolve().parent


def site():
    try:
        base = (HERE / 'site.txt').read_text().strip().rstrip('/')
    except FileNotFoundError:
        sys.exit('site.txt is missing. Run the install command from the gallery again.')
    if urlsplit(base).scheme not in ('http', 'https'):
        sys.exit('site.txt must contain the http(s) address of the gallery.')
    return base


class SameOrigin(urllib.request.HTTPRedirectHandler):
    """Never forward credentials to another origin."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl)[:2] != urlsplit(req.full_url)[:2]:
            sys.exit(f'Refused redirect to {newurl}. Check the address in site.txt.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(path):
    base = site()
    url = urlsplit(base)
    request = urllib.request.Request(base + '/' + quote(path), headers={'Accept-Encoding': 'gzip', 'User-Agent': 'open-ui-skill'})
    try:
        login = netrc.netrc().hosts.get(url.hostname)
    except FileNotFoundError:
        login = None
    except netrc.NetrcParseError as e:
        sys.exit(f'Cannot use ~/.netrc: {e.msg}')
    if login and (url.scheme == 'https' or url.hostname in ('localhost', '127.0.0.1')):
        request.add_header('Authorization', 'Basic ' + base64.b64encode(f'{login[0]}:{login[2]}'.encode()).decode())
    try:
        with urllib.request.build_opener(SameOrigin).open(request, timeout=60) as r:
            data = r.read()
            return gzip.decompress(data) if r.headers.get('Content-Encoding') == 'gzip' else data
    except urllib.error.HTTPError as e:
        if e.code == 401:
            sys.exit(f'Authentication required. Add this line to ~/.netrc, then run chmod 600 ~/.netrc:\nmachine {url.hostname} login YOUR_LOGIN password YOUR_PASSWORD')
        sys.exit(f'HTTP {e.code} for {path}')
    except urllib.error.URLError as e:
        sys.exit(f'Cannot reach {base}: {e.reason}')


def catalog():
    cache = HERE / 'catalog.json'
    if cache.exists() and time.time() - cache.stat().st_mtime < 86400:
        return json.loads(cache.read_text(encoding='utf-8'))
    text = fetch('design/catalog.js').decode('utf-8')
    marker = 'const catalog='
    rows, _ = json.JSONDecoder().raw_decode(text[text.index(marker) + len(marker):])
    rows = [r for r in rows if r.get('v')]
    cache.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    return rows


def search(words, limit):
    words = ' '.join(words).lower().split()
    found = []
    for r in catalog():
        title = f"{r['n']} {r['t']}".lower()
        tags = ' '.join(r['tags']).lower()
        text = f"{title} {tags} {r['c']} {r['d']}".lower()
        if all(w in text for w in words):
            found.append((sum(3 * (w in title) + 2 * (w in tags) for w in words), r))
    found.sort(key=lambda x: -x[0])
    print(f'{len(found)} matches, showing {min(limit, len(found))}')
    for _, r in found[:limit]:
        print(f"\n{r['reference_code']} | {r['k']} | {r['t']}\n  {', '.join(r['tags'])}\n  {(r['d'] or '')[:220]}")


def media(ref, video):
    row = next((r for r in catalog() if r['reference_code'] == ref), None)
    if not row:
        sys.exit(f'Unknown reference {ref}')
    out = Path(tempfile.mkdtemp(prefix=f'open-ui-{ref}-'))
    for i, path in enumerate(dict.fromkeys([row['p'], *row['frames'], *([row['v']] if video else [])])):
        if path:
            target = out / f'{i}{Path(path).suffix}'
            target.write_bytes(fetch('library/' + path))
            print(target)


def reference(value):
    if not re.fullmatch(r'\d{10}', value):
        raise argparse.ArgumentTypeError('expected a ten-digit reference')
    return value


parser = argparse.ArgumentParser(description=__doc__)
commands = parser.add_subparsers(dest='command', required=True)
p = commands.add_parser('search')
p.add_argument('words', nargs='+')
p.add_argument('--limit', type=int, default=8)
p = commands.add_parser('guide')
p.add_argument('ref', type=reference)
p = commands.add_parser('media')
p.add_argument('ref', type=reference)
p.add_argument('--video', action='store_true')
commands.add_parser('manual')
args = parser.parse_args()
if args.command == 'search':
    search(args.words, args.limit)
elif args.command == 'guide':
    print(fetch(f'guides/references/{args.ref}/DESIGN.md').decode('utf-8'))
elif args.command == 'media':
    media(args.ref, args.video)
else:
    print(fetch('AI.md').decode('utf-8'))
