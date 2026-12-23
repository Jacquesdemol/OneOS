// oneos_btaudio_hidl.h: Pure /dev/hwbinder (Linux UAPI) AIDL <-> HIDL 2.0/2.1
// bridge for Samsung Galaxy devices whose vendor audio HAL only exposes
// vendor.samsung.hardware.bluetooth.audio@2.1::ISehBluetoothAudioProvidersFactory
// (e.g. Galaxy S22 / S22+ / S22 Ultra SM8450 / taro, One UI 8, kernel 5.10).
//
// Zero dependency on vendor libhidlbase.so or libfmq.so: speaks directly to
// /dev/hwbinder via <linux/android/binder.h>, so it compiles cleanly with
// standard Android NDK 27 and works across any host/guest linker namespace.
//
// Transaction IDs and struct sizes verified via readelf/nm/AArch64 decode of
// S22 Ultra's vendor.samsung.hardware.bluetooth.audio@2.0.so and @2.1.so:
//   ISehBluetoothAudioProvidersFactory@2.0 / @2.1:
//     tx 1: sehOpenProvider(SehSessionType u8) -> (SehStatus, ISehBluetoothAudioProvider)
//     tx 2: sehGetProviderCapabilities(SehSessionType u8) -> (vec<SehAudioCapabilities>)
//     tx 3: sehOpenProvider_2_1(SehSessionType u8) -> (SehStatus, ISehBluetoothAudioProvider@2.1)
//   ISehBluetoothAudioProvider@2.0:
//     tx 1: sehStartSession(ISehBluetoothAudioPort, SehAudioConfiguration[32])
//           -> (SehStatus, MQDescriptorSync<uint8_t>)
//     tx 2: sehStreamStarted(SehStatus u8)
//     tx 3: sehStreamSuspended(SehStatus u8)
//     tx 4: sehEndSession()
//   ISehBluetoothAudioPort@2.0 / @2.1 (callbacks from vendor.audio-hal):
//     tx 1: sehStartStream()         -> AIDL IBluetoothAudioPort tx 2 (startStream)
//     tx 2: sehSuspendStream()       -> AIDL IBluetoothAudioPort tx 4 (suspendStream)
//     tx 3: sehStopStream()          -> AIDL IBluetoothAudioPort tx 3 (stopStream)
//     tx 4: sehGetPresentationPosition() -> AIDL IBluetoothAudioPort tx 1
//     tx 5: sehUpdateMetadata(SourceMetadata)
//     tx 6: sehUpdateSinkMetadata(SinkMetadata)
//     tx 7: sehGetAudioConfiguration() -> (SehStatus, SehAudioConfiguration)
#pragma once

#include <android/binder_ibinder.h>
#include <android/binder_parcel.h>
#include <android/binder_status.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/android/binder.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

#include <atomic>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace oneos_hidl {

static constexpr const char* kHwSvcMgrDesc = "android.hidl.manager@1.0::IServiceManager";
static constexpr const char* kSehFactory21 = "vendor.samsung.hardware.bluetooth.audio@2.1::ISehBluetoothAudioProvidersFactory";
static constexpr const char* kSehFactory20 = "vendor.samsung.hardware.bluetooth.audio@2.0::ISehBluetoothAudioProvidersFactory";
static constexpr const char* kSehProvider20 = "vendor.samsung.hardware.bluetooth.audio@2.0::ISehBluetoothAudioProvider";
static constexpr const char* kSehPort20 = "vendor.samsung.hardware.bluetooth.audio@2.0::ISehBluetoothAudioPort";
static constexpr const char* kHidlBase = "android.hidl.base@1.0::IBase";

// Standard Android HIDL system transaction codes (IBinder.h / BpHwBase).
static constexpr uint32_t kHwTxInterfaceChain = 256067662u;       // 0x0f43484e
static constexpr uint32_t kHwTxInterfaceDescriptor = 2561360039u; // 0x98ab40a7
static constexpr uint32_t kHwTxPing = 256921159u;                 // 0x0f504e47

// Verified 32-byte V2_0::SehAudioConfiguration layout:
//   offset 0: uint8_t hidl_d (0 = pcmConfig, 1 = codecConfig)
//   offset 1..3: pad
//   offset 4: uint32_t sampleRate (bitmask)
//   offset 8: uint8_t channelMode (1 = MONO, 2 = STEREO)
//   offset 9: uint8_t bitsPerSample (1 = 16b, 2 = 24b, 4 = 32b)
//   offset 10..31: pad
struct SehAudioConfig20 {
    uint8_t raw[32];
};
static_assert(sizeof(SehAudioConfig20) == 32, "SehAudioConfig20");

static uint32_t sampleRateToHidlMask(int32_t hz) {
    switch (hz) {
        case 44100: return 0x01;
        case 48000: return 0x02;
        case 88200: return 0x04;
        case 96000: return 0x08;
        case 176400: return 0x10;
        case 192000: return 0x20;
        case 16000: return 0x40;
        case 24000: return 0x80;
        default: return 0x02;  // 48000 Hz safe fallback
    }
}

static uint8_t channelModeToHidl(int8_t ch) {
    return (ch == 1) ? 0x01 : 0x02;
}

static uint8_t bitsPerSampleToHidl(int8_t bits) {
    switch (bits) {
        case 16: return 0x01;
        case 24: return 0x02;
        case 32: return 0x04;
        default: return 0x01;
    }
}

