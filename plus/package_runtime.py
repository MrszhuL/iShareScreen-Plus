from pathlib import Path
import sys,sysconfig,subprocess as sp,shutil,os,concurrent.futures as cf
base=Path(__file__).resolve().parent.parent
src=base/'plus'
root=base/'build/iShareScreen Plus.app/Contents'
res=root/'Resources'
libs=root/'Frameworks'
bin=root/'MacOS'
lic=res/'Licenses'
py=Path(sys.base_prefix)
site=Path(sys.prefix)/'lib/python3.14/site-packages'
def run(*args):
    sp.run(args,check=True,stdout=sp.DEVNULL)
def ignore(dirname,entries):
    excluded={'__pycache__','test','tests','ensurepip','idlelib','tkinter','turtledemo','site-packages','__phello__','_virtualenv.py','_virtualenv.pth','direct_url.json','uv_cache.json','uv_build.json'}
    if Path(dirname)==site and os.getenv("ISS_DISTRIBUTION")=="1":
        excluded.update(n for n in entries if n=='av' or n.startswith('av-'))
    return [n for n in entries if n in excluded or n.startswith(('config-3.14','_test','_tkinter')) or n.endswith(('.pyc','.pyo','.a','.pth','.DS_Store'))]
for d in (res,libs,bin,lic,res/'Engine'):
    d.mkdir(exist_ok=True,parents=True)
for orig,dest in ((py/'lib/python3.14',res/'lib/python3.14'),(site,res/'packages')):
    if dest.exists():shutil.rmtree(dest)
    shutil.copytree(orig,dest,ignore=ignore)
shutil.copy2(py/'Python',libs/'libpython3.14.dylib')
headers=sysconfig.get_path('include')
for orig,name in [(base/'LICENSE','iShareScreen'),(py/'lib/python3.14/LICENSE.txt','Python')]:
    shutil.copy2(orig,lic/(name+'.txt'))
if os.getenv("ISS_DISTRIBUTION")=="1":
    arch=sp.check_output([sys.executable,'-c','import platform; print(platform.machine())'],text=True).strip()
    run('clang','-O2','-DISS_UNIVERSAL','-mmacosx-version-min=15.0','-I'+headers,src/'ScreenSession.c',py/'Python',f'-Wl,-rpath,@executable_path/../Frameworks/{arch}','-o',base/'build/ScreenSession-universal-slice')
run('clang','-O2','-mmacosx-version-min=15.0','-I'+headers,src/'ScreenSession.c',py/'Python','-Wl,-rpath,@executable_path/../Frameworks','-o',bin/'ScreenSession')
def deps(p):
    return [x.strip().split(' (compatibility')[0] for x in sp.check_output(['otool','-L',p],text=True,stderr=sp.DEVNULL).splitlines() if x.startswith('\t')]
python_ref = sp.check_output(["otool","-D",str(py/"Python")],text=True).splitlines()[1].strip()
slice_path = base/'build/ScreenSession-universal-slice'
if slice_path.exists() and os.getenv("ISS_DISTRIBUTION")=="1":
    run("install_name_tool","-change",python_ref,"@rpath/libpython3.14.dylib",slice_path)
native=[p for p in res.rglob('*') if p.suffix in ('.so','.dylib') and p.is_file()]+[bin/'ScreenSession',libs/'libpython3.14.dylib']
seen=set()
while native:
    batch=native
    native=[]
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        for p,all_deps in zip(batch,ex.map(deps,batch)):
            if p in seen:continue
            seen.add(p)
            opts=[]
            if p.parent==libs:opts+=['-id','@rpath/'+p.name]
            for d in set(all_deps):
                if d != python_ref and not d.startswith(('/usr/local/','/opt/','/Users/','/Library/Frameworks/')):continue
                name='libpython3.14.dylib' if d == python_ref else Path(d).name
                out=libs/name
                if not out.exists():
                    shutil.copy2(d,out)
                    package=Path(d).resolve().parents[1]
                    for f in package.glob('LICENSE*'):
                        if f.is_file():shutil.copy2(f,lic/(name+'-'+f.name+'.txt'))
                    native.append(out)
                if p!=out:opts+=['-change',d,'@rpath/'+name]
            p.chmod(0o755)
            if opts:run('install_name_tool',*opts,p)
def sign(p):
    run('codesign','-f','--sign','-','--timestamp=none',p)
with cf.ThreadPoolExecutor(max_workers=5) as ex:list(ex.map(sign,seen))
print("Signed",len(seen),"native files and bundled",sorted(p.name for p in libs.iterdir()))
