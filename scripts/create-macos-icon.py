"""Wrap the already resized PNG icon assets in an ICNS container."""
from pathlib import Path
import struct
import sys


def main():
    source, destination = map(Path, sys.argv[1:])
    entries = [('icp4', 'icon_16x16.png'), ('icp5', 'icon_32x32.png'),
               ('icp6', 'icon_32x32@2x.png'), ('ic07', 'icon_128x128.png'),
               ('ic08', 'icon_256x256.png'), ('ic09', 'icon_512x512.png'),
               ('ic10', 'icon_512x512@2x.png')]
    chunks = []
    for kind, name in entries:
        data = (source / name).read_bytes()
        if not data.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError(f'Expected PNG: {name}')
        chunks.append(kind.encode('ascii') + struct.pack('>I', len(data) + 8) + data)
    body = b''.join(chunks)
    destination.write_bytes(b'icns' + struct.pack('>I', len(body) + 8) + body)


if __name__ == '__main__':
    main()