// AIDL BluetoothAudioStatus -> HIDL V2_0::SehStatus:
//   AIDL: UNKNOWN=0, SUCCESS=1, UNSUPPORTED_CODEC_CONFIGURATION=2, FAILURE=3
//   HIDL: SUCCESS=0, UNSUPPORTED_CODEC_CONFIGURATION=1, FAILURE=2
static uint8_t mapAidlStatusToHidl(int32_t aidlStatus) {
    if (aidlStatus == 1) return 0;  // SUCCESS
    if (aidlStatus == 2) return 1;  // UNSUPPORTED_CODEC_CONFIGURATION
    return 2;                       // FAILURE
}

struct HidlGrantor {
    uint32_t fdIndex = 0;
    uint32_t offset = 0;
    uint64_t extent = 0;
};

struct HidlMqDesc {
    std::vector<HidlGrantor> grantors;
    std::vector<int> fds;
    std::vector<int32_t> ints;
    int32_t quantum = 1;
    int32_t flags = 1;

    ~HidlMqDesc() {
        for (int fd : fds) {
            if (fd >= 0) close(fd);
        }
    }
    HidlMqDesc() = default;
    HidlMqDesc(const HidlMqDesc&) = delete;
    HidlMqDesc& operator=(const HidlMqDesc&) = delete;
    HidlMqDesc(HidlMqDesc&& o) noexcept
        : grantors(std::move(o.grantors)), fds(std::move(o.fds)),
          ints(std::move(o.ints)), quantum(o.quantum), flags(o.flags) {
        o.fds.clear();
    }
};

// Minimal scatter-gather HIDL parcel builder for /dev/hwbinder (BC_TRANSACTION_SG).
struct HwParcel {
    std::vector<uint8_t> data;
    std::vector<binder_size_t> offsets;
    std::vector<std::unique_ptr<std::vector<uint8_t>>> ownedBufs;  // stable addresses until ioctl returns

    void align4() {
        while (data.size() & 3) data.push_back(0);
    }
    void writeU32(uint32_t v) {
        align4();
        size_t p = data.size();
        data.resize(p + 4);
        memcpy(data.data() + p, &v, 4);
    }
    void writeU8Padded(uint8_t v) {
        align4();
        uint8_t tmp[4] = {v, 0, 0, 0};
        size_t p = data.size();
        data.resize(p + 4);
        memcpy(data.data() + p, tmp, 4);
    }
    void writeU64(uint64_t v) {
        align4();
        size_t p = data.size();
        data.resize(p + 8);
        memcpy(data.data() + p, &v, 8);
    }
    void writeCString(const char* s) {
        align4();
        size_t n = strlen(s) + 1;
        size_t p = data.size();
        data.resize(p + n);
        memcpy(data.data() + p, s, n);
        align4();
    }
    size_t writeBufferObj(const void* buf, size_t len, uint32_t flags = 0,
                          binder_size_t parent = 0, binder_size_t parentOffset = 0) {
        align4();
        size_t idx = offsets.size();
        offsets.push_back(data.size());
        auto copy = std::make_unique<std::vector<uint8_t>>(len);
        if (len > 0 && buf) memcpy(copy->data(), buf, len);
        binder_buffer_object obj{};
        obj.hdr.type = BINDER_TYPE_PTR;
        obj.flags = flags;
        obj.buffer = len > 0 ? reinterpret_cast<binder_uintptr_t>(copy->data()) : 0;
        obj.length = len;
        obj.parent = parent;
        obj.parent_offset = parentOffset;
        ownedBufs.push_back(std::move(copy));
        size_t p = data.size();
        data.resize(p + sizeof(obj));
        memcpy(data.data() + p, &obj, sizeof(obj));
        return idx;
    }
    void writeHidlString(const char* s) {
        struct HidlStr {
            uint64_t buf;
            uint32_t size;
            uint32_t owns;
        } hs{};
        size_t len = strlen(s);
        hs.buf = 0;
        hs.size = static_cast<uint32_t>(len);
        hs.owns = 0;
        size_t parent = writeBufferObj(&hs, sizeof(hs), 0, 0, 0);
        writeBufferObj(s, len + 1, BINDER_BUFFER_FLAG_HAS_PARENT, parent, 0);
    }
    void writeLocalBinder(uintptr_t token) {
        align4();
        offsets.push_back(data.size());
        flat_binder_object fbo{};
        fbo.hdr.type = BINDER_TYPE_BINDER;
        fbo.flags = FLAT_BINDER_FLAG_ACCEPTS_FDS | 0x7f;
        fbo.binder = static_cast<binder_uintptr_t>(token);
        fbo.cookie = static_cast<binder_uintptr_t>(token);
        size_t p = data.size();
        data.resize(p + sizeof(fbo));
        memcpy(data.data() + p, &fbo, sizeof(fbo));
    }
    size_t totalBuffersSize() const {
        size_t total = 0;
        for (const auto& b : ownedBufs) {
            total += (b->size() + 7u) & ~7u;
        }
        return total;
    }
};

class HwBinder;

// RAII reply buffer holder: MUST keep the kernel transaction buffer alive until
// the caller has executed BC_INCREFS/BC_ACQUIRE on any received BINDER_TYPE_HANDLE!
// Calling BC_FREE_BUFFER beforehand triggers binder_transaction_buffer_release()
// in drivers/android/binder.c, dropping the handle refcount to 0 and deleting it.
struct HwReply {
    bool ok = false;
    HwBinder* owner = nullptr;
    binder_uintptr_t kernelBuf = 0;
    std::vector<uint8_t> data;
    std::vector<binder_size_t> offsets;
    std::vector<std::vector<uint8_t>> bufs;  // copied BINDER_TYPE_PTR payloads (same order as PTR offsets)
    std::vector<int> fds;                    // dup'd FDs extracted from native_handle_t before BC_FREE_BUFFER

    ~HwReply();
    void releaseKernelBuffer();
    void reset();
    HwReply() = default;
    HwReply(const HwReply&) = delete;
    HwReply& operator=(const HwReply&) = delete;
};

