/* Darwin has no DRM nodes. wlroots still names formats and probes devices,
 * so report an empty device list and reject every device operation. */
#include "atowm-compat.h"
#include <errno.h>
#include <stdlib.h>
#include <xf86drm.h>
#include <xf86drmMode.h>

#define UNSUPPORTED(result, name, ...) \
	result name(__VA_ARGS__) { errno = ENOTSUP; return (result)-1; }
#define ABSENT(result, name, ...) \
	result name(__VA_ARGS__) { errno = ENOTSUP; return NULL; }

char *drmGetFormatName(uint32_t format) {
	char *name = malloc(5);
	if (!name) return NULL;
	for (int i = 0; i < 4; i++) name[i] = (format >> (8 * i)) & 0x7f;
	name[4] = 0;
	return name;
}
char *drmGetFormatModifierName(uint64_t modifier) { return NULL; }
int drmGetDevices2(uint32_t flags, drmDevicePtr devices[], int max) { return 0; }
void drmFreeDevice(drmDevicePtr *device) {}
void drmFreeVersion(drmVersionPtr version) {}
int drmIsMaster(int fd) { return 0; }

ABSENT(char *, drmGetDeviceNameFromFd2, int fd)
ABSENT(char *, drmGetPrimaryDeviceNameFromFd, int fd)
ABSENT(char *, drmGetRenderDeviceNameFromFd, int fd)
ABSENT(drmVersionPtr, drmGetVersion, int fd)
UNSUPPORTED(int, drmAuthMagic, int fd, drm_magic_t magic)
UNSUPPORTED(int, drmCloseBufferHandle, int fd, uint32_t handle)
UNSUPPORTED(int, drmGetCap, int fd, uint64_t capability, uint64_t *value)
UNSUPPORTED(int, drmGetDevice, int fd, drmDevicePtr *device)
UNSUPPORTED(int, drmGetDevice2, int fd, uint32_t flags, drmDevicePtr *device)
UNSUPPORTED(int, drmGetDeviceFromDevId, dev_t id, uint32_t flags, drmDevicePtr *device)
UNSUPPORTED(int, drmGetMagic, int fd, drm_magic_t *magic)
UNSUPPORTED(int, drmGetNodeTypeFromFd, int fd)
UNSUPPORTED(int, drmIoctl, int fd, unsigned long request, void *argument)
UNSUPPORTED(int, drmModeCreateDumbBuffer, int fd, uint32_t width, uint32_t height, uint32_t bpp,
	uint32_t flags, uint32_t *handle, uint32_t *pitch, uint64_t *size)
UNSUPPORTED(int, drmModeCreateLease, int fd, const uint32_t *objects, int count, int flags, uint32_t *lessee)
UNSUPPORTED(int, drmModeDestroyDumbBuffer, int fd, uint32_t handle)
UNSUPPORTED(int, drmModeMapDumbBuffer, int fd, uint32_t handle, uint64_t *offset)
UNSUPPORTED(int, drmPrimeFDToHandle, int fd, int prime, uint32_t *handle)
UNSUPPORTED(int, drmPrimeHandleToFD, int fd, uint32_t handle, uint32_t flags, int *prime)
UNSUPPORTED(int, drmSetMaster, int fd)
UNSUPPORTED(int, drmSyncobjCreate, int fd, uint32_t flags, uint32_t *handle)
UNSUPPORTED(int, drmSyncobjDestroy, int fd, uint32_t handle)
UNSUPPORTED(int, drmSyncobjExportSyncFile, int fd, uint32_t handle, int *file)
UNSUPPORTED(int, drmSyncobjFDToHandle, int fd, int object, uint32_t *handle)
UNSUPPORTED(int, drmSyncobjHandleToFD, int fd, uint32_t handle, int *object)
UNSUPPORTED(int, drmSyncobjImportSyncFile, int fd, uint32_t handle, int file)
UNSUPPORTED(int, drmSyncobjTimelineSignal, int fd, const uint32_t *handles, uint64_t *points, uint32_t count)
UNSUPPORTED(int, drmSyncobjTimelineWait, int fd, uint32_t *handles, uint64_t *points, unsigned count,
	int64_t timeout, unsigned flags, uint32_t *first)
UNSUPPORTED(int, drmSyncobjTransfer, int fd, uint32_t dst, uint64_t dst_point, uint32_t src,
	uint64_t src_point, uint32_t flags)
