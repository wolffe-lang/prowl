#!/usr/bin/env python3
"""Freeze supplemental B cases; this file contains no expected GNU answers."""
import json
import pathlib
import sys


def cases():
    out = []
    def add(name, argv, data=b''):
        out.append({'name': 'xb-oracle-' + name, 'argv': argv, 'stdin': data.hex()})
    def helper(name, flags=(), data=b'', initial=()):
        add(name, list(flags)+['./xprobe', 'ok']+list(initial), data)
    for name, flags, data in [
        ('blank-r', ['-r'], b' \t\n'), ('null-r', ['-0r'], b''),
        ('cluster', ['-0rn2'], b'a\0b\0c\0'), ('n-separated', ['-n', '2'], b'a b c\n'),
        ('s-exact', ['-s16'], b'abc\n'), ('s-over', ['-s16'], b'abcd\n'),
        ('s-split', ['-s20'], b'aaa bbb ccc\n'), ('x-strict', ['-xs20'], b'aaa bbb ccc\n'),
        ('n-x', ['-n2', '-xs20'], b'aaa bbb ccc\n'),
        ('eof-quoted', ['-E', 'STOP'], b'a "STOP" tail\nb\n'),
        ('eof-escaped', ['-E', 'STOP'], b'a S\\TOP tail\nb\n'),
        ('eof-first', ['-E', 'STOP'], b'STOP x\nb\n'),
        ('eof-null', ['-0', '-E', 'STOP'], b'a\0STOP\0b\0'),
        ('trace-plain', ['-t'], b'a b\n'), ('trace-empty', ['-t'], b"'' \n"),
        ('trace-special', ['-0t'], b'a b\0a\nb\0\'\"\\\0'),
        ('quote-prior', ['-n1'], b"a b '\n"),
        ('escape-final', [], b'a\\'), ('quote-final-empty', [], b"''"),
        ('nul-multiple', [], b'a\0b\0 c\0d\n'),
        ('utf8', ['-0n1'], b'a\0\xff\0b\0'),
        ('stream-quote', ['-n1'], b'a'*65534+b"' b'\n"),
        ('stream-escape', ['-n1'], b'a'*65535+b'\\ b\n'),
        ('stream-utf8', ['-0n1'], b'a'*65535+'é'.encode()+b'\0'),
    ]:
        helper(name, flags, data)
    add('mixed-255', ['-n1','./xprobe'], b'exit=1\nexit=255\nok\n')
    add('signal', ['-n1','./xprobe','signal'], b'a b\n')
    add('missing', ['./no-such-xargs-command'], b'a\n')
    add('path', ['xprobe','ok'], b'a\n')
    add('default-echo', [], b'a b\n')
    add('real-echo', ['/bin/echo'], b'hi\n')
    for option in ('-n', '-s', '-E'):
        add('missing-'+option[1:].lower(), [option])
    for option in ('-n', '-s'):
        for name,value in [('zero','0'),('negative','-1'),('junk','a'),('overflow','999999999999999999999999999999')]:
            add(option[1:]+'-'+name, [option,value,'./xprobe','ok'])
    assert len(out) == 41
    return out


if __name__ == '__main__':
    path=pathlib.Path(sys.argv[1])
    path.write_text(''.join(json.dumps(c,sort_keys=True)+'\n' for c in cases()))
    print('SUPPLEMENTAL-CASES rows=41 path='+str(path))