struct HwPort {
    std::mutex mu;
    AIBinder* aospPort = nullptr;
    SehAudioConfig20 lastCfg{};

    ~HwPort() {
        if (aospPort) {
            AIBinder_decStrong(aospPort);
            aospPort = nullptr;
        }
    }
};

class HwBinder {
public:
    using LogFn = void (*)(const char*, ...);

    explicit HwBinder(LogFn logFn) : log_(logFn) {}
    ~HwBinder() { closeDevice(); }

    bool openDevice(bool startLooper = true) {
        if (fd_ >= 0) return true;
        fd_ = open("/dev/hwbinder", O_RDWR | O_CLOEXEC);
        if (fd_ < 0) {
            log_("hwbinder: open(/dev/hwbinder) failed: %s", strerror(errno));
            return false;
        }
        binder_version ver{};
        if (ioctl(fd_, BINDER_VERSION, &ver) < 0 || ver.protocol_version != BINDER_CURRENT_PROTOCOL_VERSION) {
            log_("hwbinder: version mismatch (%d)", ver.protocol_version);
            closeDevice();
            return false;
        }
        uint32_t maxThreads = 4;
        ioctl(fd_, BINDER_SET_MAX_THREADS, &maxThreads);
        mapSize_ = 1024 * 1024;
        mapped_ = mmap(nullptr, mapSize_, PROT_READ, MAP_PRIVATE, fd_, 0);
        if (mapped_ == MAP_FAILED) {
            mapped_ = nullptr;
            log_("hwbinder: mmap failed: %s", strerror(errno));
            closeDevice();
            return false;
        }
        if (startLooper) {
            running_.store(true);
            for (int i = 0; i < 2; ++i) {
                bool isMain = (i == 0);
                std::thread([this, isMain]() { readerLoop(isMain); }).detach();
            }
        }
        return true;
    }

    void closeDevice() {
        running_.store(false);
        if (fd_ >= 0) {
            close(fd_);
            fd_ = -1;
        }
        if (mapped_) {
            munmap(mapped_, mapSize_);
            mapped_ = nullptr;
        }
    }

    // Synchronous transaction: Linux binder driver delivers BR_REPLY strictly to
    // the thread that submitted BC_TRANSACTION[_SG] (current->transaction_stack).
    // Leaves rep.kernelBuf pinned until ~HwReply() so callers can acquireHandle()
    // BEFORE BC_FREE_BUFFER runs!
    bool transact(uint32_t handle, uint32_t code, HwParcel& req, HwReply& rep, int forceSg = -1) {
        std::lock_guard<std::mutex> callLock(callMu_);
        if (fd_ < 0) return false;
        rep.reset();

        const bool useSg = (forceSg == 1) ||
                           (forceSg < 0 && (!req.offsets.empty() || req.totalBuffersSize() > 0));
        struct {
            uint32_t cmd;
            binder_transaction_data td;
        } __attribute__((packed)) txPlain{};
        struct {
            uint32_t cmd;
            binder_transaction_data_sg sg;
        } __attribute__((packed)) txSg{};

        binder_transaction_data td{};
        td.target.handle = handle;
        td.code = code;
        td.flags = TF_ACCEPT_FDS;
        td.data_size = req.data.size();
        td.offsets_size = req.offsets.size() * sizeof(binder_size_t);
        td.data.ptr.buffer = req.data.empty() ? 0 : reinterpret_cast<binder_uintptr_t>(req.data.data());
        td.data.ptr.offsets = req.offsets.empty() ? 0 : reinterpret_cast<binder_uintptr_t>(req.offsets.data());

        if (useSg) {
            txSg.cmd = BC_TRANSACTION_SG;
            memcpy(&txSg.sg.transaction_data, &td, sizeof(td));
            txSg.sg.buffers_size = req.totalBuffersSize();
        } else {
            txPlain.cmd = BC_TRANSACTION;
            memcpy(&txPlain.td, &td, sizeof(td));
        }

        const void* wbuf = useSg ? static_cast<const void*>(&txSg) : static_cast<const void*>(&txPlain);
        const size_t wlen = useSg ? sizeof(txSg) : sizeof(txPlain);

        uint8_t rbuf[4096];
        bool sent = false;
        while (fd_ >= 0) {
            binder_write_read bwr{};
            if (!sent) {
                bwr.write_size = wlen;
                bwr.write_buffer = reinterpret_cast<binder_uintptr_t>(wbuf);
                sent = true;
            }
            bwr.read_size = sizeof(rbuf);
            bwr.read_buffer = reinterpret_cast<binder_uintptr_t>(rbuf);
            if (ioctl(fd_, BINDER_WRITE_READ, &bwr) < 0) {
                if (errno == EINTR) continue;
                log_("hwbinder: tx %u on handle %u failed: %s", code, handle, strerror(errno));
                return false;
            }
            size_t pos = 0;
            while (pos + 4 <= bwr.read_consumed) {
                uint32_t cmd = 0;
                memcpy(&cmd, rbuf + pos, 4);
                pos += 4;
                switch (cmd) {
                    case BR_NOOP:
                    case BR_TRANSACTION_COMPLETE:
                        break;
                    case BR_SPAWN_LOOPER:
                        if (running_.load()) {
                            std::thread([this]() { readerLoop(false); }).detach();
                        }
                        break;
                    case BR_INCREFS:
                    case BR_ACQUIRE:
                    case BR_RELEASE:
                    case BR_DECREFS:
                        pos += sizeof(binder_ptr_cookie);
                        break;
                    case BR_ERROR: {
                        int32_t err = 0;
                        if (pos + 4 <= bwr.read_consumed) {
                            memcpy(&err, rbuf + pos, 4);
                            pos += 4;
                        }
                        log_("hwbinder: tx %u on handle %u got BR_ERROR (%d)", code, handle, err);
                        return false;
                    }
                    case BR_FAILED_REPLY:
                    case BR_DEAD_REPLY:
                        log_("hwbinder: tx %u on handle %u got %s", code, handle,
                             cmd == BR_DEAD_REPLY ? "BR_DEAD_REPLY" : "BR_FAILED_REPLY");
                        return false;
                    case BR_REPLY: {
                        if (pos + sizeof(binder_transaction_data) > bwr.read_consumed) return false;
                        binder_transaction_data tr{};
                        memcpy(&tr, rbuf + pos, sizeof(tr));
                        pos += sizeof(tr);
                        copyReplyTransaction(tr, rep);
                        // Keep tr.data.ptr.buffer alive in rep.kernelBuf until ~HwReply()
                        // so acquireHandle() runs BEFORE BC_FREE_BUFFER!
                        rep.owner = this;
                        rep.kernelBuf = tr.data.ptr.buffer;
                        return rep.ok;
                    }
                    case BR_TRANSACTION: {
                        if (pos + sizeof(binder_transaction_data) > bwr.read_consumed) break;
                        binder_transaction_data tr{};
                        memcpy(&tr, rbuf + pos, sizeof(tr));
                        pos += sizeof(tr);
                        handlePortTransaction(tr);
                        freeBuffer(tr.data.ptr.buffer);
                        break;
                    }
                    default:
                        pos = bwr.read_consumed;
                        break;
                }
            }
        }
        return false;
    }

