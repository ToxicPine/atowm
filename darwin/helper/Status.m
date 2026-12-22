// Battery, network, sound and capture state, driven by macOS notifications.
#import "Helper.h"
#import <CoreAudio/CoreAudio.h>
#import <AudioToolbox/AudioToolbox.h>
#import <CoreMediaIO/CMIOHardware.h>
#import <CoreWLAN/CoreWLAN.h>
#import <IOKit/ps/IOPowerSources.h>
#import <IOKit/ps/IOPSKeys.h>
#import <SystemConfiguration/SystemConfiguration.h>

#pragma mark Sound

static AudioObjectPropertyAddress at(AudioObjectPropertySelector selector, AudioObjectPropertyScope scope) {
  return (AudioObjectPropertyAddress){selector, scope, kAudioObjectPropertyElementMain};
}

static BOOL get(AudioObjectID object, AudioObjectPropertyAddress address, void *value, UInt32 size) {
  return AudioObjectHasProperty(object, &address) &&
         AudioObjectGetPropertyData(object, &address, 0, NULL, &size, value) == noErr;
}

static NSString *string(AudioObjectID object, AudioObjectPropertySelector selector) {
  CFStringRef value = NULL;
  get(object, at(selector, kAudioObjectPropertyScopeGlobal), &value, sizeof(value));
  return CFBridgingRelease(value) ?: @"";
}

static NSArray<NSNumber *> *audioDevices(void) {
  AudioObjectPropertyAddress address = at(kAudioHardwarePropertyDevices, kAudioObjectPropertyScopeGlobal);
  UInt32 size = 0;
  if (AudioObjectGetPropertyDataSize(kAudioObjectSystemObject, &address, 0, NULL, &size) != noErr) return nil;
  NSMutableData *data = [NSMutableData dataWithLength:size];
  if (AudioObjectGetPropertyData(kAudioObjectSystemObject, &address, 0, NULL, &size, data.mutableBytes) != noErr)
    return nil;
  NSMutableArray *devices = [NSMutableArray new];
  for (UInt32 i = 0; i < size / sizeof(AudioObjectID); i++)
    [devices addObject:@(((const AudioObjectID *)data.bytes)[i])];
  return devices;
}

static BOOL hasStreams(AudioObjectID device, AudioObjectPropertyScope scope) {
  AudioObjectPropertyAddress address = at(kAudioDevicePropertyStreams, scope);
  UInt32 size = 0;
  return AudioObjectGetPropertyDataSize(device, &address, 0, NULL, &size) == noErr && size > 0;
}

static AudioObjectID defaultDevice(AudioObjectPropertySelector selector) {
  AudioObjectID device = kAudioObjectUnknown;
  get(kAudioObjectSystemObject, at(selector, kAudioObjectPropertyScopeGlobal), &device, sizeof(device));
  return device;
}

static NSString *transport(AudioObjectID device) {
  UInt32 kind = 0;
  get(device, at(kAudioDevicePropertyTransportType, kAudioObjectPropertyScopeGlobal), &kind, sizeof(kind));
  switch (kind) {
    case kAudioDeviceTransportTypeBuiltIn: return @"Built-in";
    case kAudioDeviceTransportTypeBluetooth:
    case kAudioDeviceTransportTypeBluetoothLE: return @"Bluetooth";
    case kAudioDeviceTransportTypeUSB: return @"USB";
    case kAudioDeviceTransportTypeHDMI: return @"HDMI";
    case kAudioDeviceTransportTypeDisplayPort: return @"DisplayPort";
    case kAudioDeviceTransportTypeThunderbolt: return @"Thunderbolt";
    case kAudioDeviceTransportTypeAirPlay: return @"AirPlay";
    case kAudioDeviceTransportTypeVirtual:
    case kAudioDeviceTransportTypeAggregate: return @"Virtual";
  }
  return @"";
}

static const AudioObjectPropertyScope kOut = kAudioObjectPropertyScopeOutput, kIn = kAudioObjectPropertyScopeInput;

