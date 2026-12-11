"""Opt-in private outbound exports. Never scans inbound files or executes helpers.

Caller supplies authenticated Scope, operator grants, a scope-pinned client and
an atomic durable ledger. No default roots, credentials, grants or delivery lane.
Validation reduces risk; it is NOT malware detection. Ledger documents the
durable adapter contract. Remote folder privacy remains operator-controlled.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import PurePosixPath
import re
import stat
from typing import Protocol
import warnings
import wave
import xml.etree.ElementTree as ET
import zipfile


class ArtifactError(ValueError):
    """Safe reason code only; never include source paths or credentials."""


@dataclass(frozen=True)
class Scope:
    actor_id: str
    room_id: str
    owner_id: str
    job_id: str

    def __post_init__(self):
        if any(not isinstance(v, str) or not v or len(v) > 256 or
               any(ord(c) < 32 for c in v) for v in self.__dict__.values()):
            raise ArtifactError('scope_invalid')


@dataclass(frozen=True)
class Grant:
    actor_id: str
    room_id: str
    owner_id: str
    root: str

    def __post_init__(self):
        Scope(self.actor_id, self.room_id, self.owner_id, 'grant')
        _parts(self.root)


@dataclass(frozen=True)
class Limits:
    max_files: int = 8
    max_bytes: int = 10_000_000
    max_total_bytes: int = 30_000_000
    max_zip_entries: int = 512
    max_expanded_bytes: int = 30_000_000
    max_zip_ratio: int = 100
    max_pixels: int = 20_000_000
    max_audio_seconds: int = 600

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for v in self.__dict__.values()):
            raise ArtifactError('limits_invalid')


@dataclass(frozen=True)
class Artifact:
    name: str
    data: bytes
    mime: str

    @property
    def sha256(self):
        return hashlib.sha256(self.data).hexdigest()


class Ledger(Protocol):
    """reserve is atomic+durable; same key/different digest MUST conflict.

    Return new/sent/pending/ambiguous; new reserves BEFORE external effects.
    Every pre-existing non-sent state blocks retry, including across restarts.
    pending/sent/ambiguous must durably update the exact scope+key+digest.
    A crash after reserve leaves pending (operator reconciliation only).
    """
    def reserve(self, scope: Scope, key: str, digest: str) -> str: ...
    def pending(self, scope: Scope, key: str, digest: str) -> None: ...
    def sent(self, scope: Scope, key: str, digest: str) -> None: ...
    def ambiguous(self, scope: Scope, key: str, digest: str) -> None: ...


class PrivateClient(Protocol):
    scope: Scope
    def put_private(self, name: str, data: bytes, mime: str) -> None: ...
    def read_private(self, name: str, max_bytes: int) -> bytes: ...
    def post(self, message: str, **fields) -> object: ...


def _parts(path):
    if not isinstance(path, str) or not path.startswith('/') or len(path) > 4096:
        raise ArtifactError('path_invalid')
    if any(ord(c) < 32 or ord(c) == 127 for c in path) or '\\' in path:
        raise ArtifactError('path_invalid')
    parts = path.split('/')[1:]
    if not parts or any(p in ('', '.', '..') for p in parts):
        raise ArtifactError('path_invalid')
    return parts


def _snapshot(path, root, limit):
    """Walk from / using pinned directory FDs, never resolve/follow links.

    Bytes are retained in memory and are the ONLY bytes later uploaded. Detect
    concurrent writes via metadata+second bounded read; hard links fail closed.
    """
    parts, rootparts = _parts(path), _parts(root)
    if parts[:len(rootparts)] != rootparts or len(parts) <= len(rootparts):
        raise ArtifactError('root_denied')
    fd = None
    try:
        fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
        for component in parts[:-1]:
            nxt = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        source = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(source, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise ArtifactError('file_kind_denied')
            if not 0 < before.st_size <= limit:
                raise ArtifactError('file_size_denied')
            data = stream.read(limit + 1)
            stream.seek(0)
            check = stream.read(limit + 1)
            after = os.fstat(stream.fileno())
            fields = ('st_dev', 'st_ino', 'st_size', 'st_nlink', 'st_mtime_ns', 'st_ctime_ns')
            if len(data) != before.st_size or data != check or any(
                    getattr(before, k) != getattr(after, k) for k in fields):
                raise ArtifactError('file_changed')
            return data
    except OSError:
        raise ArtifactError('file_read_denied') from None
    finally:
        if fd is not None:
            os.close(fd)


def _docx(data, limits):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            entries = package.infolist()
            if (len(entries) > limits.max_zip_entries or
                len({e.filename for e in entries}) != len(entries) or
                sum(e.file_size for e in entries) > limits.max_expanded_bytes):
                raise ArtifactError('docx_expansion_denied')
            names = {e.filename for e in entries}
            if not {'[Content_Types].xml', 'word/document.xml', '_rels/.rels'} <= names:
                raise ArtifactError('docx_structure_denied')
            for entry in entries:
                name = entry.filename
                mode = entry.external_attr >> 16
                if (name.startswith('/') or '..' in PurePosixPath(name).parts or
                    '\\' in name or any(ord(c) < 32 for c in name) or
                    entry.flag_bits & 1 or stat.S_ISLNK(mode) or
                    entry.file_size > max(1, entry.compress_size) * limits.max_zip_ratio or
                    re.search(r'vba|macro|activex|embeddings', name, re.I)):
                    raise ArtifactError('docx_package_denied')
                content = package.read(entry)
                if len(content) != entry.file_size:
                    raise ArtifactError('docx_size_mismatch')
                if name.endswith(('.xml', '.rels')):
                    # Require UTF-8 XML: blocks UTF-16/32 evasions of DTD checks.
                    text = content.decode('utf-8-sig')
                    if '\x00' in text or re.search(r'<!\s*(DOCTYPE|ENTITY)|macroEnabled|vbaProject', text, re.I):
                        raise ArtifactError('docx_active_content_denied')
                    node = ET.fromstring(text)
                    if name.endswith('.rels') and any(
                            n.attrib.get('TargetMode', '').lower() == 'external'
                            for n in node.iter()):
                        raise ArtifactError('docx_external_relationship_denied')
    except ArtifactError:
        raise
    except (ValueError, UnicodeError, zipfile.BadZipFile, RuntimeError, ET.ParseError, NotImplementedError):
        raise ArtifactError('docx_invalid') from None
    return data, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', '.docx'


def _pdf(data):
    # Optional decoder: unavailable means denied, never header-only acceptance.
    if not data.startswith(b'%PDF-') or not data.rstrip().endswith(b'%%EOF'):
        raise ArtifactError('pdf_invalid')
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ArtifactError('pdf_decoder_unavailable') from None
    try:
        # Conservatively deny opaque/compressed objects and active features.
        # This intentionally rejects many normal optimized PDFs; no decompression
        # bomb or parser's unbounded compressed-stream expansion is permitted.
        if b'#' in data or re.search(rb'/Filter\b|/ObjStm\b|/JavaScript\b|/JS\b|/OpenAction\b|/AA\b|/Launch\b|/EmbeddedFile\b|/RichMedia\b|/XFA\b', data):
            raise ArtifactError('pdf_active_or_compressed_denied')
        reader = PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted or not 0 < len(reader.pages) <= 300:
            raise ArtifactError('pdf_structure_denied')
        seen = set()
        def walk(obj, depth=0):
            if depth > 40 or len(seen) > 20000:
                raise ArtifactError('pdf_complexity_denied')
            if hasattr(obj, 'get_object'):
                obj = obj.get_object()
            if id(obj) in seen:
                return
            seen.add(id(obj))
            if isinstance(obj, dict):
                for key, value in obj.items():
                    if str(key) in {'/JS', '/JavaScript', '/AA', '/OpenAction', '/Launch', '/EmbeddedFiles', '/EF', '/XFA', '/RichMedia', '/Filter', '/ObjStm', '/A', '/URI', '/GoToR', '/SubmitForm', '/ImportData', '/AcroForm'}:
                        raise ArtifactError('pdf_active_or_compressed_denied')
                    walk(value, depth + 1)
            elif isinstance(obj, (list, tuple)):
                for value in obj:
                    walk(value, depth + 1)
        walk(reader.trailer)
    except ArtifactError:
        raise
    except Exception:
        raise ArtifactError('pdf_invalid') from None
    return data, 'application/pdf', '.pdf'


def _content(data, suffix, limits):
    if suffix == '.docx':
        return _docx(data, limits)
    if suffix == '.pdf':
        return _pdf(data)
    if suffix in {'.png', '.jpg', '.jpeg', '.webp', '.gif'}:
        try:
            from PIL import Image
        except ImportError:
            raise ArtifactError('image_decoder_unavailable') from None
        expected = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.webp': 'WEBP', '.gif': 'GIF'}[suffix]
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error')
                with Image.open(io.BytesIO(data)) as image:
                    if image.format != expected or image.width * image.height > limits.max_pixels:
                        raise ArtifactError('image_size_or_type_denied')
                    image.verify()
                with Image.open(io.BytesIO(data)) as image:
                    image.seek(0)
                    image.load()
                    output = io.BytesIO()
                    image.convert('RGB').save(output, format='PNG')
                    result = output.getvalue()
                    if len(result) > limits.max_bytes:
                        raise ArtifactError('image_size_denied')
                    return result, 'image/png', '.png'
        except ArtifactError:
            raise
        except Exception:
            raise ArtifactError('image_invalid') from None
    if suffix == '.wav':
        try:
            with wave.open(io.BytesIO(data)) as audio:
                channels, width, rate, frames, _, _ = audio.getparams()
                if (channels not in (1, 2) or width not in (1, 2, 3, 4) or
                    not 8000 <= rate <= 192000 or not 0 < frames <= rate * limits.max_audio_seconds):
                    raise ArtifactError('audio_limits_denied')
                samples = audio.readframes(frames + 1)
                if len(samples) != frames * channels * width:
                    raise ArtifactError('audio_truncated')
                output = io.BytesIO()
                with wave.open(output, 'wb') as clean:
                    clean.setparams((channels, width, rate, frames, 'NONE', 'not compressed'))
                    clean.writeframes(samples)
                return output.getvalue(), 'audio/wav', '.wav'
        except ArtifactError:
            raise
        except (wave.Error, EOFError, ValueError):
            raise ArtifactError('audio_invalid') from None
    raise ArtifactError('type_denied')


class ArtifactPublisher:
    def __init__(self, grants, client: PrivateClient, ledger: Ledger, *, marker='MEDIA:', limits=Limits()):
        if not re.fullmatch(r'[A-Z][A-Z0-9_]{0,31}:', marker):
            raise ArtifactError('marker_invalid')
        self.grants, self.client, self.ledger = tuple(grants), client, ledger
        self.marker, self.limits = marker, limits

    def prepare(self, message: str, scope: Scope):
        if not isinstance(message, str) or len(message) > 100000:
            raise ArtifactError('message_size_denied')
        ready, text, total = [], [], 0
        for line in message.splitlines():
            if not line.lstrip().startswith(self.marker):
                text.append(line)
                continue
            if not line.startswith(self.marker):
                raise ArtifactError('marker_invalid')
            raw = line[len(self.marker):].strip()
            parts = _parts(raw)
            matches = [g for g in self.grants if
                       (g.actor_id, g.room_id, g.owner_id) == (scope.actor_id, scope.room_id, scope.owner_id)
                       and parts[:len(_parts(g.root))] == _parts(g.root)]
            if len(matches) != 1:
                raise ArtifactError('grant_denied')
            if len(ready) >= self.limits.max_files:
                raise ArtifactError('artifact_count_denied')
            data = _snapshot(raw, matches[0].root, self.limits.max_bytes)
            data, mime, suffix = _content(data, PurePosixPath(raw).suffix.lower(), self.limits)
            total += len(data)
            if total > self.limits.max_total_bytes:
                raise ArtifactError('artifact_total_denied')
            stem = re.sub(r'[^A-Za-z0-9_-]', '_', PurePosixPath(raw).stem)[:60].strip('_') or 'export'
            ready.append(Artifact(stem + suffix, data, mime))
        return '\n'.join(text).strip(), tuple(ready)

    def publish(self, message: str, scope: Scope, delivery_id: str, **post_fields):
        allowed_fields = {'reply_to', 'thread_title', 'thread_id', 'silent', 'reference_id'}
        if set(post_fields) - allowed_fields:
            raise ArtifactError('post_fields_invalid')
        for key, value in post_fields.items():
            if ((key in {'reply_to', 'thread_id'} and (type(value) is not int or value < 0)) or
                (key == 'silent' and type(value) is not bool) or
                (key in {'thread_title', 'reference_id'} and
                 (not isinstance(value, str) or len(value) > (200 if key == 'thread_title' else 128)))):
                raise ArtifactError('post_fields_invalid')
        if scope != self.client.scope:
            raise ArtifactError('client_scope_denied')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', delivery_id):
            raise ArtifactError('delivery_id_invalid')
        text, ready = self.prepare(message, scope)  # ALL validation before reserve/upload
        if len(text) > 26000:
            raise ArtifactError('message_size_denied')
        manifest = [scope.__dict__, text, post_fields, [(a.name, a.sha256) for a in ready]]
        digest = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        state = self.ledger.reserve(scope, delivery_id, digest)
        if state == 'sent':
            return {'state': 'sent', 'duplicate': True}
        if state != 'new':
            raise ArtifactError('delivery_needs_review')
        try:
            self.ledger.pending(scope, delivery_id, digest)
            names = []
            # Names are not original paths and are isolated by exact delivery scope.
            prefix = hashlib.sha256(json.dumps([scope.__dict__, delivery_id], sort_keys=True).encode()).hexdigest()[:24]
            for i, artifact in enumerate(ready):
                name = f'{prefix}-{i}-{artifact.name}'
                self.client.put_private(name, artifact.data, artifact.mime)
                check = self.client.read_private(name, self.limits.max_bytes)
                if not isinstance(check, bytes) or hashlib.sha256(check).hexdigest() != artifact.sha256:
                    raise ArtifactError('artifact_readback_mismatch')
                names.append(name)
            # No public share/link API. These files remain owner-private.
            if names:
                text += '\n\nSaved in your private Nextcloud Files:\n' + '\n'.join(names)
            receipt = self.client.post(text, **post_fields)
            if (not isinstance(receipt, dict) or
                type(receipt.get('message_id')) is not int or receipt['message_id'] <= 0):
                raise ArtifactError('post_receipt_unconfirmed')
            self.ledger.sent(scope, delivery_id, digest)
            return {'state': 'sent', 'duplicate': False, 'files': tuple(names),
                    'receipt': receipt, 'message': text}
        except BaseException:
            # Includes cancellation; a failed ledger write still leaves reservation.
            try:
                self.ledger.ambiguous(scope, delivery_id, digest)
            except Exception:
                pass
            raise