    void acquireHandle(uint32_t handle) {
        if (fd_ < 0 || handle == 0) return;
        struct {
            uint32_t cmd1;
            uint32_t h1;
            uint32_t cmd2;
            uint32_t h2;
        } __attribute__((packed)) cmds{BC_INCREFS, handle, BC_ACQUIRE, handle};
        binder_write_read bwr{};
        bwr.write_size = sizeof(cmds);
        bwr.write_buffer = reinterpret_cast<binder_uintptr_t>(&cmds);
        std::lock_guard<std::mutex> lk(ioMu_);
        ioctl(fd_, BINDER_WRITE_READ, &bwr);
    }

    void releaseHandle(uint32_t handle) {
        if (fd_ < 0 || handle == 0) return;
        struct {
            uint32_t cmd1;
            uint32_t h1;
            uint32_t cmd2;
            uint32_t h2;
        } __attribute__((packed)) cmds{BC_RELEASE, handle, BC_DECREFS, handle};
        binder_write_read bwr{};
        bwr.write_size = sizeof(cmds);
        bwr.write_buffer = reinterpret_cast<binder_uintptr_t>(&cmds);
        std::lock_guard<std::mutex> lk(ioMu_);
        ioctl(fd_, BINDER_WRITE_READ, &bwr);
    }

    void freeBuffer(binder_uintptr_t ptr) {
        if (fd_ < 0 || !ptr) return;
        struct {
            uint32_t cmd;
            binder_uintptr_t ptr;
        } __attribute__((packed)) fb{BC_FREE_BUFFER, ptr};
        binder_write_read bwr{};
        bwr.write_size = sizeof(fb);
        bwr.write_buffer = reinterpret_cast<binder_uintptr_t>(&fb);
        std::lock_guard<std::mutex> lk(ioMu_);
        ioctl(fd_, BINDER_WRITE_READ, &bwr);
    }

    bool ping(uint32_t handle) {
        HwParcel req;
        HwReply rep;
        return transact(handle, kHwTxPing, req, rep, 0);
    }

    std::string getDescriptor(uint32_t handle) {
        HwParcel req;
        HwReply rep;
        if (!transact(handle, kHwTxInterfaceDescriptor, req, rep, 0)) return {};
        if (rep.bufs.size() >= 2 && !rep.bufs[1].empty()) {
            const auto& s = rep.bufs[1];
            return std::string(reinterpret_cast<const char*>(s.data()),
                               strnlen(reinterpret_cast<const char*>(s.data()), s.size()));
        }
        return {};
    }

    // Look up a HIDL service via hwservicemanager (handle 0, IServiceManager::get tx 1).
    uint32_t getService(const char* fqName, const char* instance) {
        HwParcel req;
        req.writeCString(kHwSvcMgrDesc);
        req.writeHidlString(fqName);
        req.writeHidlString(instance);
        HwReply rep;
        if (!transact(0, 1, req, rep, 1)) return 0;
        if (rep.data.size() < 4) return 0;
        int32_t status = 0;
        memcpy(&status, rep.data.data(), 4);
        if (status != 0) return 0;
        for (binder_size_t off : rep.offsets) {
            if (off + sizeof(flat_binder_object) <= rep.data.size()) {
                flat_binder_object fbo{};
                memcpy(&fbo, rep.data.data() + off, sizeof(fbo));
                if (fbo.hdr.type == BINDER_TYPE_HANDLE && fbo.handle != 0) {
                    // Acquired BEFORE ~HwReply() frees rep.kernelBuf!
                    acquireHandle(fbo.handle);
                    return fbo.handle;
                }
            }
        }
        return 0;
    }

