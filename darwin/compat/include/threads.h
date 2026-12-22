/* The part of C11 threads used by foot and fcft. */
#ifndef ATOWM_THREADS_H
#define ATOWM_THREADS_H
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdlib.h>
#define thread_local _Thread_local
#define ONCE_FLAG_INIT PTHREAD_ONCE_INIT
enum { thrd_success, thrd_busy, thrd_error, thrd_nomem, thrd_timedout };
enum { mtx_plain = 0, mtx_recursive = 1, mtx_timed = 2 };
typedef pthread_t thrd_t;
typedef pthread_mutex_t mtx_t;
typedef pthread_cond_t cnd_t;
typedef pthread_once_t once_flag;
typedef int (*thrd_start_t)(void *);
struct atowm_thread { thrd_start_t run; void *data; };

static inline void *atowm_thread_main(void *data) {
	struct atowm_thread thread = *(struct atowm_thread *)data;
	free(data);
	return (void *)(intptr_t)thread.run(thread.data);
}
static inline int thrd_create(thrd_t *id, thrd_start_t run, void *data) {
	struct atowm_thread *thread = malloc(sizeof(*thread));
	if (!thread) return thrd_nomem;
	thread->run = run;
	thread->data = data;
	if (!pthread_create(id, NULL, atowm_thread_main, thread)) return thrd_success;
	free(thread);
	return thrd_error;
}
static inline int thrd_join(thrd_t id, int *result) {
	void *value;
	if (pthread_join(id, &value)) return thrd_error;
	if (result) *result = (int)(intptr_t)value;
	return thrd_success;
}
static inline thrd_t thrd_current(void) { return pthread_self(); }
static inline void thrd_yield(void) { sched_yield(); }
static inline int mtx_init(mtx_t *mutex, int type) {
	pthread_mutexattr_t attributes;
	pthread_mutexattr_init(&attributes);
	if (type & mtx_recursive) pthread_mutexattr_settype(&attributes, PTHREAD_MUTEX_RECURSIVE);
	int error = pthread_mutex_init(mutex, &attributes);
	pthread_mutexattr_destroy(&attributes);
	return error ? thrd_error : thrd_success;
}
static inline void mtx_destroy(mtx_t *mutex) { pthread_mutex_destroy(mutex); }
static inline int mtx_lock(mtx_t *mutex) { return pthread_mutex_lock(mutex) ? thrd_error : thrd_success; }
static inline int mtx_unlock(mtx_t *mutex) { return pthread_mutex_unlock(mutex) ? thrd_error : thrd_success; }
static inline int cnd_init(cnd_t *c) { return pthread_cond_init(c, NULL) ? thrd_error : thrd_success; }
static inline void cnd_destroy(cnd_t *c) { pthread_cond_destroy(c); }
static inline int cnd_signal(cnd_t *c) { return pthread_cond_signal(c) ? thrd_error : thrd_success; }
static inline int cnd_broadcast(cnd_t *c) { return pthread_cond_broadcast(c) ? thrd_error : thrd_success; }
static inline int cnd_wait(cnd_t *c, mtx_t *m) { return pthread_cond_wait(c, m) ? thrd_error : thrd_success; }
static inline void call_once(once_flag *flag, void (*run)(void)) { pthread_once(flag, run); }
#endif
