"""Shared bounded, fail-closed media I/O. No ambient HTTP auth or proxies."""
from __future__ import annotations

import http.client
from contextlib import suppress
import ipaddress
import json
import os
from pathlib import Path
import selectors
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit


def env_int(name, default, maximum):
    try:
        return max(1, min(maximum, int(os.environ.get(name, default))))
    except (ValueError, TypeError):
        return default


def enabled(name):
    return os.environ.get(name, '').lower() in {'1', 'true', 'yes', 'on'}


def _discard(path):
    if path:
        with suppress(OSError):
            path.unlink(missing_ok=True)


def file_info(params):
    if not isinstance(params, dict):
        return {}
    if isinstance(params.get('file'), dict):
        return params['file']
    return next((v for v in params.values() if isinstance(v, dict) and v.get('type') == 'file'), {})


def cache_file(directory, suffix):
    directory = Path(directory).expanduser()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    # mkstemp creates unpredictable, exclusive 0600 files, never display-name paths.
    fd, name = tempfile.mkstemp(prefix='talk-', suffix=suffix, dir=directory)
    return os.fdopen(fd, 'wb'), Path(name)


def _open_source(src):
    """Open an absolute source without following symlinks in any component."""
    path = Path(src)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('unsafe source')
    parent = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        return os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    finally:
        os.close(parent)


_PRIVILEGED_READER = '''import os, stat, sys
from pathlib import Path
path = Path(sys.argv[1])
limit = int(sys.argv[2])
if not path.is_absolute() or '..' in path.parts:
    raise SystemExit(1)
parent = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
for part in path.parts[1:-1]:
    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    os.close(parent)
    parent = child
fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
os.close(parent)
st = os.fstat(fd)
if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= limit:
    raise SystemExit(1)
with os.fdopen(fd, 'rb') as source:
    remaining = limit + 1
    while remaining:
        chunk = source.read(min(65536, remaining))
        if not chunk:
            break
        sys.stdout.buffer.write(chunk)
        remaining -= len(chunk)
'''


def copy_local(src, directory, suffix, limit, privileged=False):
    dst = None
    try:
        fd = _open_source(src)
        with os.fdopen(fd, 'rb') as source:
            st = os.fstat(source.fileno())
            if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= limit:
                return None
            target, dst = cache_file(directory, suffix)
            with target:
                remaining = limit + 1
                while remaining:
                    chunk = source.read(min(65536, remaining))
                    if not chunk:
                        break
                    target.write(chunk)
                    remaining -= len(chunk)
                if remaining == 0:
                    raise ValueError('too large')
        return dst
    except PermissionError:
        _discard(dst)
        if not privileged:
            return None
        # Preserve optional passwordless local-data access, never unbounded cp.
        raw = bounded_command(['sudo', '-n', 'python3', '-I', '-c', _PRIVILEGED_READER, str(src), str(limit)], timeout=30, limit=limit)
        if not raw:
            return None
        try:
            target, dst = cache_file(directory, suffix)
            with target:
                target.write(raw)
            return dst
        except OSError:
            _discard(dst)
            return None
    except (OSError, ValueError):
        _discard(dst)
        return None


