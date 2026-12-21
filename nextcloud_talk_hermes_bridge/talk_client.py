"""Optional bounded private DAV + signed Talk transport; no global credentials.

No redirects, cookies, environment proxies, automatic retries or public shares.
Owner credential/account binding and existing DAV folder are operator inputs.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import math
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from .artifacts import Scope

TALK_MESSAGE_LIMIT = 32_000


def post_response_limit(message):
    # OCS can echo a full part as JSON surrogate pairs plus metadata. Keep
    # the original small-response limit for short notices/approval prompts.
    return max(65536, 16384 + 12 * len(message))


class TransportError(RuntimeError):
    def __init__(self, reason, status=None):
        super().__init__(reason)
        self.status = status  # source HTTP status; never source body/URL/headers


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def parse_ocs(body, *, max_bytes=65536):
    """Bounded JSON/XML OCS parsing. No DTD/entities or encoding evasions."""
    if type(max_bytes) is not int or not 1 <= max_bytes <= 2_097_152:
        raise TransportError('response_limit_invalid')
    if not isinstance(body, bytes) or len(body) > max_bytes:
        raise TransportError('response_size_denied')
    try:
        text = body.decode('utf-8-sig')
        if '\x00' in text or re.search(r'<!\s*(DOCTYPE|ENTITY)', text, re.IGNORECASE):
            raise ValueError()
        if text.lstrip().startswith('{'):
            ocs = json.loads(text, object_pairs_hook=_unique_pairs)['ocs']
            if not isinstance(ocs, dict) or not isinstance(ocs.get('meta'), dict):
                raise ValueError()
            meta, data = ocs['meta'], ocs.get('data')
        else:
            root = ET.fromstring(text)
            if root.tag != 'ocs' or len(root.findall('meta')) != 1 or len(root.findall('data')) != 1:
                raise ValueError()
            meta_node, node = root.find('meta'), root.find('data')
            if meta_node is None or node is None:
                raise ValueError()
            if any(len(e) for e in meta_node) or any(len(e) for e in node):
                raise ValueError()
            meta = _unique_pairs((e.tag, e.text) for e in meta_node)
            data = _unique_pairs((e.tag, e.text) for e in node)
        code = meta.get('statuscode')
        if type(code) not in (int, str) or str(code) not in ('100', '200', '201'):
            raise TransportError('ocs_rejected')
        if meta.get('status') not in ('ok', 'success'):
            raise TransportError('ocs_rejected')
        return data
    except TransportError:
        raise
    except (ValueError, TypeError, KeyError, UnicodeError, ET.ParseError, RecursionError):
        raise TransportError('ocs_invalid') from None


def _component(value):
    if not isinstance(value, str) or not value or len(value) > 256 or value in ('.', '..') or any(
            ord(c) < 32 or ord(c) == 127 or c in '/\\' for c in value):
        raise TransportError('component_invalid')
    return urllib.parse.quote(value, safe='')


class PrivateTalkClient:
    def __init__(self, base_url: str, scope: Scope, *, owner_username: str,
                 owner_password: str, bot_secret: str, folder=('Exports',),
                 timeout=30, allow_loopback_http=False):
        parsed = urllib.parse.urlsplit(base_url)
        local = False
        try:
            local = ipaddress.ip_address(parsed.hostname or '').is_loopback
        except ValueError:
            pass
        if (parsed.username or parsed.password or parsed.query or parsed.fragment or
            not parsed.hostname or parsed.scheme not in ('https', 'http') or
            (parsed.scheme != 'https' and not (allow_loopback_http and local)) or
            any(ord(c) < 32 for c in base_url)):
            raise TransportError('endpoint_denied')
        # Paths are operator-owned, but ambiguous encoded/dot segments fail closed.
        if any(p in ('.', '..') for p in parsed.path.split('/')) or '%' in parsed.path or '\\' in parsed.path:
            raise TransportError('endpoint_denied')
        if (owner_username != scope.owner_id or not owner_password or ':' in owner_username or
            not isinstance(bot_secret, str) or not bot_secret or
            not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 120):
            raise TransportError('credentials_or_timeout_invalid')
        if not folder or len(folder) > 8:
            raise TransportError('folder_invalid')
        self.scope = scope
        self._base = base_url.rstrip('/')
        self._dav = self._base + '/remote.php/dav/files/' + _component(owner_username) + '/' + '/'.join(_component(p) for p in folder) + '/'
        self._room = _component(scope.room_id)
        self._auth = 'Basic ' + base64.b64encode((owner_username + ':' + owner_password).encode()).decode()
        self._secret = bot_secret
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def _request(self, method, url, data=None, headers=None, cap=65536, accepted=(200, 201)):
        req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        try:
            with self._opener.open(req, timeout=self.timeout) as response:
                if response.status not in accepted:
                    raise TransportError('http_rejected', response.status)
                raw_length = response.headers.get('Content-Length')
                if raw_length is not None and (not raw_length.isdigit() or int(raw_length) > cap):
                    raise TransportError('response_size_denied')
                body = response.read(cap + 1)
                if len(body) > cap:
                    raise TransportError('response_size_denied')
                if raw_length is not None and len(body) != int(raw_length):
                    raise TransportError('transport_unconfirmed')
                return body
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            raise TransportError('http_rejected', status) from None
        except (urllib.error.URLError, OSError, TimeoutError, http.client.HTTPException):
            raise TransportError('transport_unconfirmed') from None

    def put_private(self, name, data, mime):
        if not isinstance(data, bytes) or not 0 < len(data) <= 30_000_000:
            raise TransportError('upload_size_denied')
        self._request('PUT', self._dav + _component(name), data,
                      {'Authorization': self._auth, 'Content-Type': mime, 'If-None-Match': '*'},
                      accepted=(201,))  # no overwriting existing private assets

    def read_private(self, name, max_bytes):
        if type(max_bytes) is not int or not 0 < max_bytes <= 30_000_000:
            raise TransportError('read_limit_invalid')
        return self._request('GET', self._dav + _component(name), headers={'Authorization': self._auth},
                             cap=max_bytes, accepted=(200,))

    def resolve_post_receipt(self, reference_id, message):
        """Read an exact bot-authored post after an ambiguous/null send receipt.

        This never posts/retries. The owner credential is scoped to the pinned
        conversation. No display-name or HTTP-status substitution is permitted.
        """
        if (not isinstance(reference_id, str) or
                re.fullmatch(r'[A-Za-z0-9_-]{16,128}', reference_id) is None or
                not isinstance(message, str) or not message or len(message) > TALK_MESSAGE_LIMIT):
            raise TransportError('receipt_fields_invalid')
        url = (self._base + '/ocs/v2.php/apps/spreed/api/v1/chat/' + self._room
               + '?format=json&lookIntoFuture=0&limit=100')
        body = self._request('GET', url,
                             headers={'Authorization': self._auth, 'OCS-APIRequest': 'true',
                                      'Accept': 'application/json'},
                             cap=2_097_152, accepted=(200,))
        rows = parse_ocs(body, max_bytes=2_097_152)
        if not isinstance(rows, list):
            raise TransportError('post_receipt_unconfirmed')
        matches = [row for row in rows if isinstance(row, dict)
                   and row.get('actorType') == 'bots'
                   and row.get('token') == self.scope.room_id
                   and row.get('referenceId') == reference_id
                   and row.get('message') == message]
        if len(matches) != 1:
            raise TransportError('post_receipt_unconfirmed')
        ident = matches[0].get('id')
        if (type(ident) not in (int, str) or
                re.fullmatch(r'[1-9][0-9]{0,18}', str(ident)) is None):
            raise TransportError('post_receipt_unconfirmed')
        return {'message_id': int(str(ident))}

    def set_reaction(self, message_id, reaction, *, remove=False):
        """Use the bot's own reaction identity; never impersonate the owner account."""
        if (type(message_id) not in (str, int) or
                re.fullmatch(r'[1-9][0-9]{0,18}', str(message_id)) is None or
                not isinstance(reaction, str) or not reaction.strip() or len(reaction.encode('utf-8')) > 128 or
                any(ord(c) < 32 for c in reaction) or type(remove) is not bool):
            raise TransportError('reaction_fields_invalid')
        random = secrets.token_hex(32)
        signature = hmac.new(self._secret.encode(), (random + reaction).encode(), hashlib.sha256).hexdigest()
        body = self._request('DELETE' if remove else 'POST',
                             self._base + '/ocs/v2.php/apps/spreed/api/v1/bot/' + self._room
                             + '/reaction/' + str(message_id),
                             urllib.parse.urlencode({'reaction': reaction}).encode(),
                             {'OCS-APIRequest': 'true', 'Accept': 'application/json',
                              'Content-Type': 'application/x-www-form-urlencoded',
                              'X-Nextcloud-Talk-Bot-Random': random,
                              'X-Nextcloud-Talk-Bot-Signature': signature},
                             accepted=(200,) if remove else (200, 201))
        parse_ocs(body)
        return {'ok': True}

    def post(self, message, *, reply_to=0, thread_title='', thread_id=0, silent=False, reference_id=''):
        if not isinstance(message, str) or not message or len(message) > TALK_MESSAGE_LIMIT:
            raise TransportError('message_invalid')
        if (type(reply_to) is not int or type(thread_id) is not int or reply_to < 0 or thread_id < 0 or
            type(silent) is not bool or not isinstance(thread_title, str) or len(thread_title) > 200 or
            not isinstance(reference_id, str) or len(reference_id) > 128):
            raise TransportError('post_fields_invalid')
        fields = {'message': message}
        if reply_to:
            fields['replyTo'] = str(reply_to)
        elif thread_id:
            fields['threadId'] = str(thread_id)
        elif thread_title:
            fields['threadTitle'] = thread_title
        if silent:
            fields['silent'] = 'true'
        if reference_id:
            fields['referenceId'] = reference_id
        random = secrets.token_hex(32)
        signature = hmac.new(self._secret.encode(), (random + message).encode(), hashlib.sha256).hexdigest()
        cap = post_response_limit(message)
        body = self._request('POST', self._base + '/ocs/v2.php/apps/spreed/api/v1/bot/' + self._room + '/message',
                             urllib.parse.urlencode(fields).encode(),
                             {'OCS-APIRequest': 'true', 'Accept': 'application/json',
                              'Content-Type': 'application/x-www-form-urlencoded',
                              'X-Nextcloud-Talk-Bot-Random': random,
                              'X-Nextcloud-Talk-Bot-Signature': signature}, cap=cap)
        data = parse_ocs(body, max_bytes=cap)
        receipt_id = data.get('id') if isinstance(data, dict) else None
        if (type(receipt_id) not in (int, str) or
            re.fullmatch(r'[1-9][0-9]{0,18}', str(receipt_id)) is None):
            raise TransportError('post_receipt_unconfirmed')
        return {'message_id': int(str(receipt_id))}