static NSArray *outputs(void) {
  NSArray *devices = audioDevices();
  if (!devices) return nil;
  NSMutableArray *found = [NSMutableArray new];
  for (NSNumber *identifier in devices) {
    AudioObjectID device = identifier.unsignedIntValue;
    if (!hasStreams(device, kOut)) continue;
    Float32 volume = 0;
    UInt32 muted = 0;
    // Displays and some interfaces leave the level to their own controls.
    BOOL adjustable =
        get(device, at(kAudioHardwareServiceDeviceProperty_VirtualMainVolume, kOut), &volume, sizeof(volume));
    BOOL mutable = get(device, at(kAudioDevicePropertyMute, kOut), &muted, sizeof(muted));
    [found addObject:@{
      @"id" : identifier,
      @"name" : string(device, kAudioObjectPropertyName),
      @"detail" : transport(device),
      @"percent" : adjustable ? @(lround(volume * 100)) : NSNull.null,
      @"muted" : mutable ? @(muted != 0) : NSNull.null,
    }];
  }
  return found;
}

static id input(void) {
  AudioObjectID device = defaultDevice(kAudioHardwarePropertyDefaultInputDevice);
  if (device == kAudioObjectUnknown) return NSNull.null;
  UInt32 muted = 0, running = 0;
  BOOL mutable = get(device, at(kAudioDevicePropertyMute, kIn), &muted, sizeof(muted));
  get(device, at(kAudioDevicePropertyDeviceIsRunningSomewhere, kAudioObjectPropertyScopeGlobal), &running,
      sizeof(running));
  return @{
    @"id" : @(device),
    @"muted" : mutable ? @(muted != 0) : NSNull.null,
    @"running" : @(running != 0),
  };
}

#pragma mark Camera

static NSArray<NSNumber *> *cameras(void) {
  CMIOObjectPropertyAddress address = {kCMIOHardwarePropertyDevices, kCMIOObjectPropertyScopeGlobal,
                                       kCMIOObjectPropertyElementMain};
  UInt32 size = 0, used = 0;
  NSMutableArray *found = [NSMutableArray new];
  if (CMIOObjectGetPropertyDataSize(kCMIOObjectSystemObject, &address, 0, NULL, &size) != noErr) return found;
  NSMutableData *data = [NSMutableData dataWithLength:size];
  if (CMIOObjectGetPropertyData(kCMIOObjectSystemObject, &address, 0, NULL, size, &used, data.mutableBytes) != noErr)
    return found;
  for (UInt32 i = 0; i < used / sizeof(CMIOObjectID); i++)
    [found addObject:@(((const CMIOObjectID *)data.bytes)[i])];
  return found;
}

static const CMIOObjectPropertyAddress kCameraRunning = {
    kCMIODevicePropertyDeviceIsRunningSomewhere, kCMIOObjectPropertyScopeWildcard, kCMIOObjectPropertyElementWildcard};

static BOOL cameraRunning(void) {
  for (NSNumber *camera in cameras()) {
    UInt32 running = 0, used = 0;
    if (CMIOObjectGetPropertyData(camera.unsignedIntValue, &kCameraRunning, 0, NULL, sizeof(running), &used,
                                  &running) == noErr &&
        running)
      return YES;
  }
  return NO;
}

#pragma mark Battery and network

static id battery(void) {
  id info = CFBridgingRelease(IOPSCopyPowerSourcesInfo());
  NSArray *sources = CFBridgingRelease(IOPSCopyPowerSourcesList((__bridge CFTypeRef)info));
  for (id source in sources) {
    NSDictionary *about =
        (__bridge NSDictionary *)IOPSGetPowerSourceDescription((__bridge CFTypeRef)info, (__bridge CFTypeRef)source);
    if (![about[@kIOPSTypeKey] isEqual:@kIOPSInternalBatteryType] || ![about[@kIOPSIsPresentKey] boolValue]) continue;
    double maximum = [about[@kIOPSMaxCapacityKey] doubleValue];
    if (maximum <= 0) continue;
    NSString *state = [about[@kIOPSIsChargedKey] boolValue]                             ? @"charged"
                      : [about[@kIOPSIsChargingKey] boolValue]                          ? @"charging"
                      : [about[@kIOPSPowerSourceStateKey] isEqual:@kIOPSACPowerValue] ? @"waiting"
                                                                                        : @"discharging";
    return @{
      @"percent" : @(lround([about[@kIOPSCurrentCapacityKey] doubleValue] * 100 / maximum)),
      @"state" : state,
      @"low" : @(IOPSGetBatteryWarningLevel() != kIOPSLowBatteryWarningNone),
    };
  }
  return NSNull.null;
}

