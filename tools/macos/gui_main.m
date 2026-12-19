#import <AppKit/AppKit.h>
#include <dlfcn.h>
#include <unistd.h>

static int fail(NSString *message) {
    fprintf(stderr, "%s\n", message.UTF8String);
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = @"绝区零一条龙启动失败";
    alert.informativeText = message;
    [alert runModal];
    return 1;
}

int main(int argc, char *argv[]) {
    @autoreleasepool {
        NSBundle *bundle = NSBundle.mainBundle;
        NSString *root = [bundle objectForInfoDictionaryKey:@"OneDragonProjectRoot"];
        NSString *state = [root stringByAppendingPathComponent:@".install/macos"];
        NSString *prefix = [state stringByAppendingPathComponent:@"env"];
        NSString *python = [prefix stringByAppendingPathComponent:@"bin/python"];
        NSString *library = [prefix stringByAppendingPathComponent:@"lib/libpython3.11.dylib"];
        if (!root || chdir(root.fileSystemRepresentation) != 0) {
            return fail(@"无法打开项目目录。移动项目后，请重新运行 tools/macos/setup.sh。");
        }
        BOOL check = argc == 2 && strcmp(argv[1], "--check") == 0;
        if (!check) {
            NSString *log = [state stringByAppendingPathComponent:@"gui.log"];
            if (!freopen(log.fileSystemRepresentation, "a", stderr))
                return fail(@"无法打开项目的 .install/macos/gui.log。");
            dup2(fileno(stderr), STDOUT_FILENO);
        }
        setenv("PYTHONHOME", prefix.fileSystemRepresentation, 1);
        setenv("PYTHONPATH", [root stringByAppendingPathComponent:@"src"].fileSystemRepresentation, 1);
        setenv("PYTHONNOUSERSITE", "1", 1);
        setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
        setenv("QT_PLUGIN_PATH", [state stringByAppendingPathComponent:@"qt-plugins"].fileSystemRepresentation, 1);
        void *handle = dlopen(library.fileSystemRepresentation, RTLD_NOW | RTLD_GLOBAL);
        if (!handle) return fail([NSString stringWithUTF8String:dlerror()]);
        int (*runPython)(int, char **) = dlsym(handle, "Py_BytesMain");
        if (!runPython) return fail(@"无法在项目 Conda 环境中找到 Python 3.11 入口。");
        char *args[] = {(char *)python.fileSystemRepresentation, "-u",
            check ? "-c" : "-m",
            check ? "import sys; from AppKit import NSBundle; from PySide6.QtCore import QLibraryInfo;"
                    " print(NSBundle.mainBundle().bundleIdentifier(), sys.prefix, sys.executable)"
                  : "zzz_od.gui.app", NULL};
        return runPython(4, args);
    }
}
