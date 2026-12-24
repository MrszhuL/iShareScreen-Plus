"""Build signed, relocatable import caches to avoid recompilation on startup."""
import sys,py_compile
from pathlib import Path
res=Path(sys.argv[1])/'Contents/Resources'
paths=[p for name in ('Engine','lib','packages') for p in (res/name).rglob('*.py') if p.is_file()]
for p in paths:
    py_compile.compile(str(p),dfile=str(p.relative_to(res)),doraise=True,invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
print("Cached",len(paths),"modules")
