// oneos_btaudio: Bluetooth audio for a guest on a Galaxy that serves only
// Samsung's Bluetooth audio HAL.
//
// The SM8750 and older Galaxies (S25, S24, S23, Z Fold7, Z Flip7/5, A5x) register
// only vendor.samsung.hardware.bluetooth.audio.ISehBluetoothAudioProviderFactory,
// not Android's android.hardware.bluetooth.audio.IBluetoothAudioProviderFactory,
// so a guest's Bluetooth stack finds no audio HAL: devices connect and the sound
// stays on the phone speaker (0.4.32 reports: S24 Ultra, S25 Ultra, A57).
//
// Samsung's interface is Android's version 2 under other names (read from One
// UI's libbluetooth_jni.so, which has the Seh client stubs): the same
// transaction codes (factory 1-2, provider 1-6, port 1-7), the same SessionType,
// PcmConfiguration, PresentationPosition and LatencyMode, and the same
// android.hardware.audio.common metadata. Two differences: the port has an 8th
// method, sehGetAudioConfiguration, and the codec unions (CodecConfiguration.
// CodecSpecific, CodecCapabilities.Capabilities) have Samsung's SSC at tag 6,
// so Android's vendor (6) and opus (7) are Samsung's 7 and 8.
//
// This process registers Android's factory and forwards every call to
// Samsung's with the parcel copied as it is, under the other interface name:
//   factory 1 getProviderCapabilities: SSC entries dropped, tags 7/8 -> 6/7
//   factory 2 openProvider: the provider wrapped
//   provider 2 startSession: the guest's port wrapped (as Samsung's port, VINTF
//     stability so the vendor HAL may call it), codec tags 6/7 -> 7/8
//   provider 5 updateAudioConfiguration: codec tags 6/7 -> 7/8
//   port 8 sehGetAudioConfiguration: the configuration of the last start or update
// It answers version 2 for Android's interfaces, so the guest's stack never asks
// for the version 4 methods Samsung does not have.
//
// The guest's stack asks servicemanager AServiceManager_isDeclared() before it
// looks for the factory, so the session also declares the instance in the
// device manifest (oneos_switch.sh, ONEOS_GUEST_BT_AUDIO_BRIDGE).
//
// Usage: oneos_btaudio            serve (until killed)
//        oneos_btaudio --declared NAME   print 1 if servicemanager has NAME declared
//        oneos_btaudio --check     print what this phone has
//        oneos_btaudio --loop      a test bridge from Android's factory to itself (.../oneostest)
//        oneos_btaudio --client NAME   the first calls a guest's stack makes, against NAME
#include <android/binder_ibinder.h>
#include <android/binder_parcel.h>
#include <android/binder_status.h>
#include <android/log.h>
#include <dlfcn.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include <condition_variable>
#include <memory>
#include <mutex>
#include <vector>

#include "oneos_btaudio_hidl.h"

