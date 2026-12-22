// What atowm needs to know about macOS, as JSON on stdout.
#import "Helper.h"

void emit(id object) {
  NSData *line = [NSJSONSerialization dataWithJSONObject:object
                                                 options:NSJSONWritingSortedKeys | NSJSONWritingWithoutEscapingSlashes
                                                   error:nil];
  fwrite(line.bytes, 1, line.length, stdout);
  putchar('\n');
  fflush(stdout);
}

_Noreturn void fail(NSString *message, int status) {
  NSData *line = [NSJSONSerialization dataWithJSONObject:@{@"error" : message} options:0 error:nil];
  fprintf(stderr, "%.*s\n", (int)line.length, (const char *)line.bytes);
  exit(status);
}

#pragma mark Applications

static const CGFloat kIconSize = 144;  // atowm_common.icons.SIZE

// Render once per application version. The name changes when the bundle does.
static NSString *iconFor(NSURL *location, NSString *identifier, NSURL *folder) {
  NSDate *modified;
  [location getResourceValue:&modified forKey:NSURLContentModificationDateKey error:nil];
  NSURL *file = [folder
      URLByAppendingPathComponent:[NSString stringWithFormat:@"%@-%.0f.png", identifier,
                                                             modified.timeIntervalSince1970]];
  if ([NSFileManager.defaultManager fileExistsAtPath:file.path]) return file.path;
  NSImage *image = [NSWorkspace.sharedWorkspace iconForFile:location.path];
  NSBitmapImageRep *pixels = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL
                                                                     pixelsWide:kIconSize
                                                                     pixelsHigh:kIconSize
                                                                  bitsPerSample:8
                                                                samplesPerPixel:4
                                                                       hasAlpha:YES
                                                                       isPlanar:NO
                                                                 colorSpaceName:NSDeviceRGBColorSpace
                                                                    bytesPerRow:0
                                                                   bitsPerPixel:0];
  [NSGraphicsContext saveGraphicsState];
  NSGraphicsContext.currentContext = [NSGraphicsContext graphicsContextWithBitmapImageRep:pixels];
  [image drawInRect:NSMakeRect(0, 0, kIconSize, kIconSize)
           fromRect:NSZeroRect
          operation:NSCompositingOperationCopy
           fraction:1];
  [NSGraphicsContext restoreGraphicsState];
  NSData *png = [pixels representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
  return [png writeToURL:file atomically:YES] ? file.path : @"";
}

static void applications(NSURL *icons) {
  if (icons)
    [NSFileManager.defaultManager createDirectoryAtURL:icons
                           withIntermediateDirectories:YES
                                            attributes:nil
                                                 error:nil];
  NSMutableArray<NSURL *> *folders = [NSMutableArray new];
  // Safari comes on a volume of its own, and Finder sits among the services.
  for (NSString *path in @[
         @"~/Applications", @"/Applications", @"/System/Applications",
         @"/System/Cryptexes/App/System/Applications", @"/System/Library/CoreServices/Finder.app",
         @"~/.nix-profile/Applications", @"/run/current-system/Applications"
       ])
    [folders addObject:[NSURL fileURLWithPath:path.stringByExpandingTildeInPath]];
  NSMutableDictionary<NSString *, NSDictionary *> *found = [NSMutableDictionary new];
  for (NSURL *folder in folders) {
    NSDirectoryEnumerator<NSURL *> *entries =
        [NSFileManager.defaultManager enumeratorAtURL:folder.URLByResolvingSymlinksInPath
                           includingPropertiesForKeys:@[ NSURLContentModificationDateKey ]
                                              options:NSDirectoryEnumerationSkipsHiddenFiles |
                                                      NSDirectoryEnumerationSkipsPackageDescendants
                                         errorHandler:nil];
    NSArray<NSURL *> *itself = [folder.pathExtension isEqual:@"app"] ? @[ folder ] : nil;
    for (NSURL *location in itself ?: (id<NSFastEnumeration>)entries) {
      if (![location.pathExtension isEqual:@"app"]) {
        if (entries.level > 2) [entries skipDescendants];
        continue;
      }
      NSBundle *bundle = [NSBundle bundleWithURL:location];
      NSString *identifier = bundle.bundleIdentifier;
      NSDictionary *info = bundle.infoDictionary;
      // Agents without a user interface have nothing to launch or show.
      if (!identifier || found[identifier] || [info[@"LSBackgroundOnly"] boolValue]) continue;
      NSString *name = [NSFileManager.defaultManager displayNameAtPath:location.path];
      if ([name hasSuffix:@".app"]) name = name.stringByDeletingPathExtension;
      NSString *category = info[@"LSApplicationCategoryType"] ?: @"";
      found[identifier] = @{
        @"id" : identifier,
        @"name" : name,
        @"path" : location.path,
        @"category" : category.pathExtension,
        @"executable" : info[@"CFBundleExecutable"] ?: @"",
        @"icon" : icons ? iconFor(location, identifier, icons) : @"",
      };
    }
  }
  emit([found.allValues sortedArrayUsingDescriptors:@[ [NSSortDescriptor sortDescriptorWithKey:@"id"
                                                                                     ascending:YES] ]]);
}

int main(int argc, char **argv) {
  @autoreleasepool {
    NSMutableArray<NSString *> *arguments = [NSMutableArray new];
    for (int i = 1; i < argc; i++) [arguments addObject:@(argv[i])];
    NSString *command = arguments.firstObject;
    NSUInteger count = arguments.count;
    if ([command isEqual:@"apps"] && count == 1) applications(nil);
    else if ([command isEqual:@"apps"] && count == 3 && [arguments[1] isEqual:@"--icons"])
      applications([NSURL fileURLWithPath:arguments[2] isDirectory:YES]);
    else if ([command isEqual:@"watch"] && count == 1) watchStatus();
    else if ([command isEqual:@"set"]) setStatus([arguments subarrayWithRange:NSMakeRange(1, count - 1)]);
    else fail(@"usage: atowm-mac apps [--icons DIRECTORY] | watch | set SETTING VALUE…", 2);
  }
  return 0;
}