static id copied(SCDynamicStoreRef store, NSString *key) {
  return CFBridgingRelease(SCDynamicStoreCopyValue(store, (__bridge CFStringRef)key));
}

// Location Services guards network names, so a connected network may be nameless.
static NSDictionary *wifiLink(CWInterface *wifi) {
  NSInteger signal = wifi.rssiValue;
  return @{
    @"kind" : @"wifi",
    @"name" : wifi.ssid ?: @"",
    @"strength" : signal ? @(MAX(0, MIN(100, 2 * (signal + 100)))) : NSNull.null,
  };
}

static id network(SCDynamicStoreRef store) {
  for (NSString *family in @[ @"IPv4", @"IPv6" ]) {
    NSString *name = copied(store, [@"State:/Network/Global/" stringByAppendingString:family])[@"PrimaryInterface"];
    if (!name) continue;
    NSArray *addresses =
        copied(store, [NSString stringWithFormat:@"State:/Network/Interface/%@/%@", name, family])[@"Addresses"];
    NSMutableDictionary *link = [@{@"interface" : name, @"address" : addresses.firstObject ?: @""} mutableCopy];
    CWInterface *wifi = CWWiFiClient.sharedWiFiClient.interface;
    if ([wifi.interfaceName isEqual:name]) {
      [link addEntriesFromDictionary:wifiLink(wifi)];
      return link;
    }
    link[@"kind"] = @"other";
    link[@"name"] = name;
    link[@"strength"] = NSNull.null;
    for (id interface in CFBridgingRelease(SCNetworkInterfaceCopyAll())) {
      SCNetworkInterfaceRef known = (__bridge SCNetworkInterfaceRef)interface;
      if (![(__bridge NSString *)SCNetworkInterfaceGetBSDName(known) isEqual:name]) continue;
      CFStringRef type = SCNetworkInterfaceGetInterfaceType(known);
      if (type && CFEqual(type, kSCNetworkInterfaceTypeEthernet)) link[@"kind"] = @"ethernet";
      if (type && CFEqual(type, kSCNetworkInterfaceTypeWWAN)) link[@"kind"] = @"cellular";
    }
    return link;
  }
  return NSNull.null;
}

static id wireless(void) {
  CWInterface *wifi = CWWiFiClient.sharedWiFiClient.interface;
  if (!wifi) return NSNull.null;
  return @{
    @"enabled" : @(wifi.powerOn),
    @"connected" : @(wifi.powerOn && wifi.rssiValue != 0),
    @"name" : wifi.ssid ?: @"",
  };
}

#pragma mark State

static SCDynamicStoreRef gStore;
static void changed(void);

static void storeChanged(SCDynamicStoreRef store, CFArrayRef keys, void *context) {
  (void)store, (void)keys, (void)context;
  changed();
}

static NSDictionary *state(void) {
  return @{
    @"battery" : battery(),
    @"network" : network(gStore),
    @"wifi" : wireless(),
    @"outputs" : outputs() ?: NSNull.null,
    @"output" : @(defaultDevice(kAudioHardwarePropertyDefaultOutputDevice)),
    @"input" : input(),
    @"camera" : @(cameraRunning()),
  };
}

static void openNetwork(void) {
  gStore = SCDynamicStoreCreate(NULL, CFSTR("atowm"), storeChanged, NULL);
  if (!gStore) fail(@"could not read the network configuration", 1);
}