namespace {

const char* kTag = "OneOSBtAudio";
const char* kAospFactoryName = "android.hardware.bluetooth.audio.IBluetoothAudioProviderFactory/default";
const char* kSehFactoryName = "vendor.samsung.hardware.bluetooth.audio.ISehBluetoothAudioProviderFactory/default";

const char* kAospFactory = "android.hardware.bluetooth.audio.IBluetoothAudioProviderFactory";
const char* kAospProvider = "android.hardware.bluetooth.audio.IBluetoothAudioProvider";
const char* kAospPort = "android.hardware.bluetooth.audio.IBluetoothAudioPort";
const char* kSehFactory = "vendor.samsung.hardware.bluetooth.audio.ISehBluetoothAudioProviderFactory";
const char* kSehProvider = "vendor.samsung.hardware.bluetooth.audio.ISehBluetoothAudioProvider";
const char* kSehPort = "vendor.samsung.hardware.bluetooth.audio.ISehBluetoothAudioPort";

// --loop (a test on a phone that has Android's HAL): the "Samsung" side is
// Android's own factory, codec tags are left as they are, and the bridge
// registers as .../oneostest, which nothing but --client uses.
bool gLoop = false;
bool gWatchReplacements = false;
const char* kLoopName = "android.hardware.bluetooth.audio.IBluetoothAudioProviderFactory/oneostest";

// android.hardware.bluetooth.audio version 2 (aidl_api/.../2/.hash): Samsung's
// interface matches it, so the guest's stack is told this one.
const int32_t kAospVersion = 2;
const char* kAospHash = "b82d5b9f717bbf63bef774ee8f72572065ca61ce";
// What One UI's BnSehBluetoothAudioPort answers.
const int32_t kSehPortVersion = 2;

const transaction_code_t kGetInterfaceVersion = FIRST_CALL_TRANSACTION + 16777214;
const transaction_code_t kGetInterfaceHash = FIRST_CALL_TRANSACTION + 16777213;

void logf(const char* fmt, ...) {
    va_list a, b;
    va_start(a, fmt);
    va_copy(b, a);
    __android_log_vprint(ANDROID_LOG_INFO, kTag, fmt, a);
    vfprintf(stderr, fmt, b);
    fputc('\n', stderr);
    va_end(b);
    va_end(a);
}

// Not in the NDK headers (LL-NDK / platform), but exported by every
// libbinder_ndk.so since Android 12.
struct Platform {
    AIBinder* (*checkService)(const char*) = nullptr;
    binder_exception_t (*addService)(AIBinder*, const char*) = nullptr;
    bool (*isDeclared)(const char*) = nullptr;
    void* (*registerForServiceNotifications)(const char*, void (*)(const char*, AIBinder*, void*), void*) = nullptr;
    void (*markVintf)(AIBinder*) = nullptr;
    bool (*setThreads)(uint32_t) = nullptr;
    void (*startPool)() = nullptr;
    void (*joinPool)() = nullptr;
    bool load() {
        void* h = dlopen("libbinder_ndk.so", RTLD_NOW);
        if (!h) return false;
        checkService = reinterpret_cast<decltype(checkService)>(dlsym(h, "AServiceManager_checkService"));
        addService = reinterpret_cast<decltype(addService)>(dlsym(h, "AServiceManager_addService"));
        isDeclared = reinterpret_cast<decltype(isDeclared)>(dlsym(h, "AServiceManager_isDeclared"));
        registerForServiceNotifications = reinterpret_cast<decltype(registerForServiceNotifications)>(
                dlsym(h, "AServiceManager_registerForServiceNotifications"));
        markVintf = reinterpret_cast<decltype(markVintf)>(dlsym(h, "AIBinder_markVintfStability"));
        setThreads = reinterpret_cast<decltype(setThreads)>(dlsym(h, "ABinderProcess_setThreadPoolMaxThreadCount"));
        startPool = reinterpret_cast<decltype(startPool)>(dlsym(h, "ABinderProcess_startThreadPool"));
        joinPool = reinterpret_cast<decltype(joinPool)>(dlsym(h, "ABinderProcess_joinThreadPool"));
        return checkService && addService && isDeclared && markVintf && setThreads && startPool && joinPool;
    }
} P;

struct FactoryWatch {
    std::mutex mutex;
    std::condition_variable changed;
    bool replaced = false;
};

void onFactoryRegistration(const char*, AIBinder* registered, void* cookie) {
    auto* watch = static_cast<FactoryWatch*>(cookie);
    // The bridge is local. A remote binder means another process took the name.
    // Do not call servicemanager here: its notification lock is held in callback.
    const bool remote = AIBinder_isRemote(registered);
    AIBinder_decStrong(registered);  // the callback transfers ownership
    if (remote) {
        {
            std::lock_guard<std::mutex> lock(watch->mutex);
            watch->replaced = true;
        }
        watch->changed.notify_one();
    }
}

AIBinder_Class* gAospFactoryCls;
AIBinder_Class* gAospProviderCls;
AIBinder_Class* gAospPortCls;  // client side: the guest's port
AIBinder_Class* gSehFactoryCls;  // client side
AIBinder_Class* gSehProviderCls;  // client side
AIBinder_Class* gSehPortCls;

AIBinder* gSehFactory;

// The configuration of a session, as Samsung's parcel (for sehGetAudioConfiguration).
struct Session {
    std::mutex m;
    AParcel* config = nullptr;  // owned
    ~Session() {
        if (config) AParcel_delete(config);
    }
};

struct ProviderData {
    AIBinder* seh;  // strong ref held
    int32_t type = -1;  // the SessionType it was opened for (1 software A2DP, 2 offload A2DP, ...)
    std::shared_ptr<Session> session = std::make_shared<Session>();
};

struct PortData {
    AIBinder* aosp;  // the guest's IBluetoothAudioPort, strong ref held
    std::shared_ptr<Session> session;
};

// Android's codec tags -> Samsung's (CodecSpecific / Capabilities unions).
int32_t codecTagToSeh(int32_t t) { return !gLoop && t >= 6 ? t + 1 : t; }

binder_status_t writeOkStatus(AParcel* out) {
    AStatus* ok = AStatus_newOk();
    binder_status_t st = AParcel_writeStatusHeader(out, ok);
    AStatus_delete(ok);
    return st;
}

binder_status_t copyRest(const AParcel* in, AParcel* to, int32_t from) {
    int32_t end = AParcel_getDataSize(in);
    if (end <= from) return STATUS_OK;
    return AParcel_appendFrom(in, to, from, end - from);
}

// Sends `code` to `target` with the argument bytes of `in` from `from` on and
// copies the whole reply (status header included) into `out`.
binder_status_t forward(AIBinder* target, transaction_code_t code, const AParcel* in, int32_t from, AParcel* out) {
    AParcel* req = nullptr;
    binder_status_t st = AIBinder_prepareTransaction(target, &req);
    if (st != STATUS_OK) return st;
    st = copyRest(in, req, from);
    if (st != STATUS_OK) {
        AParcel_delete(req);
        return st;
    }
    AParcel* rep = nullptr;
    st = AIBinder_transact(target, code, &req, &rep, 0);
    if (st != STATUS_OK) return st;
    st = AParcel_appendFrom(rep, out, 0, AParcel_getDataSize(rep));
    AParcel_delete(rep);
    return st;
}

// Reads the header of a parcelable or union written as a value: the non-null
// marker, and for a union its tag, the member's marker and the member's size
// (a parcelable member starts with its size, which counts itself). Fills the
// extent of the whole value. One shape for an argument, a vector element and a
// union member: [1] [tag] [1] [size] fields...
struct Value {
    int32_t start = 0, end = 0;
    int32_t tag = -1;
    int32_t member = -1;  // where the member's size is, or -1 (null)
};
binder_status_t readUnionValue(const AParcel* p, Value* v) {
    v->start = AParcel_getDataPosition(p);
    int32_t marker = 0, inner = 0, size = 0;
    if (AParcel_readInt32(p, &marker) != STATUS_OK) return STATUS_BAD_VALUE;
    if (marker == 0) {  // null
        v->end = AParcel_getDataPosition(p);
        return STATUS_OK;
    }
    if (AParcel_readInt32(p, &v->tag) != STATUS_OK || AParcel_readInt32(p, &inner) != STATUS_OK) return STATUS_BAD_VALUE;
    if (inner == 0) {  // a null member
        v->end = AParcel_getDataPosition(p);
        return STATUS_OK;
    }
    v->member = AParcel_getDataPosition(p);
    if (AParcel_readInt32(p, &size) != STATUS_OK || size < 4) return STATUS_BAD_VALUE;
    v->end = v->member + size;
    if (v->end > AParcel_getDataSize(p)) return STATUS_BAD_VALUE;
    return AParcel_setDataPosition(p, v->end);
}

// Copies an AudioConfiguration from `in` (at its current position, which it
// leaves after the value) to `to`, Android's codec tags made Samsung's.
binder_status_t copyAudioConfiguration(const AParcel* in, AParcel* to) {
    Value v;
    binder_status_t st = readUnionValue(in, &v);
    if (st != STATUS_OK) return st;
    int32_t start = v.start, end = v.end, ps = v.member;
    // a2dpConfig: CodecConfiguration {size, codecType, encodedAudioBitrate,
    // peerMtu, isScmstEnabled, CodecSpecific config: [1] [tag] ...}
    if (v.tag == 1 && ps >= 0 && end - ps >= 28) {
        int32_t tagPos = ps + 24;
        AParcel_setDataPosition(in, tagPos);
        int32_t inner = 0;
        AParcel_readInt32(in, &inner);
        int32_t mapped = codecTagToSeh(inner);
        st = AParcel_appendFrom(in, to, start, tagPos - start);
        if (st == STATUS_OK) st = AParcel_writeInt32(to, mapped);
        if (st == STATUS_OK) st = AParcel_appendFrom(in, to, tagPos + 4, end - tagPos - 4);
    } else {
        st = AParcel_appendFrom(in, to, start, end - start);
    }
    AParcel_setDataPosition(in, end);
    return st;
}

void saveConfig(const std::shared_ptr<Session>& s, const AParcel* in, int32_t from) {
    AParcel* p = AParcel_create();
    AParcel_setDataPosition(in, from);
    if (copyAudioConfiguration(in, p) != STATUS_OK) {
        AParcel_delete(p);
        return;
    }
    std::lock_guard<std::mutex> l(s->m);
    if (s->config) AParcel_delete(s->config);
    s->config = p;
}

void* onCreatePass(void* args) { return args; }
void onDestroyNothing(void*) {}
binder_status_t onTransactNone(AIBinder*, transaction_code_t, const AParcel*, AParcel*) {
    return STATUS_UNKNOWN_TRANSACTION;
}

binder_status_t answerMeta(transaction_code_t code, AParcel* out, int32_t version, const char* hash) {
    binder_status_t st = writeOkStatus(out);
    if (st != STATUS_OK) return st;
    if (code == kGetInterfaceVersion) return AParcel_writeInt32(out, version);
    return AParcel_writeString(out, hash, strlen(hash));
}

// ---- Samsung's port, served to the vendor HAL for the guest's port ----

void portDestroy(void* d) {
    auto* pd = static_cast<PortData*>(d);
    AIBinder_decStrong(pd->aosp);
    delete pd;
}

binder_status_t portTransact(AIBinder* self, transaction_code_t code, const AParcel* in, AParcel* out) {
    auto* pd = static_cast<PortData*>(AIBinder_getUserData(self));
    if (code == kGetInterfaceVersion || code == kGetInterfaceHash)
        return answerMeta(code, out, kSehPortVersion, "notfrozen");
    if (code == FIRST_CALL_TRANSACTION + 7) {  // sehGetAudioConfiguration
        std::lock_guard<std::mutex> l(pd->session->m);
        if (!pd->session->config) return STATUS_FAILED_TRANSACTION;
        binder_status_t st = writeOkStatus(out);
        if (st != STATUS_OK) return st;
        return AParcel_appendFrom(pd->session->config, out, 0, AParcel_getDataSize(pd->session->config));
    }
    if (code < FIRST_CALL_TRANSACTION || code > FIRST_CALL_TRANSACTION + 6) return STATUS_UNKNOWN_TRANSACTION;
    return forward(pd->aosp, code, in, AParcel_getDataPosition(in), out);
}

// ---- Android's provider, served to the guest ----

void providerDestroy(void* d) {
    auto* pd = static_cast<ProviderData*>(d);
    AIBinder_decStrong(pd->seh);
    delete pd;
}

binder_status_t providerTransact(AIBinder* self, transaction_code_t code, const AParcel* in, AParcel* out) {
    auto* pd = static_cast<ProviderData*>(AIBinder_getUserData(self));
    if (code == kGetInterfaceVersion || code == kGetInterfaceHash)
        return answerMeta(code, out, kAospVersion, kAospHash);
    switch (code - FIRST_CALL_TRANSACTION) {
        case 2:  // streamStarted
        case 3:  // streamSuspended
            logf("%s (session type %d)", code - FIRST_CALL_TRANSACTION == 2 ? "streamStarted" : "streamSuspended", pd->type);
            return forward(pd->seh, code, in, AParcel_getDataPosition(in), out);
        case 0:  // endSession
        case 5:  // setLowLatencyModeAllowed
            return forward(pd->seh, code, in, AParcel_getDataPosition(in), out);
        case 1: {  // startSession(port, AudioConfiguration, LatencyMode[])
            AIBinder* guestPort = nullptr;
            binder_status_t st = AParcel_readStrongBinder(in, &guestPort);
            if (st != STATUS_OK || !guestPort) return st != STATUS_OK ? st : STATUS_UNEXPECTED_NULL;
            if (!AIBinder_associateClass(guestPort, gAospPortCls)) {
                AIBinder_decStrong(guestPort);
                return STATUS_BAD_TYPE;
            }
            auto* portData = new PortData{guestPort, pd->session};  // takes the ref
            AIBinder* sehPort = AIBinder_new(gSehPortCls, portData);
            P.markVintf(sehPort);
            int32_t cfgPos = AParcel_getDataPosition(in);
            saveConfig(pd->session, in, cfgPos);
            AParcel_setDataPosition(in, cfgPos);

            AParcel* req = nullptr;
            st = AIBinder_prepareTransaction(pd->seh, &req);
            if (st == STATUS_OK) st = AParcel_writeStrongBinder(req, sehPort);
            AIBinder_decStrong(sehPort);  // the parcel holds it now
            if (st == STATUS_OK) st = copyAudioConfiguration(in, req);
            if (st == STATUS_OK) st = copyRest(in, req, AParcel_getDataPosition(in));
            if (st != STATUS_OK) {
                if (req) AParcel_delete(req);
                return st;
            }
            AParcel* rep = nullptr;
            st = AIBinder_transact(pd->seh, code, &req, &rep, 0);
            if (st != STATUS_OK) {
                logf("startSession: Samsung's provider failed: %d", st);
                return st;
            }
            st = AParcel_appendFrom(rep, out, 0, AParcel_getDataSize(rep));
            AParcel_delete(rep);
            logf("startSession forwarded (session type %d)", pd->type);
            return st;
        }
        case 4: {  // updateAudioConfiguration(AudioConfiguration)
            int32_t cfgPos = AParcel_getDataPosition(in);
            saveConfig(pd->session, in, cfgPos);
            AParcel_setDataPosition(in, cfgPos);
            AParcel* req = nullptr;
            binder_status_t st = AIBinder_prepareTransaction(pd->seh, &req);
            if (st == STATUS_OK) st = copyAudioConfiguration(in, req);
            if (st != STATUS_OK) {
                if (req) AParcel_delete(req);
                return st;
            }
            AParcel* rep = nullptr;
            st = AIBinder_transact(pd->seh, code, &req, &rep, 0);
            if (st != STATUS_OK) return st;
            st = AParcel_appendFrom(rep, out, 0, AParcel_getDataSize(rep));
            AParcel_delete(rep);
            return st;
        }
        default:
            return STATUS_UNKNOWN_TRANSACTION;
    }
}

// ---- Android's factory, served to the guest ----

// getProviderCapabilities reply: Samsung's AudioCapabilities[] made Android's:
// SSC codec entries dropped, codec tags 7/8 -> 6/7, unknown union members dropped.
binder_status_t translateCapabilities(const AParcel* rep, AParcel* out) {
    AStatus* status = nullptr;
    binder_status_t st = AParcel_readStatusHeader(rep, &status);
    if (st != STATUS_OK) return st;
    bool ok = AStatus_isOk(status);
    AStatus_delete(status);
    if (!ok) return AParcel_appendFrom(rep, out, 0, AParcel_getDataSize(rep));
    int32_t n = 0;
    if (AParcel_readInt32(rep, &n) != STATUS_OK) return STATUS_BAD_VALUE;
    struct Elem { int32_t start, end, tagPos, tag; };
    std::vector<Elem> keep;
    for (int32_t i = 0; i < n; i++) {
        Value v;
        if (readUnionValue(rep, &v) != STATUS_OK) return STATUS_BAD_VALUE;
        if (v.tag > 2) continue;  // not one of Android's
        int32_t end = v.end, ps = v.member;
        Elem e{v.start, end, -1, 0};
        // a2dpCapabilities: CodecCapabilities {size, codecType, Capabilities: [1] [tag] ...}
        if (v.tag == 1 && ps >= 0 && end - ps >= 16) {
            e.tagPos = ps + 12;
            AParcel_setDataPosition(rep, e.tagPos);
            AParcel_readInt32(rep, &e.tag);
            AParcel_setDataPosition(rep, end);
            if (!gLoop) {
                if (e.tag == 6) continue;  // Samsung's SSC
                if (e.tag > 6) e.tag -= 1;
            }
        }
        keep.push_back(e);
    }
    st = writeOkStatus(out);
    if (st == STATUS_OK) st = AParcel_writeInt32(out, static_cast<int32_t>(keep.size()));
    for (const Elem& e : keep) {
        if (st != STATUS_OK) break;
        if (e.tagPos < 0) {
            st = AParcel_appendFrom(rep, out, e.start, e.end - e.start);
            continue;
        }
        st = AParcel_appendFrom(rep, out, e.start, e.tagPos - e.start);
        if (st == STATUS_OK) st = AParcel_writeInt32(out, e.tag);
        if (st == STATUS_OK) st = AParcel_appendFrom(rep, out, e.tagPos + 4, e.end - e.tagPos - 4);
    }
    if (n != static_cast<int32_t>(keep.size()))
        logf("capabilities: %d of Samsung's %d entries passed on", static_cast<int>(keep.size()), n);
    return st;
}

// A strong reference, released at the end of the scope.
struct Ref {
    AIBinder* b;
    ~Ref() {
        if (b) AIBinder_decStrong(b);
    }
};

// Samsung's factory, fetched again after its process (the audio HAL) died.
// The caller gets its own reference.
std::mutex gFactoryLock;
AIBinder* sehFactory() {
    std::lock_guard<std::mutex> l(gFactoryLock);
    if (!AIBinder_isAlive(gSehFactory)) {
        AIBinder* f = P.checkService(kSehFactoryName);
        if (f && AIBinder_associateClass(f, gSehFactoryCls)) {
            AIBinder_decStrong(gSehFactory);
            gSehFactory = f;
            logf("Samsung's factory fetched again (its process restarted)");
        } else if (f) {
            AIBinder_decStrong(f);
        }
    }
    AIBinder_incStrong(gSehFactory);  // the dead one if none came back: the call fails as it would have
    return gSehFactory;
}

binder_status_t factoryTransact(AIBinder*, transaction_code_t code, const AParcel* in, AParcel* out) {
    if (code == kGetInterfaceVersion || code == kGetInterfaceHash)
        return answerMeta(code, out, kAospVersion, kAospHash);
    Ref sehRef{sehFactory()};
    AIBinder* seh = sehRef.b;
    if (code == FIRST_CALL_TRANSACTION) {  // getProviderCapabilities(SessionType)
        AParcel* req = nullptr;
        binder_status_t st = AIBinder_prepareTransaction(seh, &req);
        if (st != STATUS_OK) return st;
        st = copyRest(in, req, AParcel_getDataPosition(in));
        if (st != STATUS_OK) {
            AParcel_delete(req);
            return st;
        }
        AParcel* rep = nullptr;
        st = AIBinder_transact(seh, code, &req, &rep, 0);
        if (st != STATUS_OK) return st;
        st = translateCapabilities(rep, out);
        AParcel_delete(rep);
        return st;
    }
    if (code == FIRST_CALL_TRANSACTION + 1) {  // openProvider(SessionType)
        int32_t sessionType = -1;
        int32_t pos = AParcel_getDataPosition(in);
        AParcel_readInt32(in, &sessionType);
        AParcel* req = nullptr;
        binder_status_t st = AIBinder_prepareTransaction(seh, &req);
        if (st != STATUS_OK) return st;
        st = copyRest(in, req, pos);
        if (st != STATUS_OK) {
            AParcel_delete(req);
            return st;
        }
        AParcel* rep = nullptr;
        st = AIBinder_transact(seh, code, &req, &rep, 0);
        if (st != STATUS_OK) return st;
        AStatus* status = nullptr;
        st = AParcel_readStatusHeader(rep, &status);
        if (st != STATUS_OK) {
            AParcel_delete(rep);
            return st;
        }
        if (!AStatus_isOk(status)) {
            const char* why = AStatus_getDescription(status);
            logf("openProvider(session type %d): Samsung's factory refused: %s", sessionType, why);
            AStatus_deleteDescription(why);
            AStatus_delete(status);
            st = AParcel_appendFrom(rep, out, 0, AParcel_getDataSize(rep));
            AParcel_delete(rep);
            return st;
        }
        AStatus_delete(status);
        AIBinder* prov = nullptr;
        st = AParcel_readStrongBinder(rep, &prov);
        AParcel_delete(rep);
        if (st != STATUS_OK) return st;
        AIBinder* mine = nullptr;
        if (prov) {
            if (!AIBinder_associateClass(prov, gSehProviderCls)) {
                AIBinder_decStrong(prov);
                return STATUS_BAD_TYPE;
            }
            auto* data = new ProviderData{prov};
            data->type = sessionType;
            mine = AIBinder_new(gAospProviderCls, data);
        }
        logf("openProvider(session type %d): %s", sessionType, prov ? "Samsung's provider" : "none");
        st = writeOkStatus(out);
        if (st == STATUS_OK) st = AParcel_writeStrongBinder(out, mine);
        if (mine) AIBinder_decStrong(mine);
        return st;
    }
    return STATUS_UNKNOWN_TRANSACTION;
}

void defineClasses() {
    gAospFactoryCls = AIBinder_Class_define(kAospFactory, onCreatePass, onDestroyNothing, factoryTransact);
    gAospProviderCls = AIBinder_Class_define(kAospProvider, onCreatePass, providerDestroy, providerTransact);
    gAospPortCls = AIBinder_Class_define(kAospPort, onCreatePass, onDestroyNothing, onTransactNone);
    gSehFactoryCls = AIBinder_Class_define(gLoop ? kAospFactory : kSehFactory, onCreatePass, onDestroyNothing, onTransactNone);
    gSehProviderCls = AIBinder_Class_define(gLoop ? kAospProvider : kSehProvider, onCreatePass, onDestroyNothing, onTransactNone);
    gSehPortCls = AIBinder_Class_define(gLoop ? kAospPort : kSehPort, onCreatePass, portDestroy, portTransact);
}

// --client NAME: what a guest's stack does first, against NAME.
int client(const char* name) {
    AIBinder* f = P.checkService(name);
    if (!f) {
        printf("no %s\n", name);
        return 1;
    }
    AIBinder_Class* fc = AIBinder_Class_define(kAospFactory, onCreatePass, onDestroyNothing, onTransactNone);
    AIBinder_Class* pc = AIBinder_Class_define(kAospProvider, onCreatePass, onDestroyNothing, onTransactNone);
    if (!AIBinder_associateClass(f, fc)) {
        printf("%s is not %s\n", name, kAospFactory);
        return 1;
    }
    auto call = [](AIBinder* b, transaction_code_t code, int32_t arg, bool hasArg, AParcel** rep) {
        AParcel* req = nullptr;
        binder_status_t st = AIBinder_prepareTransaction(b, &req);
        if (st == STATUS_OK && hasArg) st = AParcel_writeInt32(req, arg);
        if (st == STATUS_OK) st = AIBinder_transact(b, code, &req, rep, 0);
        if (st != STATUS_OK) return st;
        AStatus* s = nullptr;
        st = AParcel_readStatusHeader(*rep, &s);
        if (st == STATUS_OK && !AStatus_isOk(s)) st = STATUS_FAILED_TRANSACTION;
        AStatus_delete(s);
        return st;
    };
    AParcel* rep = nullptr;
    int32_t v = -1;
    if (call(f, kGetInterfaceVersion, 0, false, &rep) == STATUS_OK) AParcel_readInt32(rep, &v);
    if (rep) AParcel_delete(rep), rep = nullptr;
    printf("factory version %d\n", v);
    for (int32_t type : {1, 2}) {
        int32_t n = -1, tags[8] = {0};
        binder_status_t st = call(f, FIRST_CALL_TRANSACTION, type, true, &rep);
        if (st == STATUS_OK) {
            AParcel_readInt32(rep, &n);
            for (int32_t i = 0; i < n && i < 8; i++) {
                Value v;
                if (readUnionValue(rep, &v) != STATUS_OK) break;
                tags[i] = v.tag;
                if (v.tag == 1 && v.member >= 0) {  // the codec's tag, as 10 + tag
                    int32_t t = -1;
                    AParcel_setDataPosition(rep, v.member + 12);
                    AParcel_readInt32(rep, &t);
                    tags[i] = 10 + t;
                    AParcel_setDataPosition(rep, v.end);
                }
            }
        }
        if (rep) AParcel_delete(rep), rep = nullptr;
        printf("capabilities(session %d): status %d, %d entries, tags", type, st, n);
        for (int32_t i = 0; i < n && i < 8; i++) printf(" %d", tags[i]);
        printf("\n");
        AIBinder* prov = nullptr;
        st = call(f, FIRST_CALL_TRANSACTION + 1, type, true, &rep);
        if (st == STATUS_OK) AParcel_readStrongBinder(rep, &prov);
        if (rep) AParcel_delete(rep), rep = nullptr;
        int32_t pv = -1;
        if (prov && AIBinder_associateClass(prov, pc) && call(prov, kGetInterfaceVersion, 0, false, &rep) == STATUS_OK)
            AParcel_readInt32(rep, &pv);
        if (rep) AParcel_delete(rep), rep = nullptr;
        printf("openProvider(session %d): status %d, provider %s, version %d\n", type, st, prov ? "yes" : "no", pv);
        if (prov) AIBinder_decStrong(prov);
    }
    AIBinder_decStrong(f);
    return 0;
}

// --- HIDL 2.0/2.1 -> AIDL bridge (--hidl, e.g. Galaxy S22 SM8450 / taro) ---
bool gHidlMode = false;
oneos_hidl::HwBinder* gHw = nullptr;
uint32_t gHwFactoryHandle = 0;
AIBinder_Class* gHidlFactoryCls = nullptr;
AIBinder_Class* gHidlProviderCls = nullptr;

struct HidlProviderData {
    uint32_t handle = 0;  // 0 for sessionType == 2 offload placeholder
    int32_t sessionType = 0;
    std::shared_ptr<oneos_hidl::HwPort> port;
    uintptr_t portToken = 0;
};

static binder_status_t beginParcelable(AParcel* p, int32_t* startPos) {
    binder_status_t st = AParcel_writeInt32(p, 1);  // non-null
    if (st != STATUS_OK) return st;
    *startPos = AParcel_getDataPosition(p);
    return AParcel_writeInt32(p, 0);  // size placeholder
}

static binder_status_t endParcelable(AParcel* p, int32_t startPos) {
    int32_t endPos = AParcel_getDataPosition(p);
    binder_status_t st = AParcel_setDataPosition(p, startPos);
    if (st == STATUS_OK) st = AParcel_writeInt32(p, endPos - startPos);
    if (st == STATUS_OK) st = AParcel_setDataPosition(p, endPos);
    return st;
}

void hidlProviderDestroy(void* p) {
    auto* d = static_cast<HidlProviderData*>(p);
    if (!d) return;
    if (gHw) {
        if (d->handle || d->portToken) {
            gHw->sehEndSession(d->handle, d->portToken);
            d->portToken = 0;
        }
        if (d->handle) gHw->releaseHandle(d->handle);
    }
    d->port.reset();
    delete d;
}

binder_status_t hidlProviderTransact(AIBinder* b, transaction_code_t code, const AParcel* in, AParcel* out) {
    if (code == kGetInterfaceVersion) {
        binder_status_t st = writeOkStatus(out);
        return st == STATUS_OK ? AParcel_writeInt32(out, kAospVersion) : st;
    }
    if (code == kGetInterfaceHash) {
        binder_status_t st = writeOkStatus(out);
        return st == STATUS_OK ? AParcel_writeString(out, kAospHash, static_cast<int32_t>(strlen(kAospHash))) : st;
    }
    auto* d = static_cast<HidlProviderData*>(AIBinder_getUserData(b));
    if (!d || !gHw) return STATUS_BAD_VALUE;

    if (code == FIRST_CALL_TRANSACTION + 0) {  // endSession()
        if (d->handle || d->portToken) {
            gHw->sehEndSession(d->handle, d->portToken);
            d->portToken = 0;
        }
        d->port.reset();
        logf("hidl endSession(type=%d)", d->sessionType);
        return writeOkStatus(out);
    }
    if (code == FIRST_CALL_TRANSACTION + 1) {  // startSession(port, audioConfig, latencyModes) -> MQDescriptor
        if (!d->handle) {
            // Placeholder for A2DP_HARDWARE_OFFLOAD_ENCODING_DATAPATH (sessionType == 2):
            // refuses start cleanly so the stack uses software A2DP (sessionType == 1).
            logf("hidl startSession(type=%d): no offload session behind placeholder, refused", d->sessionType);
            AStatus* err = AStatus_fromServiceSpecificErrorWithMessage(-1, "no hardware offload session");
            binder_status_t st = AParcel_writeStatusHeader(out, err);
            AStatus_delete(err);
            return st;
        }
        AIBinder* aospPort = nullptr;
        binder_status_t st = AParcel_readStrongBinder(in, &aospPort);
        if (st != STATUS_OK || !aospPort) return STATUS_BAD_VALUE;
        if (!AIBinder_associateClass(aospPort, gAospPortCls)) {
            logf("hidl startSession: AIBinder_associateClass(%s) failed", kAospPort);
        }
        oneos_hidl::SehAudioConfig20 cfg{};
        int32_t cfgNonNull = 0, cfgTag = -1;
        int32_t sampleRateHz = 48000;
        int8_t channelMode = 2, bitsPerSample = 16;
        AParcel_readInt32(in, &cfgNonNull);
        if (cfgNonNull == 1) {
            AParcel_readInt32(in, &cfgTag);
            if (cfgTag == 0) {  // pcmConfig
                int32_t pNonNull = 0, pSize = 0, intervalUs = 0;
                AParcel_readInt32(in, &pNonNull);
                if (pNonNull == 1 && AParcel_readInt32(in, &pSize) == STATUS_OK) {
                    int32_t startPos = AParcel_getDataPosition(in) - 4;
                    AParcel_readInt32(in, &sampleRateHz);
                    AParcel_readByte(in, &channelMode);
                    AParcel_readByte(in, &bitsPerSample);
                    AParcel_readInt32(in, &intervalUs);
                    AParcel_setDataPosition(in, startPos + pSize);
                }
            }
        }
        cfg.raw[0] = 0;  // hidl_d = pcmConfig
        uint32_t srMask = oneos_hidl::sampleRateToHidlMask(sampleRateHz);
        memcpy(cfg.raw + 4, &srMask, 4);
        cfg.raw[8] = oneos_hidl::channelModeToHidl(channelMode);
        cfg.raw[9] = oneos_hidl::bitsPerSampleToHidl(static_cast<int8_t>(static_cast<uint8_t>(bitsPerSample)));

        if (d->portToken) {
            gHw->sehEndSession(d->handle, d->portToken);
            d->portToken = 0;
        }
        d->port.reset();

        auto portObj = std::make_shared<oneos_hidl::HwPort>();
        portObj->aospPort = aospPort;  // ownership transferred to HwPort
        portObj->lastCfg = cfg;

        oneos_hidl::HidlMqDesc mq;
        uintptr_t token = 0;
        uint8_t sehSt = 2;
        if (!gHw->sehStartSession(d->handle, portObj, cfg, mq, &token, &sehSt)) {
            logf("hidl startSession(type=%d, %dHz ch=%d bits=%d) failed: sehStatus=%u",
                 d->sessionType, sampleRateHz, static_cast<int>(channelMode),
                 static_cast<int>(static_cast<uint8_t>(bitsPerSample)), sehSt);
            AStatus* err = AStatus_fromServiceSpecificErrorWithMessage(-1, "HIDL sehStartSession failed");
            st = AParcel_writeStatusHeader(out, err);
            AStatus_delete(err);
            return st;
        }
        d->port = std::move(portObj);
        d->portToken = token;
        logf("hidl startSession(type=%d, %dHz ch=%d bits=%d): OK (%zu grantors, %zu fds, q=%d, f=%d)",
             d->sessionType, sampleRateHz, static_cast<int>(channelMode),
             static_cast<int>(static_cast<uint8_t>(bitsPerSample)),
             mq.grantors.size(), mq.fds.size(), mq.quantum, mq.flags);

        st = writeOkStatus(out);
        int32_t mqStart = 0;
        if (st == STATUS_OK) st = beginParcelable(out, &mqStart);
        if (st == STATUS_OK) st = AParcel_writeInt32(out, static_cast<int32_t>(mq.grantors.size()));
        for (const auto& gr : mq.grantors) {
            int32_t gStart = 0;
            if (st == STATUS_OK) st = beginParcelable(out, &gStart);
            if (st == STATUS_OK) st = AParcel_writeInt32(out, static_cast<int32_t>(gr.fdIndex));
            if (st == STATUS_OK) st = AParcel_writeInt32(out, static_cast<int32_t>(gr.offset));
            if (st == STATUS_OK) st = AParcel_writeInt64(out, static_cast<int64_t>(gr.extent));
            if (st == STATUS_OK) st = endParcelable(out, gStart);
        }
        int32_t nhStart = 0;
        if (st == STATUS_OK) st = beginParcelable(out, &nhStart);
        if (st == STATUS_OK) st = AParcel_writeInt32(out, static_cast<int32_t>(mq.fds.size()));
        for (int fd : mq.fds) {
            // AParcel_writeParcelFileDescriptor already writes its own non-null header (1).
            if (st == STATUS_OK) st = AParcel_writeParcelFileDescriptor(out, fd);
        }
        if (st == STATUS_OK) {
            st = AParcel_writeInt32Array(out, mq.ints.empty() ? nullptr : mq.ints.data(),
                                         static_cast<int32_t>(mq.ints.size()));
        }
        if (st == STATUS_OK) st = endParcelable(out, nhStart);
        if (st == STATUS_OK) st = AParcel_writeInt32(out, mq.quantum);
        if (st == STATUS_OK) st = AParcel_writeInt32(out, mq.flags);
        if (st == STATUS_OK) st = endParcelable(out, mqStart);
        return st;
    }
    if (code == FIRST_CALL_TRANSACTION + 2) {  // streamStarted(BluetoothAudioStatus)
        int32_t status = 0;
        AParcel_readInt32(in, &status);
        uint8_t hst = oneos_hidl::mapAidlStatusToHidl(status);
        logf("hidl streamStarted(%d -> %u)", status, hst);
        if (d->handle) gHw->sehStreamStarted(d->handle, hst);
        return writeOkStatus(out);
    }
    if (code == FIRST_CALL_TRANSACTION + 3) {  // streamSuspended(BluetoothAudioStatus)
        int32_t status = 0;
        AParcel_readInt32(in, &status);
        uint8_t hst = oneos_hidl::mapAidlStatusToHidl(status);
        logf("hidl streamSuspended(%d -> %u)", status, hst);
        if (d->handle) gHw->sehStreamSuspended(d->handle, hst);
        return writeOkStatus(out);
    }
    if (code == FIRST_CALL_TRANSACTION + 4 || code == FIRST_CALL_TRANSACTION + 5) {
        // updateAudioConfiguration / setLowLatencyModeAllowed
        return writeOkStatus(out);
    }
    return STATUS_UNKNOWN_TRANSACTION;
}

binder_status_t hidlFactoryTransact(AIBinder*, transaction_code_t code, const AParcel* in, AParcel* out) {
    if (code == kGetInterfaceVersion) {
        binder_status_t st = writeOkStatus(out);
        return st == STATUS_OK ? AParcel_writeInt32(out, kAospVersion) : st;
    }
    if (code == kGetInterfaceHash) {
        binder_status_t st = writeOkStatus(out);
        return st == STATUS_OK ? AParcel_writeString(out, kAospHash, static_cast<int32_t>(strlen(kAospHash))) : st;
    }
    if (code == FIRST_CALL_TRANSACTION + 0) {  // getProviderCapabilities(SessionType)
        int32_t sessionType = -1;
        AParcel_readInt32(in, &sessionType);
        binder_status_t st = writeOkStatus(out);
        if (sessionType == 1 || sessionType == 3) {
            // Match primary-out 48 kHz for A2DP so AudioFlinger duplicating threads
            // do not play ringtones at 2x speed.
            static const int32_t kA2dpRates[] = {48000};
            static const int32_t kHaRates[] = {16000, 24000};
            static const int8_t kChans[] = {1, 2};     // MONO, STEREO
            static const int8_t kA2dpBits[] = {16, 24, 32};
            static const int8_t kHaBits[] = {16};
            static const int32_t kIntervals[] = {0};
            if (st == STATUS_OK) st = AParcel_writeInt32(out, 1);  // 1 AudioCapabilities entry
            if (st == STATUS_OK) st = AParcel_writeInt32(out, 1);  // non-null union
            if (st == STATUS_OK) st = AParcel_writeInt32(out, 0);  // tag 0 = pcmCapabilities
            int32_t pStart = 0;
            if (st == STATUS_OK) st = beginParcelable(out, &pStart);
            if (sessionType == 3) {
                if (st == STATUS_OK) st = AParcel_writeInt32Array(out, kHaRates, 2);
                if (st == STATUS_OK) st = AParcel_writeByteArray(out, kChans, 2);
                if (st == STATUS_OK) st = AParcel_writeByteArray(out, kHaBits, 1);
            } else {
                if (st == STATUS_OK) st = AParcel_writeInt32Array(out, kA2dpRates, 1);
                if (st == STATUS_OK) st = AParcel_writeByteArray(out, kChans, 2);
                if (st == STATUS_OK) st = AParcel_writeByteArray(out, kA2dpBits, 3);
            }
            if (st == STATUS_OK) st = AParcel_writeInt32Array(out, kIntervals, 1);
            if (st == STATUS_OK) st = endParcelable(out, pStart);
            return st;
        }
        return st == STATUS_OK ? AParcel_writeInt32(out, 0) : st;
    }
    if (code == FIRST_CALL_TRANSACTION + 1) {  // openProvider(SessionType)
        int32_t sessionType = -1;
        AParcel_readInt32(in, &sessionType);
        if (sessionType == 2) {
            // A2DP_HARDWARE_OFFLOAD_ENCODING_DATAPATH. One UI 9.5's Bluetooth stack
            // unconditionally opens it at startup even with a2dp_offload.disabled=true
            // and aborts after 3 refusals. Return a placeholder provider that opens
            // nothing in Samsung's HAL and refuses startSession so software A2DP runs.
            auto* data = new HidlProviderData{};
            data->handle = 0;
            data->sessionType = 2;
            AIBinder* mine = AIBinder_new(gHidlProviderCls, data);
            logf("hidl openProvider(type=2): placeholder (no hardware offload through this bridge)");
            binder_status_t st = writeOkStatus(out);
            if (st == STATUS_OK) st = AParcel_writeStrongBinder(out, mine);
            if (mine) AIBinder_decStrong(mine);
            return st;
        }
        if (sessionType != 1 && sessionType != 3) {
            AStatus* err = AStatus_fromExceptionCodeWithMessage(EX_ILLEGAL_ARGUMENT, "unsupported sessionType");
            binder_status_t st = AParcel_writeStatusHeader(out, err);
            AStatus_delete(err);
            return st;
        }
        if (!gHw || !gHwFactoryHandle) return STATUS_FAILED_TRANSACTION;
        static std::mutex gHwFactoryMu;
        uint32_t handle = 0;
        {
            std::lock_guard<std::mutex> lk(gHwFactoryMu);
            handle = gHwFactoryHandle;
        }
        uint8_t sehSt = 2;
        uint32_t prov = gHw->sehOpenProvider(handle, static_cast<uint8_t>(sessionType & 0xff), &sehSt);
        if (!prov) {
            std::lock_guard<std::mutex> lk(gHwFactoryMu);
            uint32_t refreshed = gHw->getService(oneos_hidl::kSehFactory21, "default");
            if (!refreshed) refreshed = gHw->getService(oneos_hidl::kSehFactory20, "default");
            if (refreshed) {
                uint32_t old = gHwFactoryHandle;
                gHwFactoryHandle = refreshed;
                handle = refreshed;
                if (old && old != refreshed) gHw->releaseHandle(old);
            }
            if (handle) {
                prov = gHw->sehOpenProvider(handle, static_cast<uint8_t>(sessionType & 0xff), &sehSt);
            }
        }
        if (!prov) {
            logf("hidl openProvider(type=%d) failed: sehStatus=%u", sessionType, sehSt);
            AStatus* err = AStatus_fromServiceSpecificErrorWithMessage(-1, "HIDL sehOpenProvider failed");
            binder_status_t st = AParcel_writeStatusHeader(out, err);
            AStatus_delete(err);
            return st;
        }
        auto* data = new HidlProviderData{};
        data->handle = prov;
        data->sessionType = sessionType;
        AIBinder* mine = AIBinder_new(gHidlProviderCls, data);
        logf("hidl openProvider(type=%d): handle %u", sessionType, prov);
        binder_status_t st = writeOkStatus(out);
        if (st == STATUS_OK) st = AParcel_writeStrongBinder(out, mine);
        if (mine) AIBinder_decStrong(mine);
        return st;
    }
    return STATUS_UNKNOWN_TRANSACTION;
}

}  // namespace

