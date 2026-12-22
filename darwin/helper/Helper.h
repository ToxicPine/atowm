#import <AppKit/AppKit.h>

void emit(id object);
_Noreturn void fail(NSString *message, int status);

// Print the state once, then again whenever it changes.
_Noreturn void watchStatus(void);
// Apply one change and print the state that macOS confirmed.
void setStatus(NSArray<NSString *> *arguments);
