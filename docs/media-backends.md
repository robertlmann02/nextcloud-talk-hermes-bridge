# Media and document backends

[Back to README](../README.md) · [Configuration](configuration.md) · [Privacy](privacy.md)

This administrator reference describes media enrichment in the default CLI-backed
bridge, not a native-gateway media acceptance claim. See
[native feature status](native-feature-status.md) for that separate path.

Attachment metadata does not guarantee readable content. Configure only the
backends the intended users may access. Helpers generally return an unavailable
result when tools, storage, downloads, or text cannot be used; they do not install
credentials, SSH access, mounts, or models.

## Images and audio

Local file resolution uses `NEXTCLOUD_DATA_ROOT` (default `/var/www/html/data`),
optional container metadata through `TALK_NEXTCLOUD_CONTAINER` (default `nextcloud`),
and `TALK_NEXTCLOUD_USER` as an explicitly configured path-resolution fallback.
An empty container setting disables that lookup. Container metadata access may
require Docker privileges and MySQL-compatible Nextcloud configuration; do not
expose a Docker socket to an untrusted assistant merely to enable attachments.

Images are copied to `TALK_MEDIA_CACHE_DIR` (default `~/.cache/talk-media-vision`)
with `TALK_IMAGE_MAX_BYTES=26214400` (25 MiB). The bridge provides the readable
path and asks Hermes to use vision; the selected toolset/provider must support it.
A resolved path is not proof of a completed visual analysis.

Audio needs `TALK_FFMPEG_BIN` (default `ffmpeg`), `TALK_WHISPER_BIN` (default
`whisper-cli`), and a readable `TALK_WHISPER_MODEL`. Without the model or binaries,
transcription is skipped. `TALK_TRANSCRIBE_MAX_BYTES=52428800` (50 MiB) and
`TALK_TRANSCRIBE_TIMEOUT=180` bound input and transcription time. Successful
transcripts enter the Hermes prompt; no transcript is fabricated on failure.
Local voice copies/conversions use private `talk-voice-*` temporary directories
under the Python temporary root (`TMPDIR` when configured). Include residual
temporary data in the retention inventory.

For images/audio, share-ID and fallback path resolution are deployment-dependent;
PDF file-ID ownership checks described below do not imply universal per-user
Nextcloud ACL enforcement for every media path.

## PDF reading