static void observe(AudioObjectID object, AudioObjectPropertySelector selector, AudioObjectPropertyScope scope) {
  static NSMutableSet *listening;
  if (!listening) listening = [NSMutableSet new];
  NSString *key = [NSString stringWithFormat:@"%u/%u/%u", object, selector, scope];
  AudioObjectPropertyAddress address = at(selector, scope);
  if ([listening containsObject:key] || !AudioObjectHasProperty(object, &address)) return;
  if (AudioObjectAddPropertyListenerBlock(object, &address, dispatch_get_main_queue(),
                                          ^(UInt32 count, const AudioObjectPropertyAddress *which) {
                                            (void)count, (void)which;
                                            changed();
                                          }) == noErr)
    [listening addObject:key];
}

// Devices come and go, and CoreAudio never reuses their identifiers.
static void listenToDevices(void) {
  for (NSNumber *identifier in audioDevices()) {
    AudioObjectID device = identifier.unsignedIntValue;
    observe(device, kAudioHardwareServiceDeviceProperty_VirtualMainVolume, kOut);
    observe(device, kAudioDevicePropertyMute, kOut);
    observe(device, kAudioDevicePropertyMute, kIn);
    observe(device, kAudioDevicePropertyDeviceIsRunningSomewhere, kAudioObjectPropertyScopeGlobal);
  }
  static NSMutableSet *watched;
  if (!watched) watched = [NSMutableSet new];
  for (NSNumber *camera in cameras()) {
    if ([watched containsObject:camera]) continue;
    [watched addObject:camera];
    CMIOObjectAddPropertyListenerBlock(camera.unsignedIntValue, &kCameraRunning, dispatch_get_main_queue(),
                                       ^(UInt32 count, const CMIOObjectPropertyAddress *which) {
                                         (void)count, (void)which;
                                         changed();
                                       });
  }
}

// One physical change arrives as several notifications.
static void changed(void) {
  static BOOL pending;
  static NSDictionary *last;
  if (pending) return;
  pending = YES;
  dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 50 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{
    pending = NO;
    listenToDevices();
    NSDictionary *current = state();
    if ([current isEqual:last]) return;
    last = current;
    emit(current);
  });
}

static void powerChanged(void *context) {
  (void)context;
  changed();
}

@interface WirelessEvents : NSObject <CWEventDelegate>
@end
@implementation WirelessEvents
- (void)report { dispatch_async(dispatch_get_main_queue(), ^{ changed(); }); }
- (void)powerStateDidChangeForWiFiInterfaceWithName:(NSString *)name { (void)name; [self report]; }
- (void)ssidDidChangeForWiFiInterfaceWithName:(NSString *)name { (void)name; [self report]; }
- (void)linkDidChangeForWiFiInterfaceWithName:(NSString *)name { (void)name; [self report]; }
- (void)linkQualityDidChangeForWiFiInterfaceWithName:(NSString *)name rssi:(NSInteger)rssi transmitRate:(double)rate {
  (void)name, (void)rssi, (void)rate;
  [self report];
}
@end

