/* Exercise the desktop Ocarina runtime with paths and save contents supplied by the test. */
#import <Foundation/Foundation.h>
#include <stdlib.h>
#include "../games/oot/runtime/runtime.h"

void runtime_boot_status(const char *stage, const char *detail) {
    (void)stage;
    (void)detail;
}

int runtime_fs_save_busy(void) { return 0; }

int main(int argc, char **argv) {
    if (argc != 4 && argc != 5) return 2;
    @autoreleasepool {
        unsetenv("TOTK_CLOUD_SAVE_DIR");
        setenv("TOTK_CLOUD_SAVE_FOLDER", argv[1], 1);
        runtime_cloud_save_start(argv[2], argv[3]);
        if (argc == 5) {
            NSString *progress = [@(argv[2]) stringByAppendingPathComponent:@"progress.sav"];
            if (![@(argv[4]) writeToFile:progress atomically:YES encoding:NSUTF8StringEncoding error:nil]) return 3;
            runtime_cloud_save_changed();
        }
        runtime_cloud_save_quit();
    }
    return 0;
}
