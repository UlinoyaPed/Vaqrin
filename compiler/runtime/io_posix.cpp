#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#define _DEFAULT_SOURCE
#define _FILE_OFFSET_BITS 64

#if defined(__linux__)
#include "reactor_linux.h"
#include <sys/random.h>
#elif defined(__APPLE__)
#include <crt_externs.h>
#include <mach-o/dyld.h>
#include <sys/random.h>
#endif
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <locale.h>
#include <pthread.h>
#include <signal.h>
#include <stdlib.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

static void set_error(int32_t *out_error, int value) {
    if (out_error) *out_error = value;
}

template <class Operation>
static auto retry_interrupted(Operation operation) {
    auto result = operation();
    while (result < 0 && errno == EINTR) result = operation();
    return result;
}

static ssize_t write_without_sigpipe(int fd, const void *data, size_t length, int32_t &reason) {
    sigset_t set, previous, pending;
    sigemptyset(&set);
    sigaddset(&set, SIGPIPE);
    reason = pthread_sigmask(SIG_BLOCK, &set, &previous);
    if (reason != 0) return -1;
    const int pending_result = sigpending(&pending);
    if (pending_result < 0) {
        reason = errno;
        pthread_sigmask(SIG_SETMASK, &previous, nullptr);
        return -1;
    }
    const auto written = retry_interrupted([&] { return write(fd, data, length); });
    reason = written < 0 ? errno : 0;
    if (reason == EPIPE && sigismember(&pending, SIGPIPE) == 0) {
#if defined(__APPLE__)
        // Darwin has no sigtimedwait. A write-induced SIGPIPE belongs to this thread.
        sigset_t generated;
        if (sigpending(&generated) == 0 && sigismember(&generated, SIGPIPE) == 1) {
            int signal_number = 0;
            sigwait(&set, &signal_number);
        }
#else
        struct timespec now{};
        retry_interrupted([&] { return sigtimedwait(&set, nullptr, &now); });
#endif
    }
    pthread_sigmask(SIG_SETMASK, &previous, nullptr);
    return written;
}

static int file_kind(mode_t mode) {
    if (S_ISREG(mode)) return 0;
    if (S_ISDIR(mode)) return 1;
    if (S_ISLNK(mode)) return 2;
    if (S_ISCHR(mode) || S_ISBLK(mode) || S_ISFIFO(mode)) return 3;
    if (S_ISSOCK(mode)) return 4;
    return 5;
}

static void write_metadata(const struct stat *value, uint64_t *size, uint32_t *mode,
                           int64_t *modified, int32_t *kind,
                           uint64_t *device, uint64_t *inode) {
    if (size) *size = value->st_size < 0 ? 0u : (uint64_t)value->st_size;
    if (mode) *mode = (uint32_t)(value->st_mode & 07777);
#if defined(__APPLE__)
    if (modified) *modified = static_cast<int64_t>(value->st_mtimespec.tv_sec);
#else
    if (modified) *modified = static_cast<int64_t>(value->st_mtim.tv_sec);
#endif
    if (kind) *kind = (int32_t)file_kind(value->st_mode);
    if (device) *device = static_cast<uint64_t>(value->st_dev);
    if (inode) *inode = static_cast<uint64_t>(value->st_ino);
}

namespace {

pthread_mutex_t environment_mutex = PTHREAD_MUTEX_INITIALIZER;
pthread_once_t hash_seed_once = PTHREAD_ONCE_INIT;
uint64_t hash_seed[2];
int32_t hash_seed_error;

struct EnvironmentLock {
    const int status = pthread_mutex_lock(&environment_mutex);
    ~EnvironmentLock() {
        if (status == 0) pthread_mutex_unlock(&environment_mutex);
    }
};

void free_environment(char **entries, size_t count) {
    for (size_t index = 0; index < count; ++index) free(entries[index]);
    free(entries);
}

#if defined(__APPLE__)
// Each waiter stays linked until it reacquires the queue lock. A waker signals
// only waiters for the requested address, even when multiple addresses hash alike.
struct AddressWaiter {
    const uint32_t *address;
    AddressWaiter *next;
    pthread_cond_t condition = PTHREAD_COND_INITIALIZER;
    bool notified = false;
};

struct AddressWaitQueue {
    pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
    AddressWaiter *first = nullptr;
};

AddressWaitQueue address_wait_queues[64];

AddressWaitQueue &wait_queue(const uint32_t *address) {
    return address_wait_queues[(reinterpret_cast<uintptr_t>(address) >> 2) % 64];
}

// Return 1 with a positive delay, 0 when the deadline has elapsed, or -1 on failure.
int monotonic_delay(timespec deadline, timespec &remaining) {
    timespec now{};
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) return -1;
    if (deadline.tv_sec < now.tv_sec ||
        (deadline.tv_sec == now.tv_sec && deadline.tv_nsec <= now.tv_nsec))
        return 0;
    remaining = {deadline.tv_sec - now.tv_sec, deadline.tv_nsec - now.tv_nsec};
    if (remaining.tv_nsec < 0) {
        --remaining.tv_sec;
        remaining.tv_nsec += 1000000000;
    }
    return 1;
}