int main(int argc, char** argv) {
    if (!P.load()) {
        logf("libbinder_ndk.so lacks the service manager calls");
        return 2;
    }
    if (argc == 3 && !strcmp(argv[1], "--declared")) {
        printf("%d\n", P.isDeclared(argv[2]) ? 1 : 0);
        return 0;
    }
    if (argc == 3 && !strcmp(argv[1], "--client")) return client(argv[2]);
    for (int i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--watch-replacements")) gWatchReplacements = true;
        if (!strcmp(argv[i], "--hidl")) gHidlMode = true;
    }
    if (argc == 2 && !strcmp(argv[1], "--loop")) {
        gLoop = true;
        kSehFactoryName = kAospFactoryName;
        kAospFactoryName = kLoopName;
    }
    if (argc == 2 && !strcmp(argv[1], "--check")) {
        AIBinder* s = P.checkService(kSehFactoryName);
        AIBinder* a = P.checkService(kAospFactoryName);
        int hidlFound = 0;
        {
            oneos_hidl::HwBinder hw(logf);
            if (hw.openDevice(false)) {
                uint32_t h = hw.getService(oneos_hidl::kSehFactory21, "default");
                if (!h) h = hw.getService(oneos_hidl::kSehFactory20, "default");
                if (h) {
                    hidlFound = 1;
                    hw.releaseHandle(h);
                }
            }
        }
        printf("samsung_factory=%d samsung_hidl=%d android_factory=%d android_declared=%d\n",
               s != nullptr, hidlFound, a != nullptr, P.isDeclared(kAospFactoryName) ? 1 : 0);
        if (s) AIBinder_decStrong(s);
        if (a) AIBinder_decStrong(a);
        return 0;
    }
    defineClasses();
    P.setThreads(4);
    P.startPool();
    AIBinder* factory = nullptr;
    if (gHidlMode) {
        gHidlFactoryCls = AIBinder_Class_define(kAospFactory, onCreatePass, onDestroyNothing, hidlFactoryTransact);
        gHidlProviderCls = AIBinder_Class_define(kAospProvider, onCreatePass, hidlProviderDestroy, hidlProviderTransact);
        gHw = new oneos_hidl::HwBinder(logf);
        if (!gHw->openDevice()) {
            logf("hidl: could not open /dev/hwbinder");
            return 1;
        }
        for (int i = 0; i < 100 && !gHwFactoryHandle; i++) {
            gHwFactoryHandle = gHw->getService(oneos_hidl::kSehFactory21, "default");
            if (!gHwFactoryHandle) gHwFactoryHandle = gHw->getService(oneos_hidl::kSehFactory20, "default");
            if (!gHwFactoryHandle) usleep(100 * 1000);
        }
        if (!gHwFactoryHandle) {
            logf("hidl: no Samsung HIDL ISehBluetoothAudioProvidersFactory/default; nothing to bridge");
            return 1;
        }
        {
            std::string desc = gHw->getDescriptor(gHwFactoryHandle);
            logf("hidl: resolved factory handle=%u desc='%s' ping=%d",
                 gHwFactoryHandle, desc.c_str(), gHw->ping(gHwFactoryHandle) ? 1 : 0);
        }
        factory = AIBinder_new(gHidlFactoryCls, nullptr);
    } else {
        for (int i = 0; i < 100 && !gSehFactory; i++) {
            gSehFactory = P.checkService(kSehFactoryName);
            if (!gSehFactory) usleep(100 * 1000);
        }
        if (!gSehFactory) {
            logf("no %s: nothing to bridge", kSehFactoryName);
            return 1;
        }
        if (!AIBinder_associateClass(gSehFactory, gSehFactoryCls)) {
            logf("%s is not Samsung's factory", kSehFactoryName);
            return 1;
        }
        factory = AIBinder_new(gAospFactoryCls, nullptr);
    }
    binder_exception_t ex = P.addService(factory, kAospFactoryName);
    if (ex != EX_NONE) {
        logf("could not register %s: exception %d", kAospFactoryName, ex);
        return 1;
    }
    logf("serving %s for Samsung's %s factory (declared: %d)", kAospFactoryName,
         gHidlMode ? "HIDL 2.1" : "AIDL", P.isDeclared(kAospFactoryName) ? 1 : 0);
    if (gWatchReplacements) {
        // Galaxy S24 Ultra with the Pixel, PixelOS, LineageOS and Infinity-X
        // images (oneos_switch.sh passes the flag there only; pull request
        // #358, ankaserdev): servicemanager tells this process when another
        // one registers the name, and only then does the bridge take it back,
        // instead of registering again every second. Where the phone's
        // libbinder_ndk lacks the notification call, or the watch is refused,
        // the once-a-second loop below runs as everywhere else.
        FactoryWatch* watch = new FactoryWatch;  // lives as long as the process
        void* notification = P.registerForServiceNotifications
                ? P.registerForServiceNotifications(kAospFactoryName, onFactoryRegistration, watch) : nullptr;
        if (notification) {
            logf("watching %s for registrations by other processes", kAospFactoryName);
            int restorations = 0;
            while (true) {
                {
                    std::unique_lock<std::mutex> lock(watch->mutex);
                    watch->changed.wait(lock, [watch] { return watch->replaced; });
                    watch->replaced = false;
                }
                ex = P.addService(factory, kAospFactoryName);
                logf("%s taken by another process: registered again (%d): exception %d", kAospFactoryName,
                     ++restorations, ex);
            }
        }
        logf("no registration notifications for %s: registering again every second", kAospFactoryName);
    }
    // Keep the name. Samsung's audio HAL also carries Qualcomm's provider for
    // Android's factory and registers it under the same name once the guest's
    // Bluetooth opens (it can, now that the session declares the name). That
    // replaces this bridge, and the guest's stack then opens its A2DP sessions
    // on Qualcomm's provider, which the audio HAL's own Bluetooth path (PAL)
    // never listens to: it waits for Samsung's sessions, so every playback start
    // fails with -38 and the sound stays on the speaker (Galaxy S23 on ColorOS,
    // report c49cdbce: "Registered AIDL 1.0 service ... status=0" 52 s after
    // this bridge, then "Rx device start failed with status -38"). 0.4.97 checked the name
    // once a second and re-registered when another process held it, but that never fired
    // (report dcb7e310, S23 on 0.4.97: the takeover 45 s in, no re-registration logged):
    // most likely this process's service lookups are answered from libbinder's own cache,
    // which still holds our binder (not proven on a phone). So register again every second without asking: servicemanager takes
    // the same binder again as a no-op, and after a takeover the name is ours within a
    // second. A log line every 10 minutes shows the bridge is alive.
    int rounds = 0, last = EX_NONE;
    while (true) {
        sleep(1);
        ex = P.addService(factory, kAospFactoryName);
        rounds++;
        if (ex != last || rounds % 600 == 0)
            logf("%s registered again (round %d): exception %d", kAospFactoryName, rounds, ex);
        last = ex;
    }
    return 0;
}
