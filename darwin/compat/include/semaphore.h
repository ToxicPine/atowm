/* Darwin declares sem_init but only implements named semaphores. */
#ifndef ATOWM_SEMAPHORE_H
#define ATOWM_SEMAPHORE_H
#include <errno.h>
#include <pthread.h>
typedef struct { pthread_mutex_t lock; pthread_cond_t ready; unsigned value; } atowm_sem_t;
#define sem_t atowm_sem_t
#define SEM_FAILED ((sem_t *)0)

static inline int atowm_sem_init(sem_t *s, int shared, unsigned value) {
	if (shared) { errno = ENOSYS; return -1; }
	s->value = value;
	pthread_mutex_init(&s->lock, NULL);
	pthread_cond_init(&s->ready, NULL);
	return 0;
}
static inline int atowm_sem_destroy(sem_t *s) {
	pthread_cond_destroy(&s->ready);
	return pthread_mutex_destroy(&s->lock);
}
static inline int atowm_sem_post(sem_t *s) {
	pthread_mutex_lock(&s->lock);
	s->value++;
	pthread_cond_signal(&s->ready);
	return pthread_mutex_unlock(&s->lock);
}
static inline int atowm_sem_wait(sem_t *s) {
	pthread_mutex_lock(&s->lock);
	while (!s->value) pthread_cond_wait(&s->ready, &s->lock);
	s->value--;
	return pthread_mutex_unlock(&s->lock);
}
#define sem_init atowm_sem_init
#define sem_destroy atowm_sem_destroy
#define sem_post atowm_sem_post
#define sem_wait atowm_sem_wait
#endif