bool wait_on_address(const uint32_t *address, uint32_t expected, const timespec *deadline) {
    auto &queue = wait_queue(address);
    int previous_cancel_state;
    pthread_setcancelstate(PTHREAD_CANCEL_DISABLE, &previous_cancel_state);
    pthread_mutex_lock(&queue.mutex);
    if (__atomic_load_n(address, __ATOMIC_RELAXED) != expected) {
        pthread_mutex_unlock(&queue.mutex);
        pthread_setcancelstate(previous_cancel_state, nullptr);
        return false;
    }
    AddressWaiter waiter{address, queue.first};
    queue.first = &waiter;
    bool timed_out = false;
    if (deadline) {
        while (!waiter.notified) {
            timespec remaining{};
            int pending = monotonic_delay(*deadline, remaining);
            if (pending <= 0) {
                timed_out = pending == 0;
                break;
            }
            int status = pthread_cond_timedwait_relative_np(&waiter.condition, &queue.mutex, &remaining);
            if (status != ETIMEDOUT) break;
        }
    } else {
        pthread_cond_wait(&waiter.condition, &queue.mutex);
    }
    auto **link = &queue.first;
    while (*link != &waiter) link = &(*link)->next;
    *link = waiter.next;
    pthread_mutex_unlock(&queue.mutex);
    pthread_cond_destroy(&waiter.condition);
    pthread_setcancelstate(previous_cancel_state, nullptr);
    return timed_out;
}
#endif

} // namespace

