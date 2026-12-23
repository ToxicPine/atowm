/* See atowm-compat.h. Overrides keep the system names but stay hidden, so
 * they reach the originals through dlsym instead of recursing. */
#include "atowm-compat.h"
#undef pthread_setname_np
#include <dlfcn.h>
#include <errno.h>
#include <limits.h>
#include <semaphore.h>
#include <stdio.h>
#include <string.h>
#include <sys/ucred.h>
#include <sys/un.h>
#include <wordexp.h>

#define REAL(name) \
	static __typeof__(&name) real; \
	if (!real) real = (__typeof__(&name))dlsym(RTLD_NEXT, #name)

static int flagged(int fd, int cloexec, int nonblock) {
	if (fd < 0) return fd;
	if ((cloexec && fcntl(fd, F_SETFD, FD_CLOEXEC) < 0) ||
			(nonblock && fcntl(fd, F_SETFL, O_NONBLOCK) < 0)) {
		int error = errno;
		close(fd);
		errno = error;
		return -1;
	}
	return fd;
}

int socket(int domain, int type, int protocol) {
	REAL(socket);
	return flagged(real(domain, type & ~(SOCK_CLOEXEC | SOCK_NONBLOCK), protocol),
		type & SOCK_CLOEXEC, type & SOCK_NONBLOCK);
}

int socketpair(int domain, int type, int protocol, int fds[2]) {
	REAL(socketpair);
	if (real(domain, type & ~(SOCK_CLOEXEC | SOCK_NONBLOCK), protocol, fds) < 0) return -1;
	if (flagged(fds[0], type & SOCK_CLOEXEC, type & SOCK_NONBLOCK) < 0) {
		close(fds[1]);
		return -1;
	}
	if (flagged(fds[1], type & SOCK_CLOEXEC, type & SOCK_NONBLOCK) < 0) {
		close(fds[0]);
		return -1;
	}
	return 0;
}

int accept4(int fd, struct sockaddr *address, socklen_t *length, int flags) {
	/* An accepted Darwin socket inherits O_NONBLOCK from its listener. */
	int peer = accept(fd, address, length);
	if (peer >= 0 && !(flags & SOCK_NONBLOCK)) fcntl(peer, F_SETFL, 0);
	return flagged(peer, flags & SOCK_CLOEXEC, flags & SOCK_NONBLOCK);
}

int pipe2(int fds[2], int flags) {
	if (pipe(fds) < 0) return -1;
	if (flagged(fds[0], flags & O_CLOEXEC, flags & O_NONBLOCK) < 0) {
		close(fds[1]);
		return -1;
	}
	if (flagged(fds[1], flags & O_CLOEXEC, flags & O_NONBLOCK) < 0) {
		close(fds[0]);
		return -1;
	}
	return 0;
}

int getsockopt(int fd, int level, int option, void *value, socklen_t *length) {
	REAL(getsockopt);
	if (level == SOL_SOCKET && option == SO_DOMAIN) {
		struct sockaddr_storage address;
		socklen_t size = sizeof(address);
		if (*length < sizeof(int)) {
			errno = EINVAL;
			return -1;
		}
		if (getsockname(fd, (struct sockaddr *)&address, &size) < 0) return -1;
		*(int *)value = address.ss_family;
		*length = sizeof(int);
		return 0;
	}
	if (level != SOL_SOCKET || option != SO_PEERCRED) return real(fd, level, option, value, length);
	struct xucred credentials;
	struct ucred *peer = value;
	socklen_t size = sizeof(credentials);
	if (*length < sizeof(*peer)) {
		errno = EINVAL;
		return -1;
	}
	if (real(fd, SOL_LOCAL, LOCAL_PEERCRED, &credentials, &size) < 0) return -1;
	size = sizeof(peer->pid);
	if (real(fd, SOL_LOCAL, LOCAL_PEERPID, &peer->pid, &size) < 0) return -1;
	peer->uid = credentials.cr_uid;
	peer->gid = credentials.cr_gid;
	*length = sizeof(*peer);
	return 0;
}

ssize_t recvmsg(int fd, struct msghdr *message, int flags) {
	REAL(recvmsg);
	ssize_t received = real(fd, message, flags & ~MSG_CMSG_CLOEXEC);
	if (received < 0 || !(flags & MSG_CMSG_CLOEXEC)) return received;
	for (struct cmsghdr *c = CMSG_FIRSTHDR(message); c; c = CMSG_NXTHDR(message, c)) {
		if (c->cmsg_level != SOL_SOCKET || c->cmsg_type != SCM_RIGHTS) continue;
		int *fds = (int *)CMSG_DATA(c);
		for (size_t i = 0; i < (c->cmsg_len - CMSG_LEN(0)) / sizeof(int); i++)
			fcntl(fds[i], F_SETFD, FD_CLOEXEC);
	}
	return received;
}

static void quiet(int fd, int flags) {
	int on = 1;
	if (flags & MSG_NOSIGNAL) setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &on, sizeof(on));
}

