/* The program inside the Mac app: Python with the app's own packages, starting editpdf.py.
   The app also calls itself with "-m module" for each tool, which then runs in a process of its own. */
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int Py_BytesMain(int argc, char **argv);

int main(int argc, char **argv) {
    char here[PATH_MAX], real[PATH_MAX], script[PATH_MAX + 40];
    uint32_t size = sizeof here;
    if (_NSGetExecutablePath(here, &size) || !realpath(here, real)) return 1;
    /* Settings meant for another Python must not reach this one, and nothing may be written into the app. */
    unsetenv("PYTHONPATH");
    unsetenv("PYTHONHOME");
    setenv("PYTHONNOUSERSITE", "1", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    snprintf(script, sizeof script, "%s/../Resources/editpdf.py", dirname(strdup(real)));
    char **args = calloc(argc + 2, sizeof *args);
    if (!args) return 1;
    argv[0] = args[0] = real;   /* Python finds its files from here, also when started through a link */
    if (argc > 1 && !strcmp(argv[1], "-m")) return Py_BytesMain(argc, argv);
    args[1] = script;
    for (int n = 1; n < argc; n++) args[n + 1] = argv[n];
    return Py_BytesMain(argc + 1, args);
}
