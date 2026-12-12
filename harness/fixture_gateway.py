"""Loopback-only scripted OpenAI route for adapter qualification."""
from contextlib import contextmanager
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading

ROUTES = frozenset({'/v1/responses', '/v1/chat/completions', '/v1/embeddings'})
MAX_REQUEST = 1024 * 1024


@contextmanager
def fixture_gateway(capability, responder, *, listener=None):
    """Serve deterministic responses; responder(path, object) must not call a provider."""
    if not isinstance(capability, str) or len(capability) < 24 or not callable(responder):
        raise ValueError('A distinct capability and fixture responder are required')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            status = 400
            result = {'error': 'invalid fixture request'}
            if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + capability):
                status, result = 401, {'error': 'unauthorized'}
            elif self.path not in ROUTES:
                status, result = 404, {'error': 'unknown route'}
            else:
                try:
                    length = int(self.headers.get('Content-Length', '-1'))
                    if not 0 <= length <= MAX_REQUEST:
                        raise ValueError('invalid length')
                    request = json.loads(self.rfile.read(length))
                    if not isinstance(request, dict):
                        raise ValueError('expected object')
                    result = responder(self.path, request)
                    if not isinstance(result, dict):
                        raise ValueError('expected fixture object')
                    status = 200
                except (ValueError, TypeError, UnicodeError):
                    status, result = 400, {'error': 'invalid fixture request'}
            data = json.dumps(result).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    if listener is None:
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    else:
        if (not isinstance(listener, socket.socket)
                or listener.family != socket.AF_INET
                or listener.type != socket.SOCK_STREAM
                or listener.getsockname()[0] != '127.0.0.1'
                or listener.getsockname()[1] == 0):
            raise ValueError('Expected a bound IPv4 loopback socket')
        server = ThreadingHTTPServer(listener.getsockname(), Handler, bind_and_activate=False)
        server.socket.close()
        server.socket = listener.dup()
        try:
            server.socket.listen(server.request_queue_size)
        except BaseException:
            server.server_close()
            raise
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()
        if thread.is_alive():
            raise RuntimeError('fixture gateway did not stop')
