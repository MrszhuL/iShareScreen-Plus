"""Strip build-host runpaths while retaining the bundle and system search paths."""
import sys, subprocess as sp, pathlib, concurrent.futures, re,collections
base=pathlib.Path(sys.argv[1])/'Contents'
files=[p for p in base.rglob('*') if p.is_file() and (p.parent==base/'MacOS' or p.suffix in ['.dylib','.so'])]
def runpaths(p):
    text=sp.check_output(['otool','-l',p],text=True,stderr=sp.DEVNULL)
    return set(re.findall(r'cmd LC_RPATH\s+cmdsize \d+\s+path (.*?) \(offset',text))
def check(p):
    paths=runpaths(p)
    unsafe=[v for v in paths if v.startswith(('/usr/local','/Users/','/opt/','/private/', '/tmp/'))]
    if unsafe and '--fix' in sys.argv:
        p.chmod(0o755)
        for bad in unsafe:
            sp.run(['install_name_tool','-delete_rpath',bad,p],check=True,capture_output=True)
        sp.run(['codesign','--force','--sign','-','--timestamp=none',p],check=True,capture_output=True)
        assert not set(unsafe).intersection(runpaths(p))
    return paths
with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
    allpaths=collections.Counter(v for paths in pool.map(check,files) for v in paths)
print('Scanned',len(files),'native files, original runpaths:',allpaths)