    // ISehBluetoothAudioProvidersFactory@2.0::sehOpenProvider (tx 1) with fallback to
    // @2.1::sehOpenProvider_2_1 (tx 3).
    uint32_t sehOpenProvider(uint32_t factoryHandle, uint8_t sessionType, uint8_t* outSehStatus) {
        struct Attempt {
            uint32_t code;
            const char* iface;
            int forceSg;
        } attempts[] = {
            {1, kSehFactory20, 1},
            {1, kSehFactory20, 0},
            {3, kSehFactory21, 1},
            {3, kSehFactory21, 0},
        };
        for (const auto& a : attempts) {
            HwParcel req;
            req.writeCString(a.iface);
            req.writeU8Padded(sessionType);
            HwReply rep;
            if (!transact(factoryHandle, a.code, req, rep, a.forceSg)) continue;
            if (rep.data.size() < 8) {
                log_("hwbinder: sehOpenProvider tx=%u sg=%d short reply (%zu bytes)", a.code, a.forceSg, rep.data.size());
                continue;
            }
            int32_t st = 0;
            memcpy(&st, rep.data.data(), 4);
            uint8_t sehSt = rep.data[4];
            if (outSehStatus) *outSehStatus = sehSt;
            if (st != 0 || sehSt != 0) {
                log_("hwbinder: sehOpenProvider tx=%u sg=%d type=%u returned st=%d sehSt=%u",
                     a.code, a.forceSg, sessionType, st, sehSt);
                return 0;
            }
            for (binder_size_t off : rep.offsets) {
                if (off + sizeof(flat_binder_object) <= rep.data.size()) {
                    flat_binder_object fbo{};
                    memcpy(&fbo, rep.data.data() + off, sizeof(fbo));
                    if (fbo.hdr.type == BINDER_TYPE_HANDLE && fbo.handle != 0) {
                        // Acquired BEFORE ~HwReply() frees rep.kernelBuf!
                        acquireHandle(fbo.handle);
                        return fbo.handle;
                    }
                }
            }
            log_("hwbinder: sehOpenProvider tx=%u sg=%d ok but no handle in reply (%zu offs)",
                 a.code, a.forceSg, rep.offsets.size());
            return 0;
        }
        std::string desc = getDescriptor(factoryHandle);
        bool alive = ping(factoryHandle);
        log_("hwbinder: all sehOpenProvider attempts failed on handle=%u desc='%s' ping=%d type=%u",
             factoryHandle, desc.c_str(), alive ? 1 : 0, sessionType);
        return 0;
    }

    // ISehBluetoothAudioProvider@2.0::sehStartSession (tx 1)
    bool sehStartSession(uint32_t providerHandle, const std::shared_ptr<HwPort>& port,
                         const SehAudioConfig20& cfg, HidlMqDesc& outMq,
                         uintptr_t* outPortToken, uint8_t* outSehStatus) {
        uintptr_t token = registerPort(port);
        if (outPortToken) *outPortToken = token;
        HwParcel req;
        req.writeCString(kSehProvider20);
        req.writeLocalBinder(token);
        req.writeBufferObj(cfg.raw, sizeof(cfg.raw), 0, 0, 0);
        HwReply rep;
        if (!transact(providerHandle, 1, req, rep, 1) || rep.data.size() < 8) {
            unregisterPort(token);
            if (outPortToken) *outPortToken = 0;
            return false;
        }
        int32_t st = 0;
        memcpy(&st, rep.data.data(), 4);
        uint8_t sehSt = rep.data[4];
        if (outSehStatus) *outSehStatus = sehSt;
        if (st != 0 || sehSt != 0) {
            log_("hwbinder: sehStartSession returned st=%d sehSt=%u", st, sehSt);
            unregisterPort(token);
            if (outPortToken) *outPortToken = 0;
            return false;
        }
        outMq.fds = std::move(rep.fds);
        rep.fds.clear();
        if (!parseMqDesc(rep, outMq)) {
            unregisterPort(token);
            if (outPortToken) *outPortToken = 0;
            return false;
        }
        return true;
    }

    void sehStreamStarted(uint32_t providerHandle, uint8_t sehStatus) {
        HwParcel req;
        req.writeCString(kSehProvider20);
        req.writeU8Padded(sehStatus);
        HwReply rep;
        transact(providerHandle, 2, req, rep, 1);
    }

    void sehStreamSuspended(uint32_t providerHandle, uint8_t sehStatus) {
        HwParcel req;
        req.writeCString(kSehProvider20);
        req.writeU8Padded(sehStatus);
        HwReply rep;
        transact(providerHandle, 3, req, rep, 1);
    }

    void sehEndSession(uint32_t providerHandle, uintptr_t portToken) {
        if (providerHandle) {
            HwParcel req;
            req.writeCString(kSehProvider20);
            HwReply rep;
            transact(providerHandle, 4, req, rep, 1);
        }
        if (portToken) unregisterPort(portToken);
    }

    uintptr_t registerPort(const std::shared_ptr<HwPort>& port) {
        std::lock_guard<std::mutex> lk(portMu_);
        uintptr_t token = nextPortToken_++;
        ports_[token] = port;
        return token;
    }

    void unregisterPort(uintptr_t token) {
        if (!token) return;
        std::lock_guard<std::mutex> lk(portMu_);
        ports_.erase(token);
    }

private:
    std::shared_ptr<HwPort> lookupPort(uintptr_t token) {
        std::lock_guard<std::mutex> lk(portMu_);
        auto it = ports_.find(token);
        return it == ports_.end() ? nullptr : it->second;
    }