_Noreturn void watchStatus(void) {
  // The shell owns this process. Never outlive it waiting for a change.
  dispatch_source_t parent = dispatch_source_create(DISPATCH_SOURCE_TYPE_PROC, getppid(), DISPATCH_PROC_EXIT,
                                                    dispatch_get_main_queue());
  dispatch_source_set_event_handler(parent, ^{ exit(0); });
  dispatch_resume(parent);

  openNetwork();
  SCDynamicStoreSetNotificationKeys(gStore, NULL, (__bridge CFArrayRef) @[
    @"State:/Network/Global/IPv[46]", @"State:/Network/Interface/.*/(IPv4|IPv6|Link|AirPort)"
  ]);
  SCDynamicStoreSetDispatchQueue(gStore, dispatch_get_main_queue());
  CFRunLoopAddSource(CFRunLoopGetMain(), IOPSNotificationCreateRunLoopSource(powerChanged, NULL),
                     kCFRunLoopDefaultMode);
  WirelessEvents *events = [WirelessEvents new];
  CWWiFiClient.sharedWiFiClient.delegate = events;
  for (NSNumber *type in @[
         @(CWEventTypePowerDidChange), @(CWEventTypeSSIDDidChange), @(CWEventTypeLinkDidChange),
         @(CWEventTypeLinkQualityDidChange)
       ])
    [CWWiFiClient.sharedWiFiClient startMonitoringEventWithType:type.integerValue error:nil];
  observe(kAudioObjectSystemObject, kAudioHardwarePropertyDevices, kAudioObjectPropertyScopeGlobal);
  observe(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultOutputDevice, kAudioObjectPropertyScopeGlobal);
  observe(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultInputDevice, kAudioObjectPropertyScopeGlobal);
  static const CMIOObjectPropertyAddress plugged = {kCMIOHardwarePropertyDevices, kCMIOObjectPropertyScopeGlobal,
                                                    kCMIOObjectPropertyElementMain};
  CMIOObjectAddPropertyListenerBlock(kCMIOObjectSystemObject, &plugged, dispatch_get_main_queue(),
                                     ^(UInt32 count, const CMIOObjectPropertyAddress *which) {
                                       (void)count, (void)which;
                                       changed();
                                     });
  changed();
  CFRunLoopRun();
  (void)events;
  exit(0);
}

#pragma mark Changes

static void apply(AudioObjectID object, AudioObjectPropertyAddress address, const void *value, UInt32 size,
                  NSString *problem) {
  Boolean settable = false;
  if (!AudioObjectHasProperty(object, &address) ||
      AudioObjectIsPropertySettable(object, &address, &settable) != noErr || !settable ||
      AudioObjectSetPropertyData(object, &address, 0, NULL, size, value) != noErr)
    fail(problem, 1);
}

static BOOL flag(NSString *value) {
  if ([value isEqual:@"on"]) return YES;
  if ([value isEqual:@"off"]) return NO;
  fail(@"expected on or off", 2);
}

void setStatus(NSArray<NSString *> *arguments) {
  NSString *what = arguments.firstObject;
  NSUInteger count = arguments.count;
  openNetwork();
  if ([what isEqual:@"output"] && count == 2) {
    AudioObjectID device = (AudioObjectID)arguments[1].integerValue;
    apply(kAudioObjectSystemObject, at(kAudioHardwarePropertyDefaultOutputDevice, kAudioObjectPropertyScopeGlobal),
          &device, sizeof(device), @"macOS did not accept this output");
  } else if ([what isEqual:@"volume"] && count == 3) {
    Float32 volume = MAX(0, MIN(100, arguments[2].integerValue)) / 100.0f;
    apply((AudioObjectID)arguments[1].integerValue,
          at(kAudioHardwareServiceDeviceProperty_VirtualMainVolume, kOut), &volume, sizeof(volume),
          @"This output has no volume control");
  } else if ([what isEqual:@"mute"] && count == 3) {
    UInt32 muted = flag(arguments[2]);
    apply((AudioObjectID)arguments[1].integerValue, at(kAudioDevicePropertyMute, kOut), &muted, sizeof(muted),
          @"This output cannot be muted");
  } else if ([what isEqual:@"microphone"] && count == 2) {
    UInt32 muted = !flag(arguments[1]);
    apply(defaultDevice(kAudioHardwarePropertyDefaultInputDevice), at(kAudioDevicePropertyMute, kIn), &muted,
          sizeof(muted), @"This microphone cannot be muted");
  } else if ([what isEqual:@"wifi"] && count == 2) {
    NSError *error;
    if (![CWWiFiClient.sharedWiFiClient.interface setPower:flag(arguments[1]) error:&error])
      fail(error.localizedDescription ?: @"No adapter", 1);
  } else {
    fail(@"usage: atowm-mac set output ID | volume ID PERCENT | mute ID on|off | microphone on|off | wifi on|off", 2);
  }
  emit(state());
}
