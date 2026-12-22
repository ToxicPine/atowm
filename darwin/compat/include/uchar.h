/* wchar_t already holds UTF-32 on Darwin in a UTF-8 locale. */
#ifndef ATOWM_UCHAR_H
#define ATOWM_UCHAR_H
#include <wchar.h>
#include <stdint.h>
#ifndef __cplusplus
typedef uint16_t char16_t;
typedef uint32_t char32_t;
#endif
#define __STDC_UTF_32__ 1
#ifndef __STDC_ISO_10646__
#define __STDC_ISO_10646__ 201103L
#endif
static inline size_t mbrtoc32(char32_t *out, const char *in, size_t size, mbstate_t *state) {
	wchar_t wide;
	size_t result = mbrtowc(&wide, in, size, state);
	if (out && result < (size_t)-2) *out = (char32_t)wide;
	return result;
}
static inline size_t c32rtomb(char *out, char32_t in, mbstate_t *state) {
	return wcrtomb(out, (wchar_t)in, state);
}
#endif
