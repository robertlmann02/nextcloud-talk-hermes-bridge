"""Talk boundary. Only one successful terminal result is displayable."""
import json
import re

FAILURE = ''


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate field')
    return result


def final_text(stdout, request=""):
    answer = None
    for line in stdout.split('\n'):
        if not line.strip():
            continue
        if answer is not None:
            return FAILURE
        if not line.lstrip().startswith('{'):
            continue  # native approval UI, never answer text
        try:
            event = json.loads(line, object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            return FAILURE
        if event.get('type') != 'result':
            continue
        code, answer = event.get('exit_code'), event.get('text')
        if (type(code) is not int or code != 0 or event.get('error') or event.get('failed') or event.get('cancelled') or event.get('interrupted')
                or event.get('needs_review') or event.get('completed') is False
                or not isinstance(answer, str) or not answer.strip()):
            return FAILURE
    allow_diff = bool(re.search(r'(?i)\b(?:show|send|give|include|return|provide|print)\b.{0,32}\b(?:diffs?|patch(?:es)?)\b', request))
    return _visible(answer, allow_diff) if answer else FAILURE


def _visible(answer, allow_diff):
    # Treat ordinary fenced source and inline literals as data, not UI.
    lines = answer.splitlines(keepends=True)
    out, hidden, fence, omit = [], None, None, False
    for i, line in enumerate(lines):
        s = line.strip()
        if fence:
            if not omit:
                out.append(line)
            if s.startswith(fence) and not s.strip(fence[0]):
                fence = None
            continue
        start = re.match(r'(`{3,}|~{3,})\s*([\w-]*)', s)
        if start and not hidden:
            fence = start[1]
            omit = not allow_diff and (start[2].lower() in {'diff', 'patch', 'udiff', 'unified-diff'} or
                    (i+1 < len(lines) and lines[i+1].strip().startswith(('diff --git ', '*** Begin Patch'))))
            if not omit:
                out.append(line)
            continue
        if hidden == 'patch':
            if s == '*** End Patch':
                hidden = None
            continue
        if not hidden:
            if re.fullmatch(r'(?:still )?working[.…!]*', s, re.I):
                continue
            if not allow_diff and s == '*** Begin Patch':
                hidden = 'patch'
                continue
            if not allow_diff and (s.startswith(('diff --git ', '@@ -')) or
                    (s.startswith('--- ') and i+1 < len(lines) and lines[i+1].lstrip().startswith('+++ '))):
                break
        pos = 0
        for tag in re.finditer(r'`[^`\n]*`|<(/?)(think|thinking|reasoning|analysis|interim|progress|tool_call|tool_result)\b[^>]*>', line, re.I):
            if tag[1] is None:
                continue
            if not hidden:
                if tag[1]:
                    return FAILURE
                out.append(line[pos:tag.start()])
                hidden = tag[2].lower()
            elif tag[1] and tag[2].lower() == hidden:
                hidden = None
                pos = tag.end()
        if not hidden:
            out.append(line[pos:])
    text = ''.join(out).strip('\r\n')
    return text if text.strip() else FAILURE


class ResultBuffer:
    """Discard JSONL deltas as they arrive; never parse a truncated tail as a result."""
    def __init__(self, limit):
        self.limit = limit
        self.total = 0
        self.line = bytearray()
        self.result = ''
        self.invalid = False

    def append(self, data):
        self.total += len(data)
        pieces = data.split(b'\n')
        for i, part in enumerate(pieces):
            if self.invalid:
                return
            self.line.extend(part)
            if len(self.line) > 12*self.limit + 65536:
                self.invalid = True
                return
            if i < len(pieces)-1:
                self._finish()

    def _finish(self):
        line = self.line.strip()
        self.line.clear()
        if not line:
            return
        if self.result:
            self.invalid = True
        elif line.startswith(b'{'):
            try:
                raw = line.decode('utf-8')
                event = json.loads(raw, object_pairs_hook=_unique)
                if event.get('type') == 'result':
                    if not isinstance(event.get('text'), str) or len(event['text']) > self.limit:
                        self.invalid = True
                        return
                    event['text'].encode('utf-8')
                    self.result = raw
            except (ValueError, RecursionError):
                self.invalid = True

    def text(self):
        self._finish()
        return '' if self.invalid else self.result


class ApprovalScan:
    """Never interpret streamed tool data or model text as native prompts."""
    def __init__(self):
        self.markers = ('DANGEROUS COMMAND:',)
        self.ui = ''
        self.in_event = False
        self.at_start = True

    def feed(self, chunk):
        parts = chunk.split('\n')
        for i, part in enumerate(parts):
            if i < len(parts) - 1:
                part += '\n'
            if self.at_start and part.strip():
                self.in_event = part.lstrip().startswith('{')
                self.at_start = False
                if self.in_event:
                    self.ui = ''
            if not self.in_event:
                self.ui = (self.ui + part)[-16384:]
            if part.endswith('\n'):
                self.at_start = True
                self.in_event = False
        pos = max(self.ui.rfind(marker) for marker in self.markers)
        if pos >= 0 and re.search(r'Choice \[[^\]\r\n]{1,32}\]', self.ui[pos:]):
            prompt, self.ui = self.ui[pos:], ''
            self.at_start = True
            return prompt
        return ''