ssize_t sendmsg(int fd, const struct msghdr *message, int flags) {
	REAL(sendmsg);
	quiet(fd, flags);
	return real(fd, message, flags & ~MSG_NOSIGNAL);
}

ssize_t send(int fd, const void *data, size_t size, int flags) {
	REAL(send);
	quiet(fd, flags);
	return real(fd, data, size, flags & ~MSG_NOSIGNAL);
}

/* POSIX shared memory can only be sized once on Darwin and refuses fchmod.
 * An unlinked file supports every operation Wayland clients need. */
static int anonymous(int cloexec) {
	const char *directory = getenv("TMPDIR");
	char path[PATH_MAX];
	snprintf(path, sizeof(path), "%s/wl-shm.XXXXXX", directory && *directory ? directory : "/tmp");
	int fd = mkostemp(path, cloexec ? O_CLOEXEC : 0);
	if (fd >= 0) unlink(path);
	return fd;
}

int memfd_create(const char *name, unsigned flags) {
	return anonymous(flags & MFD_CLOEXEC);
}

int posix_fallocate(int fd, off_t offset, off_t length) {
	struct stat info;
	if (offset < 0 || length <= 0) return EINVAL;
	if (fstat(fd, &info) < 0) return errno;
	if (info.st_size >= offset + length) return 0;
	fstore_t store = { F_ALLOCATEALL, F_PEOFPOSMODE, 0, offset + length - info.st_size, 0 };
	if (fcntl(fd, F_PREALLOCATE, &store) < 0 && errno == ENOSPC) return ENOSPC;
	return ftruncate(fd, offset + length) < 0 ? errno : 0;
}

int ppoll(struct pollfd *fds, nfds_t count, const struct timespec *timeout, const sigset_t *mask) {
	int milliseconds = -1;
	if (timeout) {
		int64_t total = (int64_t)timeout->tv_sec * 1000 + (timeout->tv_nsec + 999999) / 1000000;
		milliseconds = total > INT_MAX ? INT_MAX : (int)total;
	}
	sigset_t previous;
	if (mask) pthread_sigmask(SIG_SETMASK, mask, &previous);
	int result = poll(fds, count, milliseconds);
	int error = errno;
	if (mask) pthread_sigmask(SIG_SETMASK, &previous, NULL);
	errno = error;
	return result;
}

/* Darwin expands words in a child process, and reports a syntax error when it
 * cannot collect that child. Compositors ignore SIGCHLD to avoid zombies. */
int wordexp(const char *restrict words, wordexp_t *restrict result, int flags) {
	REAL(wordexp);
	struct sigaction standard = { .sa_handler = SIG_DFL }, before;
	sigaction(SIGCHLD, &standard, &before);
	int status = real(words, result, flags);
	sigaction(SIGCHLD, &before, NULL);
	return status;
}

int execvpe(const char *file, char *const argv[], char *const envp[]) {
	const char *path = getenv("PATH");
	if (strchr(file, '/') || !path) return execve(file, argv, envp);
	int error = ENOENT;
	for (const char *end; *path; path = *end ? end + 1 : end) {
		char candidate[PATH_MAX];
		end = path + strcspn(path, ":");
		snprintf(candidate, sizeof(candidate), "%.*s/%s", (int)(end - path), path, file);
		execve(candidate, argv, envp);
		if (errno == EACCES) error = EACCES;
		else if (errno != ENOENT && errno != ENOTDIR) return -1;
	}
	errno = error;
	return -1;
}

int atowm_setname(const char *name) { return pthread_setname_np(name) ? errno : 0; }

void *atowm_reallocarray(void *pointer, size_t count, size_t size) {
	size_t bytes;
	if (__builtin_mul_overflow(count, size, &bytes)) {
		errno = ENOMEM;
		return NULL;
	}
	return realloc(pointer, bytes);
}