extern "C" {

#if defined(__APPLE__)
size_t __vqr_io_cpu_count() {
    const long count = sysconf(_SC_NPROCESSORS_ONLN);
    return count > 0 ? static_cast<size_t>(count) : 1;
}

void __vqr_io_sync_wait(const uint32_t *address, uint32_t expected) {
    wait_on_address(address, expected, nullptr);
}

int32_t __vqr_io_sync_wait_until(const uint32_t *address, uint32_t expected,
                                int64_t seconds, int64_t nanos) {
    const timespec deadline{seconds, nanos};
    return wait_on_address(address, expected, &deadline);
}

void __vqr_io_sync_wake(const uint32_t *address, uint32_t count) {
    auto &queue = wait_queue(address);
    pthread_mutex_lock(&queue.mutex);
    for (auto *node = queue.first; node && count != 0; node = node->next) {
        if (node->address != address || node->notified) continue;
        node->notified = true;
        pthread_cond_signal(&node->condition);
        --count;
    }
    pthread_mutex_unlock(&queue.mutex);
}
int32_t __vqr_io_clock_now(int32_t monotonic, int64_t *seconds, int64_t *nanoseconds) {
    timespec value{};
    if (clock_gettime(monotonic != 0 ? CLOCK_MONOTONIC : CLOCK_REALTIME, &value) != 0)
        return errno;
    *seconds = value.tv_sec;
    *nanoseconds = value.tv_nsec;
    return 0;
}

int32_t __vqr_io_clock_sleep_until(int64_t seconds, int32_t nanoseconds) {
    const timespec deadline{seconds, nanoseconds};
    for (;;) {
        timespec remaining{};
        const int pending = monotonic_delay(deadline, remaining);
        if (pending <= 0) return pending == 0 ? 0 : errno;
        // Recheck the absolute deadline after interruption and after a relative sleep.
        if (nanosleep(&remaining, nullptr) != 0 && errno != EINTR) return errno;
    }
}
#endif

int32_t __vqr_io_random(uint8_t *dst, size_t length) {
    while (length > 0) {
        const size_t chunk = length < 256 ? length : 256;
#if defined(__APPLE__)
        if (retry_interrupted([&] { return getentropy(dst, chunk); }) < 0) return errno;
        const auto count = chunk;
#else
        const ssize_t count = retry_interrupted([&] { return getrandom(dst, chunk, 0); });
        if (count < 0) return errno;
        if (count == 0) return EIO;
#endif
        dst += count;
        length -= static_cast<size_t>(count);
    }
    return 0;
}

int32_t __vqr_io_hash_seed(uint64_t *low, uint64_t *high) {
    const int status = pthread_once(&hash_seed_once, [] {
        hash_seed_error = __vqr_io_random(reinterpret_cast<uint8_t *>(hash_seed), sizeof(hash_seed));
    });
    if (status != 0) return status;
    if (hash_seed_error != 0) return hash_seed_error;
    *low = hash_seed[0];
    *high = hash_seed[1];
    return 0;
}

#if defined(__linux__)
int32_t __vqr_io_reactor_open(int32_t *out_error) {
    const int fd = epoll_create1(EPOLL_CLOEXEC);
    set_error(out_error, fd < 0 ? errno : 0);
    return fd;
}

int32_t __vqr_io_reactor_add(int32_t epoll, int32_t fd, uint64_t token, uint32_t interests,
                            int32_t *out_error) {
    const int watched = retry_interrupted([&] { return fcntl(fd, F_DUPFD_CLOEXEC, 0); });
    if (watched < 0) {
        set_error(out_error, errno);
        return -1;
    }
    if (vqr_epoll_set(epoll, EPOLL_CTL_ADD, watched, token, interests, 0) != 0) {
        const int reason = errno;
        close(watched);
        set_error(out_error, reason);
        return -1;
    }
    set_error(out_error, 0);
    return watched;
}

int32_t __vqr_io_reactor_update(int32_t epoll, int32_t fd, uint64_t token, uint32_t interests) {
    return vqr_epoll_set(epoll, EPOLL_CTL_MOD, fd, token, interests, 0) == 0 ? 0 : errno;
}

int32_t __vqr_io_reactor_remove(int32_t epoll, int32_t fd) {
    return epoll_ctl(epoll, EPOLL_CTL_DEL, fd, nullptr) == 0 ? 0 : errno;
}

void __vqr_io_reactor_close(int32_t fd) { close(fd); }

int32_t __vqr_io_reactor_wait(int32_t epoll, int32_t millis, uint64_t *token,
                             uint32_t *ready, int32_t *out_error) {
    struct epoll_event event{};
    const int count = epoll_wait(epoll, &event, 1, millis);
    set_error(out_error, count < 0 ? errno : 0);
    if (count > 0) {
        *token = event.data.u64;
        *ready = vqr_epoll_ready(event.events);
    }
    return count;
}

#endif

int32_t __vqr_io_open(const char *path, uint32_t flags, uint32_t mode, int32_t *out_error) {
    int native_flags = O_CLOEXEC;
    int reading = (flags & 1u) != 0;
    int writing = (flags & 2u) != 0;
    if (reading && writing) native_flags |= O_RDWR;
    else if (writing) native_flags |= O_WRONLY;
    else native_flags |= O_RDONLY;
    if (flags & 4u) native_flags |= O_APPEND;
    if (flags & 8u) native_flags |= O_CREAT;
    if (flags & 16u) native_flags |= O_CREAT | O_EXCL;
    if (flags & 32u) native_flags |= O_TRUNC;
    int descriptor = retry_interrupted([&] { return open(path, native_flags, (mode_t)mode); });
    if (descriptor < 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return descriptor;
}

intptr_t __vqr_io_file_read(int32_t descriptor, uint8_t *dst, size_t length, int32_t *out_error) {
    if (length == 0) {
        set_error(out_error, 0);
        return 0;
    }
    ssize_t count = retry_interrupted([&] { return read(descriptor, dst, length); });
    if (count < 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return (intptr_t)count;
}

// High-level stdin operations hold this lock across all of their fields.
// Raw descriptor reads deliberately do not share this lookahead buffer.
static pthread_mutex_t input_lock = PTHREAD_MUTEX_INITIALIZER;
static uint8_t input_buffer[4096];
static size_t input_pos, input_end;

void __vqr_io_input_begin() { pthread_mutex_lock(&input_lock); }
void __vqr_io_input_end() { pthread_mutex_unlock(&input_lock); }

int32_t __vqr_io_input_peek(int32_t *reason) {
    if (input_pos == input_end) {
        intptr_t count = __vqr_io_file_read(STDIN_FILENO, input_buffer, sizeof(input_buffer), reason);
        if (count <= 0) return -1;
        input_pos = 0;
        input_end = static_cast<size_t>(count);
    }
    set_error(reason, 0);
    return input_buffer[input_pos];
}

void __vqr_io_input_advance() {
    if (input_pos < input_end) ++input_pos;
}

intptr_t __vqr_io_file_write(int32_t descriptor, const uint8_t *src, size_t length, int32_t *out_error) {
    if (length == 0) {
        set_error(out_error, 0);
        return 0;
    }
    int32_t reason;
    const auto count = write_without_sigpipe(descriptor, src, length, reason);
    set_error(out_error, reason);
    return (intptr_t)count;
}

intptr_t __vqr_io_file_read_at(int32_t descriptor, uint8_t *dst, size_t length,
                                  uint64_t offset, int32_t *out_error) {
    if (offset > (uint64_t)INT64_MAX) {
        set_error(out_error, EOVERFLOW);
        return -1;
    }
    if (length == 0) {
        set_error(out_error, 0);
        return 0;
    }
    ssize_t count = retry_interrupted([&] { return pread(descriptor, dst, length, (off_t)offset); });
    if (count < 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return (intptr_t)count;
}

intptr_t __vqr_io_file_write_at(int32_t descriptor, const uint8_t *src, size_t length,
                                 uint64_t offset, int32_t *out_error) {
    if (offset > (uint64_t)INT64_MAX) {
        set_error(out_error, EOVERFLOW);
        return -1;
    }
    if (length == 0) {
        set_error(out_error, 0);
        return 0;
    }
    ssize_t count = retry_interrupted([&] { return pwrite(descriptor, src, length, (off_t)offset); });
    if (count < 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return (intptr_t)count;
}

int64_t __vqr_io_file_seek(int32_t descriptor, int64_t offset, int32_t origin, int32_t *out_error) {
    int whence = origin == 0 ? SEEK_SET : origin == 1 ? SEEK_CUR : origin == 2 ? SEEK_END : -1;
    if (whence < 0) {
        set_error(out_error, EINVAL);
        return -1;
    }
    off_t result = lseek(descriptor, (off_t)offset, whence);
    if (result < 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return (int64_t)result;
}

int32_t __vqr_io_file_close(int32_t descriptor, int32_t *out_error) {
    if (close(descriptor) != 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_file_sync(int32_t descriptor, int32_t data_only, int32_t *out_error) {
#if defined(__APPLE__)
    (void)data_only;
    int result = fsync(descriptor);
#else
    int result = data_only ? fdatasync(descriptor) : fsync(descriptor);
#endif
    if (result != 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_file_truncate(int32_t descriptor, uint64_t size, int32_t *out_error) {
    if (size > (uint64_t)INT64_MAX) {
        set_error(out_error, EOVERFLOW);
        return -1;
    }
    if (ftruncate(descriptor, (off_t)size) != 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_file_metadata(int32_t descriptor, uint64_t *size, uint32_t *mode,
                               int64_t *modified, int32_t *kind, uint64_t *device,
                               uint64_t *inode, int32_t *out_error) {
    struct stat value;
    if (fstat(descriptor, &value) != 0) {
        set_error(out_error, errno);
        return -1;
    }
    write_metadata(&value, size, mode, modified, kind, device, inode);
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_file_set_mode(int32_t descriptor, uint32_t mode, int32_t *out_error) {
    if (fchmod(descriptor, (mode_t)(mode & 07777u)) != 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_stat(const char *path, int32_t follow, uint64_t *size, uint32_t *mode,
                      int64_t *modified, int32_t *kind, uint64_t *device,
                               uint64_t *inode, int32_t *out_error) {
    struct stat value;
    int result = follow ? stat(path, &value) : lstat(path, &value);
    if (result != 0) {
        set_error(out_error, errno);
        return -1;
    }
    write_metadata(&value, size, mode, modified, kind, device, inode);
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_mkdir(const char *path, uint32_t mode, int32_t *out_error) {
    if (mkdir(path, (mode_t)(mode & 07777u)) != 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_remove(const char *path, int32_t *out_error) {
    if (unlink(path) != 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_remove_dir(const char *path, int32_t *out_error) {
    if (rmdir(path) != 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_rename(const char *from, const char *to, int32_t *out_error) {
    if (rename(from, to) != 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_chmod(const char *path, uint32_t mode, int32_t *out_error) {
    if (chmod(path, (mode_t)(mode & 07777u)) != 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_symlink(const char *target, const char *name) {
    return symlink(target, name) == 0 ? 0 : errno;
}

intptr_t __vqr_io_readlink(const char *name, uint8_t *out, size_t capacity, int32_t *reason) {
    const ssize_t size = retry_interrupted([&] { return readlink(name, reinterpret_cast<char *>(out), capacity); });
    set_error(reason, size < 0 ? errno : 0);
    return size;
}

static DIR *directory_at(int parent, const char *name, bool nofollow) {
    int fd = retry_interrupted([&] {
        return openat(parent, name, O_RDONLY | O_CLOEXEC | O_DIRECTORY | (nofollow ? O_NOFOLLOW : 0));
    });
    if (fd < 0) return nullptr;
    DIR *directory = fdopendir(fd);
    if (!directory) {
        const int reason = errno;
        close(fd);
        errno = reason;
    }
    return directory;
}

uintptr_t __vqr_io_dir_open_at(int32_t parent, const char *name, int32_t *reason) {
    DIR *directory = directory_at(parent, name, true);
    set_error(reason, directory ? 0 : errno);
    return reinterpret_cast<uintptr_t>(directory);
}

uintptr_t __vqr_io_dir_open_nofollow(const char *name, int32_t *reason) {
    return __vqr_io_dir_open_at(AT_FDCWD, name, reason);
}

int32_t __vqr_io_dir_fd(uintptr_t directory) {
    return dirfd(reinterpret_cast<DIR *>(directory));
}

int32_t __vqr_io_unlink_at(int32_t directory, const char *name, int32_t is_directory) {
    return unlinkat(directory, name, is_directory ? AT_REMOVEDIR : 0) == 0 ? 0 : errno;
}

int32_t __vqr_io_rename_at(int32_t directory, const char *from, const char *to) {
    return renameat(directory, from, directory, to) == 0 ? 0 : errno;
}

int32_t __vqr_io_sync_dir(int32_t directory) {
    return retry_interrupted([&] { return fsync(directory); }) == 0 ? 0 : errno;
}

int32_t __vqr_io_temp_at(int32_t directory, uint8_t *name, int32_t create_directory, int32_t *reason) {
    constexpr char prefix[] = ".vaqrin-";
    constexpr char digits[] = "0123456789abcdef";
    memcpy(name, prefix, sizeof(prefix) - 1);
    for (int retry = 0; retry < 64; ++retry) {
        uint8_t nonce[8];
        const auto random_error = __vqr_io_random(nonce, sizeof(nonce));
        if (random_error != 0) {
            set_error(reason, random_error);
            return -1;
        }
        for (size_t index = 0; index < sizeof(nonce); ++index) {
            name[8 + 2 * index] = digits[nonce[index] >> 4];
            name[9 + 2 * index] = digits[nonce[index] & 15];
        }
        name[24] = '\0';
        const char *path = reinterpret_cast<const char *>(name);
        const int result = create_directory ? mkdirat(directory, path, 0700)
            : openat(directory, path, O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC | O_RDWR, 0600);
        if (result >= 0) {
            set_error(reason, 0);
            return result;
        }
        if (errno != EEXIST) {
            set_error(reason, errno);
            return -1;
        }
    }
    set_error(reason, EEXIST);
    return -1;
}

static bool dot_entry(const char *name) {
    return name[0] == '.' && (name[1] == '\0' || (name[1] == '.' && name[2] == '\0'));
}

int32_t __vqr_io_remove_tree_at(int32_t parent, const char *name, uint32_t depth) {
    struct stat entry{};
    if (fstatat(parent, name, &entry, AT_SYMLINK_NOFOLLOW) != 0)
        return errno == ENOENT ? 0 : errno;
    if (!S_ISDIR(entry.st_mode)) {
        return unlinkat(parent, name, 0) == 0 || errno == ENOENT ? 0 : errno;
    }
    if (depth == 0) return ELOOP;
    DIR *directory = directory_at(parent, name, true);
    if (!directory) return errno == ENOENT ? 0 : errno;
    const int descriptor = dirfd(directory);
    int status = descriptor < 0 ? errno : 0;
    while (status == 0) {
        errno = 0;
        const auto *child = readdir(directory);
        if (!child) {
            status = errno;
            break;
        }
        if (!dot_entry(child->d_name))
            status = __vqr_io_remove_tree_at(descriptor, child->d_name, depth - 1);
    }
    if (closedir(directory) != 0 && status == 0) status = errno;
    if (status == 0 && unlinkat(parent, name, AT_REMOVEDIR) != 0 && errno != ENOENT) status = errno;
    return status;
}

uintptr_t __vqr_io_dir_open(const char *path, int32_t *out_error) {
    DIR *directory = opendir(path);
    if (!directory) {
        set_error(out_error, errno);
        return 0;
    }
    set_error(out_error, 0);
    return (uintptr_t)directory;
}

int32_t __vqr_io_dir_next(void *opaque, uint8_t *name, size_t capacity, size_t *length,
                          int32_t *kind, int32_t *out_error) {
    DIR *directory = (DIR *)opaque;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(directory);
        if (!entry) {
            if (errno) {
                set_error(out_error, errno);
                return -1;
            }
            set_error(out_error, 0);
            return 0;
        }
        if ((entry->d_name[0] == '.' && entry->d_name[1] == '\0') ||
            (entry->d_name[0] == '.' && entry->d_name[1] == '.' && entry->d_name[2] == '\0'))
            continue;
        size_t count = strnlen(entry->d_name, capacity);
        if (count >= capacity) {
            set_error(out_error, ENAMETOOLONG);
            return -1;
        }
        memcpy(name, entry->d_name, count);
        if (length) *length = count;
        int result_kind = 5;
        switch (entry->d_type) {
        case DT_REG: result_kind = 0; break;
        case DT_DIR: result_kind = 1; break;
        case DT_LNK: result_kind = 2; break;
        case DT_CHR:
        case DT_BLK:
        case DT_FIFO: result_kind = 3; break;
        case DT_SOCK: result_kind = 4; break;
        case DT_UNKNOWN: {
            struct stat value;
            const int descriptor = dirfd(directory);
            if (descriptor < 0) {
                set_error(out_error, errno);
                return -1;
            }
            if (fstatat(descriptor, entry->d_name, &value, AT_SYMLINK_NOFOLLOW) != 0) {
                if (errno == ENOENT) continue;
                set_error(out_error, errno);
                return -1;
            }
            result_kind = file_kind(value.st_mode);
            break;
        }
        default: break;
        }
        if (kind) *kind = result_kind;
        set_error(out_error, 0);
        return 1;
    }
}

int32_t __vqr_io_dir_close(void *opaque, int32_t *out_error) {
    if (closedir((DIR *)opaque) != 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_getcwd(uint8_t *buffer, size_t capacity, size_t *length, int32_t *out_error) {
    if (!getcwd((char *)buffer, capacity)) {
        set_error(out_error, errno);
        return -1;
    }
    if (length) *length = strlen((const char *)buffer);
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_chdir(const char *path, int32_t *out_error) {
    if (chdir(path) != 0) {
        set_error(out_error, errno);
        return -1;
    }
    set_error(out_error, 0);
    return 0;
}

int32_t __vqr_io_format_float(double value, int32_t style, int32_t precision,
                              uint8_t *buffer, size_t capacity, size_t *length,
                              int32_t *out_error) {
    if (capacity == 0 || precision < -1 || precision > 64 || style < 0 || style > 2) {
        set_error(out_error, EINVAL);
        return -1;
    }
    locale_t locale = newlocale(LC_NUMERIC_MASK, "C", nullptr);
    if (!locale) {
        set_error(out_error, errno);
        return -1;
    }
    locale_t previous = uselocale(locale);
    if (!previous) {
        int reason = errno;
        freelocale(locale);
        set_error(out_error, reason);
        return -1;
    }
    const char *const formats[] = {"%.*g", "%.*f", "%.*e"};
    int count = snprintf((char *)buffer, capacity, formats[style], precision < 0 ? 6 : precision, value);
    uselocale(previous);
    freelocale(locale);
    if (count < 0) {
        set_error(out_error, EILSEQ);
        return -1;
    }
    if ((size_t)count >= capacity) {
        set_error(out_error, ERANGE);
        return -1;
    }
    if (length) *length = (size_t)count;
    set_error(out_error, 0);
    return 0;
}

int __vqr_io_env_lock() { return pthread_mutex_lock(&environment_mutex); }
void __vqr_io_env_unlock() { pthread_mutex_unlock(&environment_mutex); }

uintptr_t __vqr_io_env_get(const char *key, size_t *length, int32_t *out_error) {
    EnvironmentLock lock;
    set_error(out_error, lock.status);
    if (lock.status != 0) return 0;
    const char *value = getenv(key);
    if (!value) return 0;
    char *copy = strdup(value);
    if (!copy) {
        set_error(out_error, errno);
        return 0;
    }
    *length = strlen(copy);
    return reinterpret_cast<uintptr_t>(copy);
}

void __vqr_io_env_free_string(uintptr_t address) {
    free(reinterpret_cast<void *>(address));
}

int32_t __vqr_io_env_set(const char *key, const char *value) {
    EnvironmentLock lock;
    if (lock.status != 0) return lock.status;
    return setenv(key, value, 1) == 0 ? 0 : errno;
}

int32_t __vqr_io_env_remove(const char *key) {
    EnvironmentLock lock;
    if (lock.status != 0) return lock.status;
    return unsetenv(key) == 0 ? 0 : errno;
}

uintptr_t __vqr_io_env_snapshot(size_t *length, int32_t *out_error) {
    EnvironmentLock lock;
    set_error(out_error, lock.status);
    if (lock.status != 0) return 0;
#if defined(__APPLE__)
    char **entries = *_NSGetEnviron();
#else
    char **entries = environ;
#endif
    size_t count = 0;
    while (entries && entries[count]) ++count;
    auto **copy = static_cast<char **>(calloc(count == 0 ? 1 : count, sizeof(char *)));
    if (!copy) {
        set_error(out_error, errno);
        return 0;
    }
    for (size_t index = 0; index < count; ++index) {
        copy[index] = strdup(entries[index]);
        if (!copy[index]) {
            set_error(out_error, errno);
            free_environment(copy, index);
            return 0;
        }
    }
    *length = count;
    return reinterpret_cast<uintptr_t>(copy);
}

char *__vqr_io_env_entry(uintptr_t entries, size_t index, size_t *length) {
    char *entry = reinterpret_cast<char **>(entries)[index];
    *length = strlen(entry);
    return entry;
}

void __vqr_io_env_free_snapshot(uintptr_t entries, size_t count) {
    free_environment(reinterpret_cast<char **>(entries), count);
}

intptr_t __vqr_io_env_current_exe(uint8_t *buffer, size_t capacity, int32_t *out_error) {
#if defined(__APPLE__)
    uint32_t size = capacity > UINT32_MAX ? UINT32_MAX : static_cast<uint32_t>(capacity);
    if (_NSGetExecutablePath(reinterpret_cast<char *>(buffer), &size) != 0) {
        // The Vaqrin caller grows the destination when the buffer fills.
        set_error(out_error, 0);
        return static_cast<intptr_t>(capacity);
    }
    set_error(out_error, 0);
    return static_cast<intptr_t>(strlen(reinterpret_cast<char *>(buffer)));
#else
    auto size = retry_interrupted([&] {
        return readlink("/proc/self/exe", reinterpret_cast<char *>(buffer), capacity);
    });
    set_error(out_error, size < 0 ? errno : 0);
    return size;
#endif
}

} // extern "C"
