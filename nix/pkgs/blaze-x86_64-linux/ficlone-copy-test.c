/* Checks ficlone-copy.c on the real library, linked before libc as blaze.nix links it; blaze.nix
 * runs it when it builds the library. Rules (README.md, "What the library changes"):
 * 1. When the file system refuses FICLONE from a readable regular file into a writable regular
 *    file not opened for appending, the library answers 0 and the target holds exactly the
 *    source's bytes, whatever their size and whatever the target held before.
 * 2. Any other refused FICLONE gets the kernel's own answer, and the target keeps its bytes.
 * Sources of rule 1 are memfds. Their file system cannot share blocks with another memfd
 * (EOPNOTSUPP, so the library copies with copy_file_range) or with a file in the working folder
 * (EXDEV, so it reads and writes), on any build machine. The kernel's own answer comes from the
 * raw system call, which the library does not see. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#define FICLONE 0x40049409UL
#define SEED 0x13141105u
#define RANDOM_SIZES 200

static unsigned state = SEED;
static unsigned next(void) {
    state ^= state << 13;
    state ^= state >> 17;
    state ^= state << 5;
    return state;
}

static int failures;
static void fail(const char *what, size_t size, int cross) {
    fprintf(stderr, "FAIL: %s (size %zu, target %s)\n", what, size, cross ? "file" : "memfd");
    failures++;
}

static unsigned char *bytes(size_t size, unsigned char salt) {
    unsigned char *out = malloc(size ? size : 1);
    for (size_t i = 0; i < size; i++) out[i] = (unsigned char)(next() ^ salt);
    return out;
}

static int filled(int fd, const unsigned char *data, size_t size) {
    if (ftruncate(fd, 0) != 0) return -1;
    for (size_t done = 0; done < size;) {
        ssize_t n = pwrite(fd, data + done, size - done, (off_t)done);
        if (n <= 0) return -1;
        done += (size_t)n;
    }
    return 0;
}

static int holds(int fd, const unsigned char *data, size_t size) {
    struct stat st;
    if (fstat(fd, &st) != 0 || (size_t)st.st_size != size) return 0;
    unsigned char *seen = malloc(size ? size : 1);
    size_t done = 0;
    while (done < size) {
        ssize_t n = pread(fd, seen + done, size - done, (off_t)done);
        if (n <= 0) break;
        done += (size_t)n;
    }
    int same = done == size && memcmp(seen, data, size) == 0;
    free(seen);
    return same;
}

static int target(int cross) {
    if (!cross) return memfd_create("target", 0);
    return open("ficlone-copy-test.target", O_RDWR | O_CREAT | O_TRUNC, 0600);
}

/* Rule 1 on one source size, into a memfd or a file, over a target that held other bytes. */
static void copies(size_t size, int cross) {
    unsigned char *source_bytes = bytes(size, 0x5a);
    size_t before = next() % (2 * size + 100);
    unsigned char *target_bytes = bytes(before, 0xa5);
    int source = memfd_create("source", 0), fd = target(cross);
    if (source < 0 || fd < 0 || filled(source, source_bytes, size) != 0 ||
        filled(fd, target_bytes, before) != 0) {
        perror("setting up a case");
        exit(2);
    }
    if (ioctl(fd, FICLONE, source) != 0) fail(strerror(errno), size, cross);
    else if (!holds(fd, source_bytes, size)) fail("the target does not hold the source's bytes", size, cross);
    close(source);
    close(fd);
    free(source_bytes);
    free(target_bytes);
}

/* The target's bytes through a descriptor of its own, which can read a target opened write-only. */
static int reopened(int fd, int flags) {
    char path[64];
    snprintf(path, sizeof path, "/proc/self/fd/%d", fd);
    return open(path, flags);
}

static const unsigned char kept[] = "the target's own bytes";
static const unsigned char given[] = "the source's bytes, longer than the target's";

/* Every pair of a source kind and a target kind, against the kernel's own answer for the pair:
 * where the kernel refuses to share a readable regular file into a writable regular file not
 * opened for appending, the library copies (rule 1); otherwise it gives the kernel's answer and
 * the target keeps its bytes (rule 2). */
