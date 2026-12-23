/* Linux interfaces missing from Darwin, force-included into ported packages.
 * compat.c provides the functions as hidden symbols, so each image binds to
 * its own copy and system libraries keep the originals. */
#ifndef ATOWM_COMPAT_H
#define ATOWM_COMPAT_H
#ifndef __ASSEMBLER__
#ifndef _DARWIN_C_SOURCE
#define _DARWIN_C_SOURCE 1
#endif
#include <crt_externs.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>
#include <xlocale.h>
#ifdef __cplusplus
extern "C" {
#endif

#define SOCK_CLOEXEC 0x10000000
#define SOCK_NONBLOCK 0x20000000
#define MSG_CMSG_CLOEXEC 0x40000000
#undef MSG_NOSIGNAL
#define MSG_NOSIGNAL 0x20000000
#define SO_PEERCRED 0x7001
#define SO_DOMAIN 0x7002
/* Local sockets have no packet type. Callers here exchange single messages. */
#undef SOCK_SEQPACKET
#define SOCK_SEQPACKET SOCK_STREAM
struct ucred { pid_t pid; uid_t uid; gid_t gid; };

/* epoll-shim only forward-declares this POSIX structure. */
struct itimerspec { struct timespec it_interval, it_value; };

int accept4(int fd, struct sockaddr *address, socklen_t *length, int flags);
int ppoll(struct pollfd *fds, nfds_t count, const struct timespec *timeout, const sigset_t *mask);
int pipe2(int fds[2], int flags);
int posix_fallocate(int fd, off_t offset, off_t length);
int execvpe(const char *file, char *const argv[], char *const envp[]);

#define MFD_CLOEXEC 1U
#define MFD_ALLOW_SEALING 2U
/* Darwin cannot seal, and rejects the request. Callers treat it as a hint. */
#define F_ADD_SEALS 1033
#define F_SEAL_SEAL 1
#define F_SEAL_SHRINK 2
#define F_SEAL_GROW 4
int memfd_create(const char *name, unsigned flags);

/* No real-time signals. Callers size their tables with this. */
#define SIGRTMAX NSIG
#define program_invocation_short_name ((char *)getprogname())
#define environ (*_NSGetEnviron())
#define st_atim st_atimespec
#define st_mtim st_mtimespec
#define st_ctim st_ctimespec

int atowm_setname(const char *name);
#define pthread_setname_np(thread, name) atowm_setname(name)
void *atowm_reallocarray(void *pointer, size_t count, size_t size);
#define reallocarray atowm_reallocarray

#ifdef __cplusplus
}
#endif
#endif
#endif
