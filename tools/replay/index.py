"""Bounded compiler product ingestion for the local, trusted Meson lab. No incident inputs."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory

from tvkb.codegraph import connect, read_unit, sha, stable_id
from tvkb.workspace import save


def unit(job):
    src,build,cache,root,row=job
    path=src.relative_to(root).as_posix()
    obj=build/row['output']
    argv=shlex.split(row['command'])
    tail=['-MD','-MQ',row['output'],'-MF',row['output']+'.d','-o',row['output'],'-c',row['file']]
    if argv[0]!='clang-19' or argv[-9:]!=tail or not obj.is_file() or obj.is_symlink():
        raise ValueError(f'unsupported build recipe for {path}')
    flags=argv[1:-9]
    for flag in flags:
        if not re.fullmatch(r'-(?:I[\w./+ -]+|D[\w=.+()/\-"]+|W[\w-]+|g|O[0-3]|std=gnu\d+|pthread|fPIC|fvisibility=hidden|fno-strict-aliasing|fdiagnostics-color=always)',flag):
            raise ValueError(f'unsupported option {flag}')
    digest=sha(src)
    fingerprint=stable_id(path,digest,sha(obj),argv,sha(build/'config.h'),sha(Path(__file__)))
    cached=cache/(fingerprint+'.json')
    if cached.is_file():
        return json.loads(cached.read_text()),'reused'
    with TemporaryDirectory(dir=cache) as folder:
        ast=Path(folder)/'unit.ast'
        subprocess.run([argv[0],*flags,'-emit-ast',str(src),'-o',str(ast)],cwd=build,check=True,timeout=60,
                       stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        u=read_unit(dict(source=src,source_sha256=digest,ast=ast,ast_sha256=sha(ast),file=path,
                         package=path.split('/')[0],version=fingerprint),
                    dict(loggers={'gst_debug_log':6,'gst_element_message_full':4}))
        u['object_hash']=sha(obj)
        u['ast_hash']=sha(ast)
        u['flags_hash']=stable_id(argv)
        save(cached,u)
    return u,'rebuilt'


def index(source,builds,cache):
    root=source.resolve()
    cache=cache.resolve()
    cache.mkdir(mode=0o700,parents=True,exist_ok=True)
    jobs=[]
    # The build's emitted objects select translation units, not an issue-specific source list.
    for build in builds:
        build=build.resolve()
        for row in json.loads((build/'compile_commands.json').read_text()):
            path=(build/row['file']).resolve()
            if Path(row['directory']).resolve()!=build:raise ValueError('different build root')
            if not path.is_relative_to(root) or path.suffix!='.c' or not (build/row['output']).is_file():continue
            if not (build/row['output']).resolve().is_relative_to(build):raise ValueError('external object')
            jobs.append((path,build,cache,root,row))
    if not 1<=len(jobs)<=128:raise ValueError('expected 1 to 128 compiled units per batch')
    with ProcessPoolExecutor(max_workers=4) as pool:
        entries=list(pool.map(unit,jobs))
    units=[r for r,s in entries]
    functions,edges,missing=connect(units)
    inventory=[p.relative_to(root).as_posix() for p in root.rglob('*.c') if p.is_file()]
    return dict(stats=dict(inventory=len(inventory),units=len(units),functions=len(functions),resolved=len(edges),
                    unresolved=len(missing),**Counter(s for _,s in entries)),
                units=[{k:v for k,v in u.items() if k!='functions'} for u in units],
                functions=functions,edges=edges)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('source',type=Path)
    p.add_argument('cache',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('builds',nargs='+',type=Path)
    a=p.parse_args()
    os.umask(0o077)
    data=index(a.source,a.builds,a.cache)
    save(a.output,data)
    print(data['stats'])