    void copyReplyTransaction(const binder_transaction_data& tr, HwReply& rep) {
        const auto* base = reinterpret_cast<const uint8_t*>(tr.data.ptr.buffer);
        if (!base && tr.data_size > 0) return;
        if (tr.data_size > 0) rep.data.assign(base, base + tr.data_size);
        size_t nOff = tr.offsets_size / sizeof(binder_size_t);
        const auto* offs = reinterpret_cast<const binder_size_t*>(tr.data.ptr.offsets);
        if (offs && nOff > 0) rep.offsets.assign(offs, offs + nOff);
        rep.bufs.clear();
        for (binder_size_t off : rep.offsets) {
            if (off + sizeof(binder_object_header) > tr.data_size) continue;
            binder_object_header hdr{};
            memcpy(&hdr, base + off, sizeof(hdr));
            if (hdr.type == BINDER_TYPE_PTR && off + sizeof(binder_buffer_object) <= tr.data_size) {
                binder_buffer_object b{};
                memcpy(&b, base + off, sizeof(b));
                const auto* bp = reinterpret_cast<const uint8_t*>(b.buffer);
                if (bp && b.length > 0 && b.length <= 65536) {
                    rep.bufs.emplace_back(bp, bp + b.length);
                } else {
                    rep.bufs.emplace_back();
                }
            } else if (hdr.type == BINDER_TYPE_FDA && off + sizeof(binder_fd_array_object) <= tr.data_size) {
                binder_fd_array_object fda{};
                memcpy(&fda, base + off, sizeof(fda));
                if (fda.parent < nOff && fda.num_fds > 0 && fda.num_fds <= 16) {
                    binder_size_t poff = offs[fda.parent];
                    if (poff + sizeof(binder_buffer_object) <= tr.data_size) {
                        binder_buffer_object pb{};
                        memcpy(&pb, base + poff, sizeof(pb));
                        const auto* pbp = reinterpret_cast<const uint8_t*>(pb.buffer);
                        if (pbp && fda.parent_offset + fda.num_fds * 4 <= pb.length) {
                            for (binder_size_t k = 0; k < fda.num_fds; ++k) {
                                int rfd = -1;
                                memcpy(&rfd, pbp + fda.parent_offset + k * 4, 4);
                                if (rfd >= 0) {
                                    int dfd = fcntl(rfd, F_DUPFD_CLOEXEC, 0);
                                    if (dfd >= 0) rep.fds.push_back(dfd);
                                }
                            }
                        }
                    }
                }
            }
        }
        rep.ok = true;
    }

    bool parseMqDesc(const HwReply& rep, HidlMqDesc& out) {
        std::vector<binder_buffer_object> bufs;
        for (binder_size_t off : rep.offsets) {
            if (off + sizeof(binder_buffer_object) <= rep.data.size()) {
                binder_object_header hdr{};
                memcpy(&hdr, rep.data.data() + off, sizeof(hdr));
                if (hdr.type == BINDER_TYPE_PTR) {
                    binder_buffer_object b{};
                    memcpy(&b, rep.data.data() + off, sizeof(b));
                    bufs.push_back(b);
                }
            }
        }
        // MQDescriptorSync<uint8_t> wire size is 32 bytes:
        //   offset 0..15:  hidl_vec<GrantorDescriptor> (buffer@0, size@8, owns@12)
        //   offset 16..31: hidl_handle (native_handle@16, owns@24)
        //   (optional offset 32..39: quantum@32, flags@36 in 40-byte variants)
        if (bufs.empty() || rep.bufs.empty() || rep.bufs[0].size() < 32) {
            log_("hwbinder: MQDescriptor buffer missing or too short (%zu bufs, sz=%zu)",
                 bufs.size(), rep.bufs.empty() ? 0 : rep.bufs[0].size());
            return false;
        }
        const auto& mq = rep.bufs[0];
        uint32_t grantorCount = 0;
        memcpy(&grantorCount, mq.data() + 8, 4);
        out.quantum = 1;  // sizeof(uint8_t)
        out.flags = 1;    // SynchronizedReadWrite
        if (mq.size() >= 40) {
            int32_t q = 0, f = 0;
            memcpy(&q, mq.data() + 32, 4);
            memcpy(&f, mq.data() + 36, 4);
            if (q > 0) out.quantum = q;
            if (f > 0) out.flags = f;
        }

        // GrantorDescriptorHidl is 24 bytes:
        //   uint32_t flags (0), uint32_t fdIndex (4), uint32_t offset (8),
        //   uint32_t _pad (12), uint64_t extent (16).
        for (size_t i = 1; i < bufs.size() && i < rep.bufs.size(); ++i) {
            const auto& b = bufs[i];
            const auto& bytes = rep.bufs[i];
            if ((b.flags & BINDER_BUFFER_FLAG_HAS_PARENT) && b.parent == 0 && b.parent_offset == 0 && grantorCount > 0 && grantorCount <= 16) {
                size_t stride = bytes.size() / grantorCount;
                if (stride >= 16) {
                    out.grantors.clear();
                    for (uint32_t g = 0; g < grantorCount; ++g) {
                        const uint8_t* p = bytes.data() + g * stride;
                        HidlGrantor gr{};
                        memcpy(&gr.fdIndex, p + 4, 4);
                        memcpy(&gr.offset, p + 8, 4);
                        memcpy(&gr.extent, p + (stride >= 24 ? 16 : stride - 8), 8);
                        out.grantors.push_back(gr);
                    }
                }
            } else if ((b.flags & BINDER_BUFFER_FLAG_HAS_PARENT) && b.parent == 0 && b.parent_offset == 16 && bytes.size() >= 12) {
                int32_t numFds = 0, numInts = 0;
                memcpy(&numFds, bytes.data() + 4, 4);
                memcpy(&numInts, bytes.data() + 8, 4);
                if (numFds >= 0 && numFds <= 16 && numInts >= 0 && numInts <= 64 &&
                    bytes.size() >= static_cast<size_t>(12 + (numFds + numInts) * 4)) {
                    out.ints.resize(static_cast<size_t>(numInts));
                    for (int32_t j = 0; j < numInts; ++j) {
                        memcpy(&out.ints[j], bytes.data() + 12 + (numFds + j) * 4, 4);
                    }
                }
            }
        }
        if (out.grantors.empty() || out.fds.empty()) {
            log_("hwbinder: parseMqDesc incomplete (grantors=%zu, fds=%zu, bufs=%zu)",
                 out.grantors.size(), out.fds.size(), bufs.size());
            return false;
        }
        return true;
    }