def bounded_command(argv, *, timeout=30, limit=65536, env=None):
    """Bound stdout in memory and runtime; never capture/log stderr or argv errors."""
    proc = None
    completed = False
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=env, start_new_session=True)
        deadline = time.monotonic() + timeout
        data = bytearray()
        with selectors.DefaultSelector() as poll:
            poll.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not poll.select(remaining):
                    return None
                chunk = os.read(proc.stdout.fileno(), min(65536, limit + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > limit:
                    return None
        if proc.wait(timeout=max(.01, deadline - time.monotonic())) != 0:
            return None
        completed = True
        return bytes(data)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    finally:
        if proc:
            if not completed:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
            proc.wait()
            if proc.stdout:
                proc.stdout.close()


def _origin(url):
    if any(ord(c) < 33 or ord(c) == 127 for c in url) or '\\' in url:
        raise ValueError('invalid URL')
    p = urlsplit(url)
    if p.scheme not in {'https', 'http'} or not p.hostname or p.username is not None or p.password is not None:
        raise ValueError('invalid origin')
    if p.fragment:
        raise ValueError('fragment')
    port = p.port
    if port is not None and not 1 <= port <= 65535:
        raise ValueError('invalid port')
    return p.scheme, p.hostname.lower(), port if port is not None else (443 if p.scheme == 'https' else 80)


def _resolve_addresses(host, port, timeout):
    # libc DNS resolution has no portable Python timeout. Isolate it in a
    # bounded child so a stalled resolver cannot exhaust bridge worker threads.
    script = ('import json,socket,sys; '
              'print(json.dumps(socket.getaddrinfo(sys.argv[1],int(sys.argv[2]),type=socket.SOCK_STREAM)))')
    raw = bounded_command([sys.executable, '-I', '-c', script, host, str(port)], timeout=timeout, limit=65536)
    if raw is None:
        raise ValueError('DNS unavailable')
    return json.loads(raw)


def _download_target(url, timeout=30):
    origin = _origin(url)
    configured = os.environ.get('TALK_MEDIA_ALLOWED_ORIGINS')
    origins = configured.split(',') if configured is not None else [os.environ.get('NEXTCLOUD_URL', '')]
    allowed = set()
    for item in origins:
        item = item.strip()
        if item:
            # An administrator may use NEXTCLOUD_URL with a subdirectory;
            # explicit allowlist entries must be origins, not path patterns.
            if configured is not None and (urlsplit(item).path not in {'', '/'} or urlsplit(item).query):
                raise ValueError('not an origin')
            allowed.add(_origin(item))
    if origin not in allowed:
        raise ValueError('untrusted origin')
    _, host, port = origin
    addresses = _resolve_addresses(host, port, timeout)
    if not addresses:
        raise ValueError('no addresses')
    for _, _, _, _, addr in addresses:
        ip = ipaddress.ip_address(addr[0].split('%')[0])
        # Even private-origin opt-in never grants metadata/link-local/unspecified access.
        if ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
            raise ValueError('unsafe address')
        if not ip.is_global and not enabled('TALK_MEDIA_ALLOW_PRIVATE_ORIGINS'):
            raise ValueError('private address')
    return origin, addresses[0]


def download_media(url, directory, suffix, limit):
    """Download only opt-in exact origins, pinned to validated DNS. No redirects."""
    if not enabled('TALK_MEDIA_DOWNLOAD_ENABLED') or not url:
        return None
    dst = conn = None
    try:
        timeout = env_int('TALK_MEDIA_DOWNLOAD_TIMEOUT', 30, 120)
        deadline = time.monotonic() + timeout
        (scheme, host, port), (family, socktype, proto, _, address) = _download_target(url, timeout)
        address = tuple(address)
        remaining_time = deadline - time.monotonic()
        if remaining_time <= 0:
            return None
        # Pin the connect address: no second DNS lookup / rebinding window.
        sock = socket.socket(family, socktype, proto)
        def abort_request():
            # A socket timeout alone is an idle timeout: slow-drip headers could
            # otherwise keep getresponse() alive indefinitely.
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
        watchdog = threading.Timer(remaining_time, abort_request)
        watchdog.daemon = True
        watchdog.start()
        try:
            sock.settimeout(remaining_time)
            sock.connect(address)
            if scheme == 'https':
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False)
                sock.do_handshake()
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
            conn.sock = sock
            p = urlsplit(url)
            target_path = (p.path or '/') + ('?' + p.query if p.query else '')
            conn.request('GET', target_path,
                         headers={'User-Agent': 'nextcloud-talk-hermes-bridge/media', 'Accept-Encoding': 'identity'})
            response = conn.getresponse()
            if response.status != 200 or response.getheader('Content-Encoding', 'identity').lower() != 'identity':
                return None
            length = response.getheader('Content-Length')
            if length is not None and not 0 < int(length) <= limit:
                return None
            target, dst = cache_file(directory, suffix)
            total = 0
            with target:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError()
                    sock.settimeout(remaining)
                    chunk = response.read1(min(65536, limit + 1 - total))
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > limit:
                        raise ValueError('too large')
                    target.write(chunk)
            if not total or (length is not None and total != int(length)):
                raise ValueError('incomplete')
            result, dst = dst, None
            return result
        finally:
            watchdog.cancel()
            sock.close()
    except Exception:
        # No URLs, signed tokens, response bodies, or credentials in errors.
        return None
    finally:
        if conn:
            with suppress(OSError):
                conn.close()
        _discard(dst)
