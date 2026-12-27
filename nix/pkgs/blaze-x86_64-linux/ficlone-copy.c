/* Blaze 0.20261105.4 places every file it builds with ioctl(FICLONE), which shares the store's
 * blocks, and stops when the file system cannot share them, as ext4 and tmpfs cannot
 * ("blaze does not copy instead"). blaze.nix makes this library the first one blaze loads, so
 * its ioctl comes before libc's: a FICLONE the file system refuses for the reasons blaze's own
 * refuses_sharing names (EOPNOTSUPP, EXDEV, EINVAL), from a readable regular file into a
 * writable one, writes a copy of the bytes instead, which leaves the same file a clone leaves.
 * Every other call gets libc's answer unchanged. ficlone-copy-test.c checks both.
 *
 * It is linked into blaze's own program only, never set in LD_PRELOAD, so the build scripts,
 * tests and programs blaze starts never load it. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <sys/stat.h>
#include <unistd.h>

/* _IOW(0x94, 9, int) of linux/fs.h. */
#define FICLONE 0x40049409UL

static int copy_bytes(int source, int target, off_t size) {
    off_t in = 0, out = 0;
    while (in < size) {
        ssize_t n = copy_file_range(source, &in, target, &out, (size_t)(size - in), 0);
        if (n > 0) continue;
        if (n == 0) { errno = EIO; return -1; }
        /* copy_file_range refuses some pairs of file systems; read and write instead. */
        if (errno != EXDEV && errno != EINVAL && errno != EOPNOTSUPP && errno != ENOSYS) return -1;
        char buf[1 << 16];
        while (in < size) {
            ssize_t got = pread(source, buf, sizeof buf, in);
            if (got <= 0) { if (got == 0) errno = EIO; return -1; }
            for (ssize_t done = 0; done < got;) {
                ssize_t put = pwrite(target, buf + done, (size_t)(got - done), out);
                if (put < 0) return -1;
                done += put;
                out += put;
            }
            in += got;
        }
    }
    return 0;
}

int ioctl(int fd, unsigned long request, ...) {
    static int (*libc_ioctl)(int, unsigned long, ...);
    va_list ap;
    va_start(ap, request);
    void *arg = va_arg(ap, void *);
    va_end(ap);
    if (!libc_ioctl) libc_ioctl = (int (*)(int, unsigned long, ...))dlsym(RTLD_NEXT, "ioctl");
    int answer = libc_ioctl(fd, request, arg);
    if (answer == 0 || request != FICLONE) return answer;
    int refused = errno;
    if (refused != EOPNOTSUPP && refused != EXDEV && refused != EINVAL) return answer;
    int source = (int)(long)arg;
    int in = fcntl(source, F_GETFL), out = fcntl(fd, F_GETFL);
    struct stat st;
    /* The kernel refuses to share before it checks the descriptors, so copy only what it would
     * have shared: a readable regular file into a writable regular file not opened for
     * appending. Anything else keeps the refusal and the target's bytes; ftruncate refuses a
     * target that is not a regular file opened for writing. */
    if ((in & O_ACCMODE) == O_WRONLY || (out & O_APPEND) || fstat(source, &st) != 0 ||
        !S_ISREG(st.st_mode) || ftruncate(fd, 0) != 0) {
        errno = refused;
        return -1;
    }
    if (copy_bytes(source, fd, st.st_size) != 0) return -1;
    return 0;
}
