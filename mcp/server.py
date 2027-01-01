#!/usr/bin/env python3
"""Read-only MCP server (streamable HTTP, stateless) for the Open UI gallery."""
import base64, json, mimetypes, os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(os.environ.get('OPENUI_ROOT', '/usr/share/nginx/html'))
PORT = int(os.environ.get('OPENUI_MCP_PORT', '8000'))
VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26')
MAX_BODY = 65536


def load():
    text = (ROOT / 'design/catalog.js').read_text(encoding='utf-8')
    marker = 'const catalog='
    rows, _ = json.JSONDecoder().raw_decode(text[text.index(marker) + len(marker):])
    return {r['reference_code']: r for r in rows if r.get('v')}


CATALOG = load()
INDEX = [(f"{r['n']} {r['t']}".lower(), ' '.join(r['tags']).lower(), f"{r['c']} {r['d']}".lower(), r) for r in CATALOG.values()]
INSTRUCTIONS = (
    'Open UI is a library of recorded interface interactions. Search with two or three English keywords, '
    'read the guide of one close match and one contrasting example, and look at the images. '
    'Adapt the pattern to the user\'s own components; do not copy brand assets. Provide a keyboard or button '
    'alternative to gestures and support reduced motion. Images are posters: you cannot see the motion itself, '
    'so rely on the written description and give the user the video link. Cite the references used.')
REF = {'type': 'object', 'properties': {'reference': {'type': 'string', 'pattern': '^[0-9]{10}$', 'description': 'Ten-digit Open UI reference'}}, 'required': ['reference'], 'additionalProperties': False}


def tool(name, title, description, schema):
    return {'name': name, 'title': title, 'description': description, 'inputSchema': schema,
            'annotations': {'title': title, 'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}}


TOOLS = [
    tool('search_interactions', 'Search interactions', 'Find real app interactions by gesture, component, effect or app name, such as "bottom sheet swipe". Use English keywords.', {
        'type': 'object', 'properties': {
            'query': {'type': 'string', 'minLength': 1, 'maxLength': 200, 'description': 'English keywords'},
            'limit': {'type': 'integer', 'minimum': 1, 'maximum': 20, 'default': 8}},
        'required': ['query'], 'additionalProperties': False}),
    tool('get_interaction_guide', 'Read interaction guide', 'Read the design guide of one interaction: behavior, timing observations and implementation checks.', REF),
    tool('get_interaction_image', 'View interaction image', 'View the poster image of one interaction and get its video link.', REF),
]


class ToolError(Exception):
    pass


def text(value):
    return {'type': 'text', 'text': value}


def links(row, base):
    return f"Video: {base}/library/{quote(row['v'])}\nImage: {base}/library/{quote(row['p'])}"


def search(args):
    query, limit = args.get('query'), args.get('limit', 8)
    if not isinstance(query, str) or not query.strip() or len(query) > 200:
        raise ToolError('query must be a text of 1 to 200 characters')
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ToolError('limit must be an integer from 1 to 20')
    words = list(dict.fromkeys(query.lower().split()))
    found = []
    for title, tags, rest, row in INDEX:
        hits = sum(w in title or w in tags or w in rest for w in words)
        if hits:
            found.append((hits, sum(3 * (w in title) + 2 * (w in tags) for w in words), row))
    found.sort(key=lambda x: (-x[0], -x[1]))
    exact = sum(x[0] == len(words) for x in found)
    if exact:
        found, head = found[:exact], f'{exact} interactions match every keyword.'
    elif found:
        head = 'No interaction matches every keyword. Closest partial matches:'
    else:
        return [text('No matches. Try fewer or different English keywords.')]
    return [text('\n\n'.join([head] + [
        f"{r['reference_code']} | {r['t']}\nTags: {', '.join(r['tags'])}\n{(r['d'] or '')[:300]}" for _, _, r in found[:limit]]))]


def call(name, args, base):
    if name == 'search_interactions':
        return search(args)
    row = CATALOG.get(str(args.get('reference')))
    if not row:
        raise ToolError('Unknown reference. Use search_interactions to find a ten-digit reference.')
    if name == 'get_interaction_guide':
        guide = (ROOT / 'guides/references' / row['reference_code'] / 'DESIGN.md').read_text(encoding='utf-8')
        return [text(guide + '\n\n' + links(row, base))]
    image = ROOT / 'library' / row['p']
    return [{'type': 'image', 'data': base64.b64encode(image.read_bytes()).decode(), 'mimeType': mimetypes.guess_type(image.name)[0] or 'image/png'},
            text(f"{row['reference_code']} | {row['t']}\n{links(row, base)}")]


def error(id, code, message):
    return {'jsonrpc': '2.0', 'id': id, 'error': {'code': code, 'message': message}}


def handle(message, base):
    """Return a JSON-RPC response, or None for notifications and responses."""
    if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
        return error(None, -32600, 'Invalid request')
    if 'method' not in message and ('result' in message or 'error' in message):
        return None
    method, id, params = message.get('method'), message.get('id'), message.get('params') or {}
    if not isinstance(method, str) or not isinstance(params, dict):
        return error(id, -32600, 'Invalid request')
    if 'id' not in message:
        return None
    if method == 'initialize':
        wanted = params.get('protocolVersion')
        result = {'protocolVersion': wanted if wanted in VERSIONS else VERSIONS[0], 'capabilities': {'tools': {}},
                  'serverInfo': {'name': 'open-ui', 'title': 'Open UI', 'version': '1.0.0'}, 'instructions': INSTRUCTIONS}
    elif method == 'ping':
        result = {}
    elif method == 'tools/list':
        result = {'tools': TOOLS}
    elif method == 'tools/call':
        name, args = params.get('name'), params.get('arguments') or {}
        if name not in [t['name'] for t in TOOLS] or not isinstance(args, dict):
            return error(id, -32602, 'Unknown tool or invalid arguments')
        try:
            result = {'content': call(name, args, base), 'isError': False}
        except ToolError as e:
            result = {'content': [text(str(e))], 'isError': True}
        except OSError:
            result = {'content': [text('This file is missing on the server.')], 'isError': True}
    else:
        return error(id, -32601, 'Method not found')
    return {'jsonrpc': '2.0', 'id': id, 'result': result}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    timeout = 30

    def reply(self, status, body=None, **headers):
        data = b'' if body is None else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        if data:
            self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        size = self.headers.get('Content-Length', '')
        if not size.isdigit() or int(size) > MAX_BODY:
            self.close_connection = True
            return self.reply(413 if size.isdigit() else 411)
        body = self.rfile.read(int(size))
        host = self.headers.get('Host', '')
        origin = self.headers.get('Origin')
        if origin and urlsplit(origin).netloc != host:
            return self.reply(403, error(None, -32600, 'Origin not allowed'))
        proto = 'https' if self.headers.get('X-Forwarded-Proto') == 'https' else 'http'
        base = f'{proto}://{host}'
        try:
            message = json.loads(body)
        except (ValueError, RecursionError):
            return self.reply(400, error(None, -32700, 'Parse error'))
        if isinstance(message, list):
            if not 0 < len(message) <= 10:
                return self.reply(400, error(None, -32600, 'Invalid batch'))
            result = [r for r in (handle(m, base) for m in message) if r] or None
        else:
            result = handle(message, base)
        self.reply(202 if result is None else 200, result)

    def do_GET(self):
        self.reply(405, Allow='POST')

    do_DELETE = do_GET

    def log_message(self, *args):
        pass


if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', PORT), Handler).serve_forever()
