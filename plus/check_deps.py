import sys, subprocess, pathlib, concurrent.futures
base=pathlib.Path(sys.argv[1])/'Contents'
files=[p for p in base.rglob('*') if p.is_file() and (p.parent==base/'MacOS' or p.suffix in ['.dylib','.so'])]
def check(p):
    ops=subprocess.check_output(['otool','-L',p],text=True,stderr=subprocess.DEVNULL).splitlines()[1:]
    return [d.strip() for d in ops if d.strip().startswith(('/usr/local/','/opt/','/Users/','/private/'))]
with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
    out=[d for r in pool.map(check,files) for d in r]
assert not out,out
print('PASS',len(files),'native binaries checked for external user or Homebrew dependencies')
