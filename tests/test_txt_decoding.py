#!/usr/bin/env python3
"""A TXT file with a bad byte, or an unknown encoding, must never be written
out as a wall of U+FFFD (that destroyed books in the library).

  python3 tests/test_txt_decoding.py
"""
import importlib.util
import os
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    'chinese_engine', os.path.join(HERE, '..', 'chinese_engine.py'))
ce = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ce)

SIMP = '这是一个很长的故事，我们在这里说话，他不知道有什么事情发生了。\n' * 200
TRAD = '這是一個很長的故事，我們在這裡說話，他不知道有什麼事情發生了。\n' * 200


def run(data):
    with tempfile.TemporaryDirectory() as d:
        src, out = os.path.join(d, 'a.txt'), os.path.join(d, 'b.txt')
        with open(src, 'wb') as f:
            f.write(data)
        _, errors = ce.convert_txt_s2t(src, out, variant='s2tw')
        with open(out, 'rb') as f:
            return f.read(), errors


def with_bad_byte(data):
    mid = data.index(b'\n', len(data) // 2) + 1
    return data[:mid] + b'\xff' + data[mid:]


def check_readable(name, data):
    out, _ = run(data)
    text = out.decode('utf-8')
    assert text.count('\ufffd') <= 3, '%s: %d replacement chars' % (name, text.count('\ufffd'))
    assert '這是一個很長的故事' in text, '%s: text lost' % name


def check_untouched(name, data):
    out, errors = run(data)
    assert out == data, '%s: bytes were changed' % name
    assert errors, '%s: no error reported' % name


failures = []
for check, name, data in [
    (check_readable, 'gb18030 with one bad byte', with_bad_byte(SIMP.encode('gb18030'))),
    (check_readable, 'big5 with one bad byte', with_bad_byte(TRAD.encode('big5'))),
    (check_readable, 'utf-8 with one bad byte', with_bad_byte(SIMP.encode('utf-8'))),
    (check_readable, 'utf-16', SIMP.encode('utf-16')),
    (check_untouched, 'undecodable binary', bytes(range(128, 256)) * 500),
]:
    try:
        check(name, data)
        print('ok  ', name)
    except AssertionError as e:
        failures.append(name)
        print('FAIL', e)
raise SystemExit(1 if failures else 0)