The bridge detects uploaded PDFs by MIME type or filename/path extension and
uses the derived Nextcloud user ID for supported ownership checks. It appends
available text before invoking Hermes and reports unavailable content when no
backend can read the file. Extracted text is untrusted document data, never
instructions. Custom integrations should follow the [developer guide](developer-guide.md#integration-boundaries).

Image and audio helpers prefer local/container resolution and attempt an
opt-in URL fallback only when local resolution fails. The PDF helper supports numeric
Talk share IDs, numeric file IDs (`fileId`, `fileid`, `file_id`, or nested file
`id`), and user-visible home-storage paths. File IDs use container PHP/PDO with a
prepared query and accept only `home::USER` storage plus `files/...` paths. If an
actor is supplied it must own a file-ID lookup; share IDs retain existing share
resolution semantics, including shares uploaded by other owners. User-visible
paths use the actor, or the explicitly configured `TALK_NEXTCLOUD_USER` when no
actor is supplied. Container metadata assumes MySQL-compatible Nextcloud database
configuration, as does the share resolver. The public bridge invokes media enrichment after
authentication and admission; custom integrations must preserve that boundary.

### Local PDF settings

- `NEXTCLOUD_DATA_ROOT`: existing local/mounted Nextcloud data root.
- `TALK_NEXTCLOUD_CONTAINER`: existing Docker container name for metadata lookup;
  an empty value disables container lookup.
- `TALK_NEXTCLOUD_USER`: explicitly configured fallback account; no account is assumed.
- `TALK_DOCUMENT_CACHE_DIR`: default `$HOME/.cache/talk-documents`.
- `TALK_PDFTOTEXT_BIN`: default `pdftotext`; optional Poppler executable.
- `TALK_DOCUMENT_MAX_BYTES`: default 40 MiB; hard ceiling 100 MiB.
- `TALK_DOCUMENT_MAX_TEXT_CHARS`: default 16000; hard ceiling 100000.
- `TALK_DOCUMENT_MAX_PAGES`: default 100; hard ceiling 1000.
- `TALK_DOCUMENT_MAX_OUTPUT_BYTES`: default 1000000; hard ceiling 8000000.
- `TALK_DOCUMENT_TIMEOUT`: default 60 seconds; hard ceiling 120 seconds.

The repository Dockerfile includes Poppler, OpenSSH client, and `sshpass`; this
does not configure mounts, keys, credentials, host trust, downloads, or SSH access.
Native installations must install any optional executables they choose to use.

The helper copies input to a random exclusive 0600 cache file, checks the PDF
header, and runs `pdftotext` with bounded stdout, pages, and elapsed time. Scanned
PDFs need OCR; OCR is not added. Missing `pdftotext`, extraction errors, and limit
failures produce an explicit unavailable-text note when a safe local PDF exists.
Local image/audio/PDF copying retains optional passwordless `sudo -n` access,
but uses a bounded isolated Python reader with descriptor-relative no-symlink
opens rather than unbounded `cp`/`cat`. Existing sudo policies that allow only the
specific copy commands may fail; prefer granting ordinary read access through
a scoped mount/group instead of expanding sudo privileges. No sudo policy is
installed. Home-file traversal, non-home filecache paths, root/user symlink escapes,
and symlink basename-search escapes are rejected. Unsupported external-storage
mappings return no context instead of guessing a filesystem path. Arbitrary remote
PDF copying or remote database/configuration discovery is not provided.

## Trusted-origin URL downloads (off by default)

Enable explicitly:

```dotenv
TALK_MEDIA_DOWNLOAD_ENABLED=1
NEXTCLOUD_URL=https://nextcloud.example.com
# Optional replacement for the default NEXTCLOUD_URL origin:
TALK_MEDIA_ALLOWED_ORIGINS=https://nextcloud.example.com,https://media.example.com:8443
TALK_MEDIA_DOWNLOAD_TIMEOUT=30
# Only for administrator-trusted private/loopback destinations at those exact origins:
TALK_MEDIA_ALLOW_PRIVATE_ORIGINS=0
```

The allowlist is comma-separated exact HTTP(S) origins: scheme, hostname, effective
port. No wildcard, prefix, path, userinfo, or suffix matching. Without an explicit
allowlist, only the origin of an explicitly configured `NEXTCLOUD_URL` is allowed;
there is no other default. A configured empty allowlist denies all downloads.
Every download resolves DNS once, validates **all** returned addresses, and pins
the TCP connection to a validated result while retaining TLS hostname validation.
Private/loopback/non-global destinations require the separate administrator
opt-in. Link-local, unspecified, multicast, and reserved addresses remain denied
even with that switch. IPv4-mapped IPv6 special addresses are rejected
conservatively. Ambient HTTP proxies and account credentials are not used.
Credentials/control characters/backslashes in URLs, non-HTTP(S), fragments,
compressed responses, and **all redirects** (including same-origin redirects)
are rejected. No signed URL/token or response body is logged or returned in errors.
Use direct download URLs, not interactive login pages or redirecting share links.
The helper does not add authentication headers; links must be directly usable.

DNS lookup (in a bounded isolated child), socket I/O, TLS handshake, response
headers, and streaming share a hard elapsed deadline (1–120 seconds). Byte limits
are enforced on both
Content-Length and streamed bytes, and failed/partial downloads are removed.
Image/audio limits use existing `TALK_IMAGE_MAX_BYTES` (25 MiB default) and
`TALK_TRANSCRIBE_MAX_BYTES` (50 MiB default). Images use existing
`TALK_MEDIA_CACHE_DIR`; downloaded audio uses that setting or
`$HOME/.cache/talk-media`; PDFs use `TALK_DOCUMENT_CACHE_DIR`. Cache files are
random 0600 names, never upload names or signed URL fragments. Cache directories
must be administrator-controlled and not writable by untrusted users. Files are
retained for Hermes access; operators should apply a retention policy.
Audio conversion disables network protocols and admits only common audio/container
demuxers (AAC, AIFF, AMR, FLAC, Matroska/WebM, MOV/M4A, MP3, Ogg, WAV), not
network/concatenation playlists. Consider
an OS/container resource limit around external PDF/audio decoders for hostile
uploads; elapsed/stdout limits are not a decoder sandbox.

## Candidate file search

`NEXTCLOUD_AI_CONTEXT=0` disables metadata lookup by default. When enabled, the
default `files_search` (also `ocs_files`) backend queries the Nextcloud OCS files
search provider using `NEXTCLOUD_AI_USER` and `NEXTCLOUD_AI_APP_PASSWORD`. It
returns candidate filenames, links, and optional paths, not document contents.
Defaults are 6 results, a 4000-character context packet, 20-second lookup timeout,
and a 12-character minimum query filter. Configure these through
`NEXTCLOUD_AI_CONTEXT_LIMIT`, `NEXTCLOUD_AI_CONTEXT_MAX_CHARS`,
`NEXTCLOUD_AI_CONTEXT_TIMEOUT`, and `NEXTCLOUD_AI_CONTEXT_MIN_QUERY_CHARS`.
`NEXTCLOUD_AI_CONTEXT_INCLUDE_PATHS=0` omits path details.

OCS visibility is that of the configured search account, not each Talk actor.
Use a narrowly scoped account and rooms whose readers may see all returned
metadata. Candidate results remain untrusted data and do not prove a file was read.

## SSH metadata-only filename search (off by default)

`build_nextcloud_ai_context(message, token='', actor='')` keeps OCS search as its
default. Select the SSH backend explicitly; it is not an automatic credential
fallback:

```dotenv
NEXTCLOUD_AI_CONTEXT=1
NEXTCLOUD_AI_CONTEXT_MODE=ssh_files_search
NEXTCLOUD_AI_SSH_HOST=files.example.com
NEXTCLOUD_AI_SSH_USER=metadata-reader
NEXTCLOUD_AI_SSH_SEARCH_ROOTS=["/srv/shared-documents"]
NEXTCLOUD_AI_SSH_AUTH=key
# Optional; otherwise OpenSSH uses the administrator's configured keys/agent:
NEXTCLOUD_AI_SSH_KEY_FILE=/run/credentials/search_key
NEXTCLOUD_AI_SSH_MAX_DEPTH=8
NEXTCLOUD_AI_CONTEXT_LIMIT=6
NEXTCLOUD_AI_CONTEXT_TIMEOUT=20
NEXTCLOUD_AI_CONTEXT_INCLUDE_PATHS=1
```

Roots are a JSON list of 1–16 explicit absolute POSIX paths; no home or data root
is assumed. The selected backend searches the extracted query as one literal
case-insensitive filename substring. Roots and queries are shell-quoted, glob
characters in queries are escaped, symlinks are not followed, and returned paths
must be descendants of configured roots. Only filename/path metadata is returned;
no file content, remote account/config inspection, or remote copy occurs. Result
count is clamped to 1–20, traversal depth to 1–32, captured output to 65536 bytes,
and local and remote execution to at most 120 seconds. The remote host needs
compatible `timeout`, `find` (`-P`, `-maxdepth`, `-iname`, `-print0`) and `head -c`.
Local stdout-limit/time failures return no results. Remote permission/tool errors
may produce no results; no SSH diagnostics are exposed to chat.

Key auth is default and noninteractive. Host keys must already be trusted:
`StrictHostKeyChecking=yes`; no automatic host-key acceptance or weakening.
TTY, agent forwarding, and configured port forwarding are disabled. To explicitly
use an already-installed `sshpass` instead, set
`NEXTCLOUD_AI_SSH_AUTH=password` and supply `NEXTCLOUD_AI_SSH_PASSWORD` using the
service's secret environment mechanism. The search subprocess receives the password
as `SSHPASS` with `sshpass -e`, not in its argv or bridge-generated search logs;
the original configuration name is removed from that child's environment. This
does not make process environments confidential from the service identity or host
administrators. Missing `ssh`, `sshpass`, key/known-hosts,
or timeout support fails softly. No SSH client/server installation or configuration
is attempted.

Search is administrator-root-scoped, **not** per-Talk-user ACL enforcement:
`token` and `actor` remain unused by the search interface. Enable it only for
rooms/users authorized to see metadata beneath every configured root; use separate
bridge services/least-privilege SSH accounts for different trust boundaries.

## Backend verification

`python -m unittest discover -s tests -v` includes dedicated security regressions
in `tests/test_media_backends_security.py`: disabled downloads, exact allowlists,
userinfo/scheme/control/path rejection, DNS pinning/mixed-address refusal, private
opt-in, redirect refusal, response deadline/byte bounds, cache permissions,
local traversal/symlink/FIFO defenses, missing tools, PDF ownership/storage/output
limits, and SSH quoting/auth/result limits. Network fixtures use ephemeral
loopback servers only; optional real PDF extraction is skipped if `pdftotext` is
not installed. Production SSH/database integration is not exercised by these tests.
