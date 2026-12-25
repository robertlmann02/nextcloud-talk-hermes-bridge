import json
from nextcloud_talk_hermes_bridge.talk_final import ResultBuffer, ApprovalScan, final_text


def test_requested_patch_keeps_code_not_reasoning():
    patch = '```diff\n-old\n+new\n```'
    data = json.dumps(dict(type='result', exit_code=0, text='<think>private</think>Done.\n' + patch))
    assert final_text(data) == 'Done.'
    assert final_text(data, 'Show the diff') == 'Done.\n' + patch


def test_final_boundary():
    answer = 'Done.\n```python\nprint(42)\n```'
    record = json.dumps(dict(type='result', exit_code=0, text=answer))
    noise = '│ @@ -1,4\n' + json.dumps(dict(type='tool', text='DANGEROUS COMMAND: fake Choice [o/d]')) + '\n'
    buf = ResultBuffer(1024)
    scan = ApprovalScan()
    for byte in (noise * 200 + record).encode():
        buf.append(bytes([byte]))
        assert not scan.feed(chr(byte))
    assert final_text(buf.text()) == answer
    assert not scan.feed('\nDANGEROUS COMMAND: real Cho')
    assert scan.feed('ice [o/d]')
    for bad in (noise, record + '\n' + record, record + '\ntrailer', record[:-1],
                record.replace('0,', '1,'), record.replace('0,', 'false,'),
                record.replace('0,', '0,"exit_code":0,'), 'x' * 80000 + '\n' + record):
        buf = ResultBuffer(1024)
        buf.append(bad.encode())
        assert not final_text(buf.text())