    void sendReply(HwParcel& rep) {
        struct {
            uint32_t cmd;
            binder_transaction_data_sg sg;
        } __attribute__((packed)) tx{};
        binder_transaction_data td{};
        td.data_size = rep.data.size();
        td.offsets_size = rep.offsets.size() * sizeof(binder_size_t);
        td.data.ptr.buffer = rep.data.empty() ? 0 : reinterpret_cast<binder_uintptr_t>(rep.data.data());
        td.data.ptr.offsets = rep.offsets.empty() ? 0 : reinterpret_cast<binder_uintptr_t>(rep.offsets.data());
        tx.cmd = BC_REPLY_SG;
        memcpy(&tx.sg.transaction_data, &td, sizeof(td));
        tx.sg.buffers_size = rep.totalBuffersSize();
        binder_write_read bwr{};
        bwr.write_size = sizeof(tx);
        bwr.write_buffer = reinterpret_cast<binder_uintptr_t>(&tx);
        std::lock_guard<std::mutex> lk(ioMu_);
        ioctl(fd_, BINDER_WRITE_READ, &bwr);
    }

    void handlePortTransaction(const binder_transaction_data& tr) {
        bool oneway = (tr.flags & TF_ONE_WAY) != 0;
        std::shared_ptr<HwPort> port = lookupPort(static_cast<uintptr_t>(tr.cookie));
        HwParcel rep;
        if (tr.code == kHwTxPing) {
            rep.writeU32(0);
            if (!oneway) sendReply(rep);
            return;
        }
        if (tr.code == kHwTxInterfaceDescriptor) {
            rep.writeU32(0);
            rep.writeHidlString(kSehPort20);
            if (!oneway) sendReply(rep);
            return;
        }
        if (tr.code == kHwTxInterfaceChain) {
            rep.writeU32(0);
            struct { uint64_t buf; uint32_t size; uint32_t owns; } vec{0, 2, 0};
            size_t vecObj = rep.writeBufferObj(&vec, sizeof(vec), 0, 0, 0);
            struct HidlStr { uint64_t buf; uint32_t size; uint32_t owns; };
            HidlStr items[2] = {
                {0, static_cast<uint32_t>(strlen(kSehPort20)), 0},
                {0, static_cast<uint32_t>(strlen(kHidlBase)), 0},
            };
            size_t arrObj = rep.writeBufferObj(items, sizeof(items), BINDER_BUFFER_FLAG_HAS_PARENT, vecObj, 0);
            rep.writeBufferObj(kSehPort20, strlen(kSehPort20) + 1, BINDER_BUFFER_FLAG_HAS_PARENT, arrObj, 0);
            rep.writeBufferObj(kHidlBase, strlen(kHidlBase) + 1, BINDER_BUFFER_FLAG_HAS_PARENT, arrObj, sizeof(HidlStr));
            if (!oneway) sendReply(rep);
            return;
        }
        AIBinder* aosp = nullptr;
        SehAudioConfig20 lastCfg{};
        if (port) {
            std::lock_guard<std::mutex> lk(port->mu);
            if (port->aospPort) {
                aosp = port->aospPort;
                AIBinder_incStrong(aosp);
                lastCfg = port->lastCfg;
            }
        }
        if (!aosp) {
            rep.writeU32(0);
            if (!oneway) sendReply(rep);
            return;
        }
        // AIDL IBluetoothAudioPort transaction codes:
        //   1 = getPresentationPosition
        //   2 = startStream(bool isLowLatency)
        //   3 = stopStream()
        //   4 = suspendStream()
        //   5 = updateSourceMetadata
        //   6 = updateSinkMetadata
        auto callAidlSimple = [&](transaction_code_t aidlCode, bool writeBoolFalse) -> int32_t {
            AParcel* in = nullptr;
            AParcel* out = nullptr;
            int32_t ex = -1;
            if (AIBinder_prepareTransaction(aosp, &in) == STATUS_OK) {
                if (writeBoolFalse) AParcel_writeBool(in, false);
                if (AIBinder_transact(aosp, aidlCode, &in, &out, 0) == STATUS_OK && out) {
                    if (AParcel_readInt32(out, &ex) != STATUS_OK) ex = -1;
                }
                if (out) AParcel_delete(out);
            }
            return ex;
        };
        switch (tr.code) {
            case 1: {  // sehStartStream -> AIDL startStream (tx 2)
                int32_t ex = callAidlSimple(FIRST_CALL_TRANSACTION + 1, true);
                log_("ISehBluetoothAudioPort::sehStartStream -> %d", ex);
                rep.writeU32(ex == 0 ? 0u : static_cast<uint32_t>(-1));
                break;
            }
            case 2: {  // sehSuspendStream -> AIDL suspendStream (tx 4)
                int32_t ex = callAidlSimple(FIRST_CALL_TRANSACTION + 3, false);
                log_("ISehBluetoothAudioPort::sehSuspendStream -> %d", ex);
                rep.writeU32(ex == 0 ? 0u : static_cast<uint32_t>(-1));
                break;
            }
            case 3: {  // sehStopStream -> AIDL stopStream (tx 3)
                int32_t ex = callAidlSimple(FIRST_CALL_TRANSACTION + 2, false);
                log_("ISehBluetoothAudioPort::sehStopStream -> %d", ex);
                rep.writeU32(ex == 0 ? 0u : static_cast<uint32_t>(-1));
                break;
            }
            case 4: {  // sehGetPresentationPosition -> AIDL getPresentationPosition (tx 1)
                uint64_t delayNs = 0, octets = 0, tvSec = 0, tvNsec = 0;
                uint8_t sehSt = 2;  // FAILURE
                AParcel* in = nullptr;
                AParcel* out = nullptr;
                if (AIBinder_prepareTransaction(aosp, &in) == STATUS_OK &&
                    AIBinder_transact(aosp, FIRST_CALL_TRANSACTION + 0, &in, &out, 0) == STATUS_OK && out) {
                    int32_t ex = -1;
                    AParcel_readInt32(out, &ex);
                    if (ex == 0) {
                        int32_t nonNull = 0, pSize = 0;
                        AParcel_readInt32(out, &nonNull);
                        if (nonNull == 1 && AParcel_readInt32(out, &pSize) == STATUS_OK) {
                            int64_t d = 0, o = 0;
                            AParcel_readInt64(out, &d);
                            AParcel_readInt64(out, &o);
                            delayNs = static_cast<uint64_t>(d > 0 ? d : 0);
                            octets = static_cast<uint64_t>(o > 0 ? o : 0);
                            int32_t tsNonNull = 0, tsSize = 0;
                            AParcel_readInt32(out, &tsNonNull);
                            if (tsNonNull == 1 && AParcel_readInt32(out, &tsSize) == STATUS_OK) {
                                int64_t s = 0, ns = 0;
                                AParcel_readInt64(out, &s);
                                AParcel_readInt64(out, &ns);
                                tvSec = static_cast<uint64_t>(s > 0 ? s : 0);
                                tvNsec = static_cast<uint64_t>(ns > 0 ? ns : 0);
                            }
                            sehSt = 0;  // SUCCESS
                        }
                    }
                    AParcel_delete(out);
                } else if (out) {
                    AParcel_delete(out);
                }
                rep.writeU32(0);
                rep.writeU8Padded(sehSt);
                rep.writeU64(delayNs);
                rep.writeU64(octets);
                struct { uint64_t tvSec; uint64_t tvNSec; } ts{tvSec, tvNsec};
                rep.writeBufferObj(&ts, sizeof(ts), 0, 0, 0);
                break;
            }
            case 5:  // sehUpdateMetadata
            case 6:  // sehUpdateSinkMetadata
                rep.writeU32(0);
                break;
            case 7:  // sehGetAudioConfiguration
                rep.writeU32(0);
                rep.writeU8Padded(0);
                rep.writeBufferObj(lastCfg.raw, sizeof(lastCfg.raw), 0, 0, 0);
                break;
            default:
                rep.writeU32(0);
                break;
        }
        AIBinder_decStrong(aosp);
        if (!oneway) sendReply(rep);
    }

