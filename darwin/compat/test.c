/* Contracts that Wayland's transport depends on. */
#include <assert.h>
#include <errno.h>
#include <libevdev/libevdev.h>
#include <semaphore.h>
#include <string.h>
#include <sys/un.h>
#include <threads.h>
#include <wordexp.h>

static int cloexec(int fd) { return fcntl(fd, F_GETFD) & FD_CLOEXEC; }

static int post(void *semaphore) { return sem_post(semaphore); }

int main(void) {
	int pair[2];
	assert(!socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0, pair));
	assert(cloexec(pair[0]) && cloexec(pair[1]));
	assert(fcntl(pair[0], F_GETFL) & O_NONBLOCK);

	struct ucred peer;
	socklen_t size = sizeof(peer);
	assert(!getsockopt(pair[0], SOL_SOCKET, SO_PEERCRED, &peer, &size));
	assert(peer.pid == getpid() && peer.uid == getuid() && peer.gid == getgid());

	/* Compositors expand paths in their configuration while ignoring children. */
	wordexp_t words;
	signal(SIGCHLD, SIG_IGN);
	assert(!wordexp("'a b' c", &words, 0) && words.we_wordc == 2);
	assert(!strcmp(words.we_wordv[0], "a b") && signal(SIGCHLD, SIG_DFL) == SIG_IGN);

	/* A Wayland pool is resized in place and shared by descriptor. */
	int memory = memfd_create("test", MFD_CLOEXEC);
	assert(memory >= 0 && !posix_fallocate(memory, 0, 4096) && !posix_fallocate(memory, 0, 65536));
	struct stat info;
	assert(!fstat(memory, &info) && info.st_size == 65536 && info.st_nlink == 0);

	char byte = 'x', control[CMSG_SPACE(sizeof(int))];
	struct iovec data = { &byte, 1 };
	struct msghdr message = { .msg_iov = &data, .msg_iovlen = 1,
		.msg_control = control, .msg_controllen = sizeof(control) };
	struct cmsghdr *header = CMSG_FIRSTHDR(&message);
	*header = (struct cmsghdr){ CMSG_LEN(sizeof(int)), SOL_SOCKET, SCM_RIGHTS };
	memcpy(CMSG_DATA(header), &memory, sizeof(int));
	assert(sendmsg(pair[0], &message, MSG_NOSIGNAL) == 1);
	message.msg_controllen = sizeof(control);
	assert(recvmsg(pair[1], &message, MSG_CMSG_CLOEXEC) == 1);
	int received;
	memcpy(&received, CMSG_DATA(CMSG_FIRSTHDR(&message)), sizeof(int));
	assert(received != memory && cloexec(received));

	/* A dead peer is an error, never a SIGPIPE. */
	close(pair[1]);
	message.msg_control = NULL;
	message.msg_controllen = 0;
	assert(sendmsg(pair[0], &message, MSG_NOSIGNAL) == -1 && errno == EPIPE);

	sem_t semaphore;
	thrd_t thread;
	assert(!sem_init(&semaphore, 0, 0));
	assert(thrd_create(&thread, post, &semaphore) == thrd_success);
	assert(!sem_wait(&semaphore) && thrd_join(thread, NULL) == thrd_success);

	assert(libevdev_event_code_from_name(EV_KEY, "BTN_LEFT") == BTN_LEFT);
	assert(!strcmp(libevdev_event_code_get_name(EV_KEY, KEY_A), "KEY_A"));
	return 0;
}