static int pairs(void) {
    static const char *sources[] = {"memfd", "write-only file", "pipe", "socket", "folder",
                                    "/dev/null", "closed descriptor"};
    static const char *targets[] = {"memfd", "file", "write-only file", "read-only file",
                                    "appending file"};
    int count = 0;
    for (int s = 0; s < 7; s++) {
        for (int t = 0; t < 5; t++, count++) {
            int ends[2] = {-1, -1}, source = -1;
            switch (s) {
                case 0: source = memfd_create("source", 0); break;
                case 1: source = open("ficlone-copy-test.source", O_WRONLY | O_CREAT | O_TRUNC, 0600); break;
                case 2: if (pipe(ends) == 0) source = ends[0]; break;
                case 3: if (socketpair(AF_UNIX, SOCK_STREAM, 0, ends) == 0) source = ends[0]; break;
                case 4: source = open(".", O_RDONLY | O_DIRECTORY); break;
                case 5: source = open("/dev/null", O_RDONLY); break;
                case 6: source = 1000; break;
            }
            if (s < 2 && (source < 0 || write(source, given, sizeof given) != sizeof given)) source = -1;
            int fd = t == 0 ? memfd_create("target", 0) : -1;
            if (t > 0) {
                static const int flags[] = {0, O_RDWR, O_WRONLY, O_RDONLY, O_RDWR | O_APPEND};
                close(open("ficlone-copy-test.target", O_WRONLY | O_CREAT | O_TRUNC, 0600));
                fd = open("ficlone-copy-test.target", flags[t]);
            }
            int writer = fd < 0 ? -1 : reopened(fd, O_RDWR);
            if (source < 0 || writer < 0 || filled(writer, kept, sizeof kept) != 0) {
                fprintf(stderr, "setting up %s into %s: %s\n", sources[s], targets[t], strerror(errno));
                exit(2);
            }
            errno = 0;
            long kernel = syscall(SYS_ioctl, fd, FICLONE, source);
            int kernel_errno = errno;
            if (kernel == 0 || filled(writer, kept, sizeof kept) != 0) {
                fprintf(stderr, "the kernel shared %s into %s: the pair is not tested\n", sources[s], targets[t]);
                exit(1);
            }
            int copies = s == 0 && t <= 2 &&
                         (kernel_errno == EOPNOTSUPP || kernel_errno == EXDEV || kernel_errno == EINVAL);
            errno = 0;
            int library = ioctl(fd, FICLONE, source);
            int library_errno = errno;
            int reader = reopened(fd, O_RDONLY);
            if (copies ? library != 0 || !holds(reader, given, sizeof given)
                       : library != -1 || library_errno != kernel_errno || !holds(reader, kept, sizeof kept)) {
                fprintf(stderr, "FAIL: %s into %s: the kernel said %s; the library answered %d (%s) and the target %s\n",
                        sources[s], targets[t], strerror(kernel_errno), library, strerror(library_errno),
                        holds(reader, given, sizeof given) ? "holds the source's bytes"
                        : holds(reader, kept, sizeof kept) ? "kept its bytes" : "holds other bytes");
                failures++;
            }
            close(reader);
            close(writer);
            close(fd);
            if (s != 6) close(source);
            if (ends[1] >= 0) close(ends[1]);
        }
    }
    unlink("ficlone-copy-test.source");
    return count;
}

int main(void) {
    /* First, so that a machine whose kernel shares these blocks stops before the sizes. */
    int kinds = pairs();

    static const size_t edges[] = {0, 1, 4095, 4096, 4097, 65535, 65536, 65537, 131073, 1048579};
    int sizes = 0;
    for (int cross = 0; cross <= 1; cross++) {
        for (size_t i = 0; i < sizeof edges / sizeof *edges; i++, sizes++) copies(edges[i], cross);
        for (int i = 0; i < RANDOM_SIZES; i++, sizes++) copies(next() % (1 << 20), cross);
    }

    int ends[2], waiting = 0;
    if (pipe(ends) != 0 || write(ends[1], "12345", 5) != 5) {
        perror("setting up FIONREAD");
        return 2;
    }
    int answer = ioctl(ends[0], FIONREAD, &waiting);
    if (answer != 0 || waiting != 5) {
        fprintf(stderr, "FAIL: FIONREAD on a pipe with 5 bytes answered %d and counted %d\n", answer, waiting);
        failures++;
    }

    unlink("ficlone-copy-test.target");
    printf("ficlone-copy: %d kind pairs, %d sizes (seed 0x%x) and FIONREAD, %d failed\n", kinds, sizes,
           SEED, failures);
    return failures != 0;
}