    void readerLoop(bool isMainLooper) {
        uint32_t enterCmd = isMainLooper ? BC_ENTER_LOOPER : BC_REGISTER_LOOPER;
        binder_write_read initBwr{};
        initBwr.write_size = sizeof(enterCmd);
        initBwr.write_buffer = reinterpret_cast<binder_uintptr_t>(&enterCmd);
        ioctl(fd_, BINDER_WRITE_READ, &initBwr);

        uint8_t rbuf[4096];
        while (running_.load() && fd_ >= 0) {
            binder_write_read bwr{};
            bwr.read_size = sizeof(rbuf);
            bwr.read_buffer = reinterpret_cast<binder_uintptr_t>(rbuf);
            if (ioctl(fd_, BINDER_WRITE_READ, &bwr) < 0) {
                if (errno == EINTR) continue;
                break;
            }
            size_t pos = 0;
            while (pos + 4 <= bwr.read_consumed) {
                uint32_t cmd = 0;
                memcpy(&cmd, rbuf + pos, 4);
                pos += 4;
                switch (cmd) {
                    case BR_NOOP:
                    case BR_TRANSACTION_COMPLETE:
                        break;
                    case BR_SPAWN_LOOPER:
                        if (running_.load()) {
                            std::thread([this]() { readerLoop(false); }).detach();
                        }
                        break;
                    case BR_INCREFS:
                    case BR_ACQUIRE:
                    case BR_RELEASE:
                    case BR_DECREFS:
                        pos += sizeof(binder_ptr_cookie);
                        break;
                    case BR_TRANSACTION: {
                        if (pos + sizeof(binder_transaction_data) > bwr.read_consumed) break;
                        binder_transaction_data tr{};
                        memcpy(&tr, rbuf + pos, sizeof(tr));
                        pos += sizeof(tr);
                        handlePortTransaction(tr);
                        freeBuffer(tr.data.ptr.buffer);
                        break;
                    }
                    default:
                        pos = bwr.read_consumed;
                        break;
                }
            }
        }
    }

    LogFn log_;
    int fd_ = -1;
    void* mapped_ = nullptr;
    size_t mapSize_ = 0;
    std::atomic<bool> running_{false};
    std::mutex callMu_;
    std::mutex ioMu_;
    std::mutex portMu_;
    uintptr_t nextPortToken_ = 1;
    std::map<uintptr_t, std::shared_ptr<HwPort>> ports_;
};

inline void HwReply::releaseKernelBuffer() {
    if (owner && kernelBuf) {
        owner->freeBuffer(kernelBuf);
        kernelBuf = 0;
    }
    owner = nullptr;
}

inline void HwReply::reset() {
    releaseKernelBuffer();
    ok = false;
    data.clear();
    offsets.clear();
    bufs.clear();
    for (int fd : fds) {
        if (fd >= 0) close(fd);
    }
    fds.clear();
}

inline HwReply::~HwReply() {
    reset();
}

}  // namespace oneos_hidl
