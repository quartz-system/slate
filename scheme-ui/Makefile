TINYSCHEME ?= ../../quartz-cli/build/tinyscheme
TINYSCHEME_SOURCE ?= ../../quartz-cli/build/scheme.c
CC ?= cc
CFLAGS ?= -O2

.PHONY: all check
all: build/slate-review

build/slate-review: review.c $(TINYSCHEME_SOURCE) $(TINYSCHEME)/scheme-private.h
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c17 -D_DEFAULT_SOURCE -DSTANDALONE=0 -DUSE_DL=0 \
		-I"$(TINYSCHEME)" $$(pkg-config --cflags gtk4) $(LDFLAGS) \
		-o "$@" review.c "$(TINYSCHEME_SOURCE)" $$(pkg-config --libs gtk4) -lm $(LDLIBS)

check: all
	build/slate-review --check review.scm "Disposable disk plan"
