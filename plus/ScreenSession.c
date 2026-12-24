#include <Python.h>
#include <sys/stat.h>
#include <mach-o/dyld.h>
#include <limits.h>
#include <unistd.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

static void checked(PyStatus s) {
    if (PyStatus_Exception(s)) Py_ExitStatusException(s);
}
static void addpath(PyConfig *cfg,const char *root,const char *relative) {
    char path[PATH_MAX];
    if (snprintf(path,sizeof path,"%s/%s",root,relative) >= sizeof path) exit(72);
    wchar_t *name = Py_DecodeLocale(path,NULL);
    if (!name) exit(72);
    checked(PyWideStringList_Append(&cfg->module_search_paths,name));
    PyMem_RawFree(name);
}
int main(int argc,char **argv) {
    char buf[PATH_MAX],exe[PATH_MAX],root[PATH_MAX],script[PATH_MAX],lib[PATH_MAX];
    uint32_t n=sizeof buf;
    if (_NSGetExecutablePath(buf,&n) || !realpath(buf,exe)) return 72;
    if (argc!=2 || (strcmp(argv[1],"--session") && strcmp(argv[1],"--self-test") && strcmp(argv[1],"--runtime-test") && strcmp(argv[1],"--version"))) return 64;
    strlcpy(buf,exe,sizeof buf);
    char *end=strrchr(buf,'/');
    if (!end) return 72;
    *end=0;
    #ifdef ISS_UNIVERSAL
    #if defined(__arm64__)
    const char *resources = "/../Resources/arm64";
    #else
    const char *resources = "/../Resources/x86_64";
    #endif
    #else
    const char *resources = "/../Resources";
    #endif
    if(strlcat(buf,resources,sizeof buf)>=sizeof buf || !realpath(buf,root))return 72;
    if(snprintf(script,sizeof script,"%s/Engine/launch.py",root)>=sizeof script)return 72;
    if(snprintf(lib,sizeof lib,"%s/packages/glfw/libglfw.3.dylib",root)>=sizeof lib)return 72;
    setenv("PYGLFW_LIBRARY",lib,1);
    if(snprintf(lib,sizeof lib,"%s/packages/wgpu/resources/libwgpu_native-release.dylib",root)>=sizeof lib)return 72;
    setenv("WGPU_LIB_PATH",lib,1);
    umask(0077);
    PyPreConfig pre;
    PyPreConfig_InitIsolatedConfig(&pre);
    pre.utf8_mode=1;
    checked(Py_PreInitialize(&pre));
    PyConfig cfg;
    PyConfig_InitIsolatedConfig(&cfg);
    cfg.write_bytecode=0;
    cfg.parse_argv=0;
    cfg.site_import=0;
    cfg.buffered_stdio=0;
    cfg.install_signal_handlers=1;
    cfg.module_search_paths_set=1;
    checked(PyConfig_SetBytesString(&cfg,&cfg.home,root));
    checked(PyConfig_SetBytesString(&cfg,&cfg.executable,exe));
    checked(PyConfig_SetBytesString(&cfg,&cfg.program_name,exe));
    checked(PyConfig_SetBytesString(&cfg,&cfg.run_filename,script));
    addpath(&cfg,root,"lib/python3.14");
    addpath(&cfg,root,"lib/python3.14/lib-dynload");
    addpath(&cfg,root,"packages");
    addpath(&cfg,root,"Engine");
    char *args[]={script,argv[1]};
    checked(PyConfig_SetBytesArgv(&cfg,2,args));
    checked(Py_InitializeFromConfig(&cfg));
    PyConfig_Clear(&cfg);
    return Py_RunMain();
}
