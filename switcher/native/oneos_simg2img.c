/*
 * oneos_simg2img: minimal, zero-dependency static Android Sparse Image (v1.0)
 * to raw image converter for OneOS TrebleDroid GSI installation.
 *
 * Usage:
 *   oneos_simg2img --check <image>      # exit 0 if Android sparse, 1 if raw, 2 on error
 *   oneos_simg2img <sparse.img> <raw.img>
 */
#define _FILE_OFFSET_BITS 64
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define SPARSE_HEADER_MAGIC 0xED26FF3AU
#define CHUNK_TYPE_RAW      0xCAC1U
#define CHUNK_TYPE_FILL     0xCAC2U
#define CHUNK_TYPE_DONT_CARE 0xCAC3U
#define CHUNK_TYPE_CRC32    0xCAC4U

#define IO_BUF_SIZE (1024U * 1024U)

static uint16_t read_le16(const uint8_t *p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t read_le32(const uint8_t *p) {
    return (uint32_t)p[0] |
           ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

static int read_full(int fd, uint8_t *buf, size_t n) {
    size_t done = 0;
    while (done < n) {
        ssize_t r = read(fd, buf + done, n - done);
        if (r < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (r == 0) {
            errno = EPROTO;
            return -1;
        }
        done += (size_t)r;
    }
    return 0;
}

static int write_full(int fd, const uint8_t *buf, size_t n) {
    size_t done = 0;
    while (done < n) {
        ssize_t w = write(fd, buf + done, n - done);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        done += (size_t)w;
    }
    return 0;
}

static int skip_input(int fd, uint64_t bytes, uint8_t *scratch, size_t scratch_sz) {
    if (lseek(fd, (off_t)bytes, SEEK_CUR) >= 0) {
        return 0;
    }
    while (bytes > 0) {
        size_t want = bytes > scratch_sz ? scratch_sz : (size_t)bytes;
        if (read_full(fd, scratch, want) != 0) return -1;
        bytes -= want;
    }
    return 0;
}

static int check_sparse(const char *path) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) {
        fprintf(stderr, "oneos_simg2img: open %s: %s\n", path, strerror(errno));
        return 2;
    }
    uint8_t hdr[28];
    ssize_t r = read(fd, hdr, sizeof(hdr));
    close(fd);
    if (r < 4) return 1;
    return (read_le32(hdr) == SPARSE_HEADER_MAGIC) ? 0 : 1;
}

int main(int argc, char **argv) {
    if (argc == 3 && strcmp(argv[1], "--check") == 0) {
        return check_sparse(argv[2]);
    }
    if (argc != 3) {
        fprintf(stderr, "usage: %s [--check <img_path> | <sparse.img> <raw.img>]\n", argv[0]);
        return 2;
    }

    int in_fd = open(argv[1], O_RDONLY);
    if (in_fd < 0) {
        fprintf(stderr, "oneos_simg2img: open input %s: %s\n", argv[1], strerror(errno));
        return 1;
    }

    uint8_t hdr[28];
    if (read_full(in_fd, hdr, sizeof(hdr)) != 0) {
        fprintf(stderr, "oneos_simg2img: short sparse header in %s\n", argv[1]);
        close(in_fd);
        return 1;
    }

    uint32_t magic = read_le32(hdr + 0);
    uint16_t major = read_le16(hdr + 4);
    uint16_t file_hdr_sz = read_le16(hdr + 8);
    uint16_t chunk_hdr_sz = read_le16(hdr + 10);
    uint32_t blk_sz = read_le32(hdr + 12);
    uint32_t total_blks = read_le32(hdr + 16);
    uint32_t total_chunks = read_le32(hdr + 20);

    if (magic != SPARSE_HEADER_MAGIC) {
        fprintf(stderr, "oneos_simg2img: bad magic 0x%08x (expected 0x%08x)\n", magic, SPARSE_HEADER_MAGIC);
        close(in_fd);
        return 1;
    }
    if (major != 1 || file_hdr_sz < 28 || chunk_hdr_sz < 12) {
        fprintf(stderr, "oneos_simg2img: unsupported header (v%u, file_hdr=%u, chunk_hdr=%u)\n",
                (unsigned)major, (unsigned)file_hdr_sz, (unsigned)chunk_hdr_sz);
        close(in_fd);
        return 1;
    }
    if (blk_sz < 512 || blk_sz > 65536 || (blk_sz & 3U) != 0) {
        fprintf(stderr, "oneos_simg2img: invalid block size %u\n", blk_sz);
        close(in_fd);
        return 1;
    }
    if (total_blks > 0 && (uint64_t)total_blks > (UINT64_MAX / (uint64_t)blk_sz)) {
        fprintf(stderr, "oneos_simg2img: total image size overflow\n");
        close(in_fd);
        return 1;
    }
    uint64_t expected_out = (uint64_t)total_blks * (uint64_t)blk_sz;

    uint8_t *buf = (uint8_t *)malloc(IO_BUF_SIZE);
    if (!buf) {
        fprintf(stderr, "oneos_simg2img: out of memory\n");
        close(in_fd);
        return 1;
    }

    if (file_hdr_sz > 28) {
        if (skip_input(in_fd, (uint64_t)(file_hdr_sz - 28), buf, IO_BUF_SIZE) != 0) {
            fprintf(stderr, "oneos_simg2img: failed skipping extended file header\n");
            free(buf);
            close(in_fd);
            return 1;
        }
    }

    int out_fd = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (out_fd < 0) {
        fprintf(stderr, "oneos_simg2img: open output %s: %s\n", argv[2], strerror(errno));
        free(buf);
        close(in_fd);
        return 1;
    }

    uint64_t out_pos = 0;
    uint64_t out_blks = 0;

    for (uint32_t ci = 0; ci < total_chunks; ci++) {
        uint8_t chdr[12];
        if (read_full(in_fd, chdr, sizeof(chdr)) != 0) {
            fprintf(stderr, "oneos_simg2img: short chunk header at chunk %u/%u\n", ci, total_chunks);
            goto fail;
        }
        uint16_t chunk_type = read_le16(chdr + 0);
        uint32_t chunk_sz = read_le32(chdr + 4);
        uint32_t total_sz = read_le32(chdr + 8);

        if (chunk_hdr_sz > 12) {
            if (skip_input(in_fd, (uint64_t)(chunk_hdr_sz - 12), buf, IO_BUF_SIZE) != 0) {
                fprintf(stderr, "oneos_simg2img: failed skipping extended chunk header at chunk %u\n", ci);
                goto fail;
            }
        }
        if (total_sz < chunk_hdr_sz) {
            fprintf(stderr, "oneos_simg2img: invalid chunk total_sz %u < %u at chunk %u\n",
                    total_sz, (unsigned)chunk_hdr_sz, ci);
            goto fail;
        }
        uint64_t payload_sz = (uint64_t)(total_sz - chunk_hdr_sz);
        if ((uint64_t)chunk_sz > (UINT64_MAX / (uint64_t)blk_sz)) {
            fprintf(stderr, "oneos_simg2img: chunk byte size overflow at chunk %u\n", ci);
            goto fail;
        }
        uint64_t chunk_bytes = (uint64_t)chunk_sz * (uint64_t)blk_sz;

        switch (chunk_type) {
            case CHUNK_TYPE_RAW: {
                if (payload_sz != chunk_bytes) {
                    fprintf(stderr, "oneos_simg2img: RAW size mismatch at chunk %u\n", ci);
                    goto fail;
                }
                uint64_t rem = chunk_bytes;
                while (rem > 0) {
                    size_t step = rem > IO_BUF_SIZE ? IO_BUF_SIZE : (size_t)rem;
                    if (read_full(in_fd, buf, step) != 0) {
                        fprintf(stderr, "oneos_simg2img: truncated RAW data at chunk %u\n", ci);
                        goto fail;
                    }
                    if (write_full(out_fd, buf, step) != 0) {
                        fprintf(stderr, "oneos_simg2img: write error at chunk %u: %s\n", ci, strerror(errno));
                        goto fail;
                    }
                    rem -= step;
                }
                out_pos += chunk_bytes;
                out_blks += chunk_sz;
                break;
            }
            case CHUNK_TYPE_FILL: {
                if (payload_sz != 4) {
                    fprintf(stderr, "oneos_simg2img: FILL payload != 4 at chunk %u\n", ci);
                    goto fail;
                }
                uint8_t fill[4];
                if (read_full(in_fd, fill, 4) != 0) {
                    fprintf(stderr, "oneos_simg2img: truncated FILL data at chunk %u\n", ci);
                    goto fail;
                }
                if (fill[0] == 0 && fill[1] == 0 && fill[2] == 0 && fill[3] == 0) {
                    /* Preserve sparse hole for all-zero FILL chunks. */
                    if (lseek(out_fd, (off_t)chunk_bytes, SEEK_CUR) < 0) {
                        fprintf(stderr, "oneos_simg2img: seek error at chunk %u: %s\n", ci, strerror(errno));
                        goto fail;
                    }
                } else {
                    for (size_t i = 0; i < IO_BUF_SIZE; i += 4) {
                        memcpy(buf + i, fill, 4);
                    }
                    uint64_t rem = chunk_bytes;
                    while (rem > 0) {
                        size_t step = rem > IO_BUF_SIZE ? IO_BUF_SIZE : (size_t)rem;
                        if (write_full(out_fd, buf, step) != 0) {
                            fprintf(stderr, "oneos_simg2img: FILL write error at chunk %u: %s\n", ci, strerror(errno));
                            goto fail;
                        }
                        rem -= step;
                    }
                }
                out_pos += chunk_bytes;
                out_blks += chunk_sz;
                break;
            }
            case CHUNK_TYPE_DONT_CARE: {
                if (payload_sz != 0) {
                    fprintf(stderr, "oneos_simg2img: DONT_CARE has payload at chunk %u\n", ci);
                    goto fail;
                }
                if (lseek(out_fd, (off_t)chunk_bytes, SEEK_CUR) < 0) {
                    fprintf(stderr, "oneos_simg2img: seek error on DONT_CARE at chunk %u: %s\n", ci, strerror(errno));
                    goto fail;
                }
                out_pos += chunk_bytes;
                out_blks += chunk_sz;
                break;
            }
            case CHUNK_TYPE_CRC32: {
                if (payload_sz != 4) {
                    fprintf(stderr, "oneos_simg2img: CRC32 payload != 4 at chunk %u\n", ci);
                    goto fail;
                }
                if (skip_input(in_fd, 4, buf, IO_BUF_SIZE) != 0) {
                    fprintf(stderr, "oneos_simg2img: truncated CRC32 at chunk %u\n", ci);
                    goto fail;
                }
                break;
            }
            default:
                fprintf(stderr, "oneos_simg2img: unknown chunk type 0x%04x at chunk %u\n",
                        (unsigned)chunk_type, ci);
                goto fail;
        }
    }

    if (expected_out > 0 && out_blks != total_blks) {
        fprintf(stderr, "oneos_simg2img: block count mismatch (got %llu, expected %u)\n",
                (unsigned long long)out_blks, total_blks);
        goto fail;
    }
    if (ftruncate(out_fd, (off_t)out_pos) != 0) {
        fprintf(stderr, "oneos_simg2img: ftruncate(%llu): %s\n",
                (unsigned long long)out_pos, strerror(errno));
        goto fail;
    }

    free(buf);
    if (close(out_fd) != 0) {
        fprintf(stderr, "oneos_simg2img: close output: %s\n", strerror(errno));
        close(in_fd);
        return 1;
    }
    close(in_fd);
    return 0;

fail:
    free(buf);
    close(out_fd);
    unlink(argv[2]);
    close(in_fd);
    return 1;
}
