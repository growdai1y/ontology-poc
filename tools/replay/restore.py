"""Build a source-only input, keeping SRPM metadata and later patches outside the export."""
from pathlib import Path
import argparse
from tempfile import TemporaryDirectory
from tools.fetch_tizen import checked_payload, prepare

def restore(cache, target, count):
    target.mkdir(mode=0o700)
    with TemporaryDirectory(dir=target.parent) as temp:
        prepare(checked_payload(cache, 'gstreamer', True), 'gstreamer', target/'gstreamer',
                patch_count=count, scratch=Path(temp))
    if any(p.is_symlink() or p.name.endswith(('.orig','.rej')) for p in target.rglob('*')):
        raise ValueError('Unexpected files in export')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('cache',type=Path)
    parser.add_argument('target',type=Path)
    parser.add_argument('--count',type=int,required=True)
    args=parser.parse_args()
    restore(args.cache.resolve(),args.target.resolve(),args.count)
