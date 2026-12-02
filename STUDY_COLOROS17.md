# Estudo Técnico e Arquitetura MVP: ColorOS 17 no OneOS (Host One UI 8 / `SM-S908E`)

> [!IMPORTANT]
> **Contexto-chave:** O OneOS **já suporta ColorOS 17** (`coloros17-findx9u-in-1105` via conjunto `x9u-in-1105-sultra` e `coloros17-findn6` via `n6-f8u`/`n6-global-f8`) em hosts Samsung **Android 17 / One UI 9.x (SDK 37)**. O que estava **bloqueado** era executar a **ColorOS 17 (Android 17, SDK 37)** em aparelhos ainda na **One UI 8.0 / 8.5 (Android 16, SDK 36)** como o **Galaxy S22 Ultra (`s-ultra-8450`, `SM-S908E`, `b0q`, Snapdragon `SM8450`, kernel 5.10, HIDL composer, sem SVE2/SME)** — exatamente a ponte `A17-on-A16` recém-provada em `oneui95-a16` e `infinityx-a16`.

---

## 1. Fase 1 — Diagnóstico Técnico e Mapeamento

### 1.1 Bloqueios Atuais no OneOS (Pré-MVP)

1. **App Gerenciador & Gates ([`Experimental.kt`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/Experimental.kt#L29-L39), [`Profiles.kt`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/Profiles.kt#L1254-L1262), [`Gates.kt`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/Gates.kt#L506-L551)):**
   - Em [`Profiles.kt`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/Profiles.kt#L1254-L1262), o perfil `S_ULTRA_8450` oferece em modo estável apenas `OXYGEN16_CHOICE` (`oxygenos16-cph2745`, SDK 36).
   - No modo de teste `A17_ON_A16` (`withOneUi95OnA16`, L1480-L1490), `Experimental.A17_ON_A16_IMAGES` aceitava **somente** `oneui95-s948b` e `infinityx41-findx9u`, bloqueando `coloros17-findx9u-in-1105` com `R_ANDROID_DIFFERS`.
   - Em [`oneos_root.sh`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/app/src/full/assets/root/oneos_root.sh#L808-L817), `a17_on_a16()` e `a17_on_a16_set()` (L1201-L1206) aceitavam apenas `oneui95-s948b` e `infinityx41-findx9u`.
   - Em [`PackageSets.kt`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/PackageSets.kt#L354-L368) e [`app/build.gradle.kts`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/app/build.gradle.kts#L358-L411), `x9u-in-1105-sultra` não inclui os 11 payloads extras de Android 17 para host A16 (`A16_EXTRA_PAYLOADS`), nem `tethering_connectivity_native_a17.so`, nem os patches `a16_*` (`services_patched.jar`, `framework_patched.jar`, `telephony-common_patched.jar`). Além disso, `OneOsFilesTask` em `build.gradle.kts` exige que todo `PackageSet` listado no APK tenha arquivos presentes no repo ou hashes publicados em `remote.txt` + `sizes.txt`.

2. **Scripts de Preparação e Propriedades em Runtime ([`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L498-L545), [`guest_props.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_props.sh#L1958-L2004)):**
   - **Bloqueio crítico identificado:** `A17_ON_A16=1` só era ativado quando `ro.build.version.oneui=` existia em `system/build.prop` **ou** `INFINITYX_A16_IMAGE=1` era detectado.
   - Em uma imagem ColorOS 17 (`coloros17-findx9u-in-1105`) sobre One UI 8 (SDK 36), `A17_ON_A16` ficava `0`. Como consequência direta:
     - `guest_props.sh` **não** atualizava `ro.build.version.sdk=37` (mantinha `36` do host One UI 8) e **não** isolava `config.disable_cameraservice=true`;
     - `guest_prepare.sh` **não** montava os payloads extras do Android 17 (`os.statsd`, `media`, `media.swcodec`, `resolv`, `ipsec`, `uwb`, `devicelock`, `scheduling`, `neuralnetworks`, `tzdata`, `uprobestats`), **não** aplicava `tethering_connectivity_native_a17.so` (`AConnectivityNative_getNetworkBlockedReason`), **não** criava os mapas BPF (`map_netd_loopback_access_ringbuf`, `map_netd_tcp_metrics_ringbuf`, `prog_netd_sockops_prog`, `map_netd_l4s_accecn_enabled_map`) e **não** remapeava domínios `<tipo>_36` em `plat_seapp_contexts`.
   - `OplusCamera` não era ocultado quando `Aperture` e `SAMCAM` estavam ausentes — em A17-on-A16 com câmera desativada (`config.disable_cameraservice=true`), tocar ou disparar intents da câmera causaria crash-loop por ausência do SDK `com.oplus.ocs.camera` e HAL Oplus.

3. **Pipeline de Build de Overlays ([`scripts/make-overlays.sh`](file:///home/antigravity/Jacquesdemol/OneOS/scripts/make-overlays.sh#L506-L520), [`.github/workflows/build-overlays.yml`](file:///home/antigravity/Jacquesdemol/OneOS/.github/workflows/build-overlays.yml#L256-L275)):**
   - `make-overlays.sh` aplicava `a16_adbd_wifi_legacy.py` e `a16_lmkd_procprio.py` quando `ONEOS_A16_HOST=1`, mas **não** executava `a16_connectivity_compat.py`, `a16_call_listener_stub.py`, `a16_boot_phase_attribution.py`, nem extraía `A16_EXTRA_PAYLOADS` ou `tethering_connectivity_native_a17.so`.
   - `a16_boot_phase_attribution.py` aceitava apenas o formato fixo `.line 331` do Infinity-X AOSP quando não havia `ISRB_BOOT` (One UI), o que falharia ao encontrar outro `.line`/registrador na ColorOS 17.
   - `build-overlays.yml` não expunha flags para acionar `ONEOS_A16_HOST=1` / `ONEOS_COLOROS_MVP=1`.

---

### 1.2 Anatomia da ColorOS 17 (`OneOS_ColorOS17_FindX9Ultra_IN_1105.img`)

Na arquitetura do OneOS (GSI via MysticGSI `--type=coloros --no-debloat`), o kernel e o `init` continuam sendo os da Samsung One UI no host. Portanto **não existe montagem dinâmica de `super`/`fstab` para sub-partições Oplus no host**: todas as partições extras já vêm consolidadas como diretórios na raiz do `system.raw` (`ext4` somente leitura):

| Diretório no `system.raw` | Papel na ColorOS 17 | Tratamento no OneOS (MVP / Container) |
| --- | --- | --- |
| `/my_product` | APKs/priv-apps (`GmsCore` stub, `Phonesky`, `OplusCamera`), permissões XML, `cust/*/overlay`, `oplus_vrr_config.json`, toques hápticos (`output166HZ`) | Lido por `guest_prepare.sh` (`oneos-my-product-features.xml`, `oplus_default_grants.py`); `my_product/cust/*/overlay` é coberto por `tmpfs ro` (evita abort de `fd_utils` no `zygote`); `OplusCamera` e bloat IA ocultados no MVP. |
| `/my_stock` | Apps ColorOS (`KeKeThemeSpace`, `KeKeMarket`, `OPSynergy`, `StdSP`, `Calculator2`, etc.) e `com.oplus.oplus-feature.xml` | `KeKeThemeSpace_patched.apk` montado sobre o original e desbloqueado em `app_v2.xml`; `KeKeMarket`, `StdSP`, `OPSynergy` isolados no MVP; `com.oplus.features_config.xml` mesclado. |
| `/my_region` | Props regionais (`ro.oplus.pipeline.region`) e overlays de operadora/região | `build.prop` raspado por `guest_props.sh`; flags de região aplicadas sem depender de `init` da Oppo. |
| `/my_heytap` | Ecossistema HeyTap (nuvem, mercado, serviços de conta/telemetria) | `my_heytap/app` e `priv-app` específicos (HeyTap/FinShell) neutralizados via `tmpfs ro` no MVP. |
| `/my_bigball`, `/my_carrier`, `/my_company`, `/my_engineering`, `/my_manifest` | Customizações regionais/operadora, `build.prop`, manifestos | `build.prop` raspados por `guest_props.sh` (`PERSIST` de backup `my_carrier`/`company` zerados na sessão para evitar scan COTA falso). |
| **Proteção de retorno** | Regra `host_part_mounts` em [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L33-L36) | Verifica antes/depois que nenhum `my_[a-z_]+` vazou no namespace de montagem do host One UI. |

**Por que não existe `CUST_LEVEL_LIST` no container?** Porque o `first_stage_init`/Oplus init não roda; [`oplus_default_grants.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/oplus_default_grants.py) corrige isso injetando `["/my_product/etc/permissions", "/my_stock/etc/permissions"]` em `OplusRuntimePermGrantPolicyManager` quando `/data/oneos_oplus_grants` existe.

---

### 1.3 Pontos de Atrito no Boot e Runtime (Host `SM-S908E` / One UI 8)

1. **Daemons e Serviços Nativos Ausentes (`init` / HALs Oplus):**
   - `horae` / `HoraeService` (motor térmico Oppo): falha contínua ao conectar ao HAL; logs silenciados em `oneos_switch.sh`.
   - `midasd`, `oplus_kevent`, `OplusKevent`: daemons/nodes de kernel Oppo inexistentes no kernel 5.10 da Samsung; silenciados no log e sem dependência bloqueante quando `oplus_wait_for_service.py` converte `waitForService` em `checkService`.
   - `hans` (`HansManager` / `OplusHansManager` — freezer Oplus): freezer pode suspender `dex2oat` em namespaces separados (`return_to_oneui.sh` já descongela cgroups); logs silenciados no MVP.
   - `cotad` e `oplus_defrag`: serviços AIDL do `system_ext/bin/` que o `init` da Samsung ignora; iniciados diretamente por `guest_start.sh` L2036-L2040.
   - `zygote_ocomp` + `dumpenvironment` + `gettpinfo` + QSPM (`GameGpuControlPanel`): já neutralizados por [`oplus_boot_hangs.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/oplus_boot_hangs.py) e `persist.sys.oplus.aotcrash_controller_enabled=false`.
2. **Incompatibilidade ABI Android 17 Guest -> Android 16 Host (One UI 8):**
   - **Tethering & Connectivity (`libandroid.so` <-> APEX One UI 8):** `SystemServer` e `ActivityThread` esperam `ConnectivitySettingsManager.{get,set}L4sDeveloperOption`, `NetworkTemplate.Builder()`, `NetworkStatsManager.querySummary(..., int)`, `QosFilter.matches*Prefix`, `ConnectivityManager.onEarlyInit()`, `ConnectivityCallListenerService` e o símbolo nativo `AConnectivityNative_getNetworkBlockedReason`. Resolvidos por `a16_connectivity_compat.py`, `a16_call_listener_stub.py`, `tethering_connectivity_native_a17.so` e mapas BPF via `oneos_bpf_ringbuf`.
   - **NearbyService / BLE no Boot Phase 1000:** módulo BT A17 rejeita chamada do sistema sem attribution tag -> `system_server` morria. Resolvido por [`a16_boot_phase_attribution.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/a16_boot_phase_attribution.py).
   - **Loops de CPU e Aquecimento no S22 Ultra (P0 já corrigidos e reaproveitados):**
     - `adbd_auth` pacote `W0/W1` -> loop de 200x/s (`a16_adbd_wifi_legacy.py`);
     - `lmkd` `LMK_PROCPRIO`/`LMK_PROCS_PRIO` de 5 ints vs 4 ints no host A16 (`a16_lmkd_procprio.py`);
     - Fingerprint `virtual` AIDL (`guest_fp_no_virtualhal.py`) + hotword em SW (`guest_no_sw_hotword.py`) + teto térmico `siop_level` + `battery/temp` em `oneos_switch.sh`.
3. **CPU sem SVE2/SME (`SM8450` Snapdragon 8 Gen 1):**
   - Conforme `Images.FIND_X9U_IN_1105`, a base ColorOS 17 não exige SVE2/SME no `linker64`, mas bibliotecas de IA em `oplus_odm_ai.tar` / `StdSP` / `OplusAON` usam instruções SVE2/SME (ou NPU QNN da X9U), causando `SIGILL` ou crash em segundo plano. **Decisão MVP:** omitir `oplus_odm_ai.tar` e isolar esses apps.
4. **SELinux (`seapp_contexts`):**
   - Políticas CIL da Samsung não possuem domínios `oplus_*` nem domínios `<tipo>_36` do Android 17 (`plat_seapp_contexts`). Sem filtragem/mapeamento, o `zygote` aborta com `EINVAL` em `selinux_android_setcontext`.
5. **SurfaceFlinger & Composer (`HIDL` no `SM-S908E`):**
   - `surfaceflinger_patched` ignora `IQtiComposer3Client` e cai no fallback padrão `IComposerClient` (`oneos_hwc`); no MVP, `guest_props.sh` também desativa `UniRender compose-uni` mesmo em chips QTI quando `coloros_mvp` está ativo, mantendo renderização simples.

---

### 1.4 Reaproveitamento Direto de Patches (One UI 9.5 & Infinity-X -> ColorOS 17)

| Camada | Patches já existentes reutilizados | Adaptação adicionada neste MVP |
| --- | --- | --- |
| **ABI Storage / Installd / OEMNetd / Vold** | `guest_own_vold.py` (`--oplus` em `OplusStorageManagerFeature`), `guest_installd_abi.py` (runtime `OneOSInstalldCodes` compatível com One UI 8.0/8.5/9.0/9.5), `guest_storage_bridge.py`, `guest_power_guards.py` | Aplicado via `make-overlays.sh` normalmente para `oplus-services.jar` e `services.jar`. |
| **Estabilidade A17-on-A16 & Térmica** | `a16_adbd_wifi_legacy.py`, `a16_lmkd_procprio.py`, `a16_connectivity_compat.py`, `a16_call_listener_stub.py`, `guest_fp_no_virtualhal.py`, `guest_no_sw_hotword.py`, `siop_level` (`oneos_switch.sh`) | `a16_boot_phase_attribution.py` generalizado para `SystemServiceManager.smali` da ColorOS 17; `make-overlays.sh` + `build-overlays.yml` automatizados para `ONEOS_A16_HOST=1`. |
| **Runtime Container (`guest_prepare.sh`, `guest_props.sh`)** | `A17_ON_A16` APEXs extras + `tethering_connectivity_native_a17.so` + `oneos_bpf_ringbuf` + `plat_seapp_contexts` `_36` + `guest_google.sh` + `SurfaceFlinger` fallback | Adicionado `COLOROS_A16_IMAGE` + `COLOROS_MVP` (SDK 37 props, oculta props `oneui`/`sep`/`sem*`, amplia `seapp_contexts` para `my_*/etc/selinux`, oculta `OplusCamera` + bloat AI/HeyTap/OLC, silencia tags de daemons Oplus). |

---

## 2. Arquitetura do MVP Implementado

```mermaid
flowchart TD
    CI[".github/workflows/build-overlays.yml (a16_host=true, coloros_mvp=true)"] --> MO["scripts/make-overlays.sh"]
    MO --> PKG["packages/coloros17-a16 (services/framework/telephony patched + 13 A17 payloads + connectivity_native_a17.so)"]
    GP["switcher/assets/guest_prepare.sh"] -->|"Detecta COLOROS_A16_IMAGE=1 -> A17_ON_A16=1 + COLOROS_MVP=1"| APEX["Monta payloads A17 + tethering_native_a17 + BPF maps"]
    GP -->|"Filtra plat + system_ext + product + my_*/etc/selinux seapp_contexts"| SEL["Zygote SELinux seguro (sem EINVAL)"]
    GP -->|"Oculta OplusCamera + StdSP/OplusAON/DeviceHub/KeKeMarket/Olc/CrashBox"| ISOL["Zero crash-loops IA/HeyTap/Camera, sem ODM AI"]
    GPR["switcher/assets/guest_props.sh"] -->|"SDK 37 + oculta OneUI/SEP + config.disable_cameraservice=true + UniRender off"| PROP["resetprop reversível em $OVR"]
    SW["switcher/assets/oneos_switch.sh"] -->|"log.tag.* SILENT (horae, midasd, OplusKevent, hans, CrashBox) + siop_level"| STAB["Boot estável <= 42°C"]
```

---

## 3. Overlays Gerados & Desbloqueio MVP no Snapdragon (Concluído)

> [!NOTE]
> Os overlays **`coloros17-a16`** foram gerados diretamente a partir da imagem `OneOS_ColorOS17_FindX9Ultra_IN_1105.img` (`ONEOS_A16_HOST=1 ONEOS_COLOROS_MVP=1 ONEOS_NO_CAMERA_ABI=1 ONEOS_NO_CAMERA_NATIVE=1`), validados com `check-dex.py` e `check-oneos-refs.py` (0 referências ausentes), e deduplicados com [`remote.txt`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/packages/remote.txt) / [`sizes.txt`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/packages/sizes.txt) (20 artefatos novos em [`packages/coloros17-a16/`](file:///home/antigravity/Jacquesdemol/OneOS/packages/coloros17-a16/) + 29 reutilizados remotamente).

- **Aparelhos Snapdragon One UI 8 desbloqueados:** `s-ultra-8450` (`SM-S908E`, Galaxy S22 Ultra), `s-ultra-8450-jp`, `s-8450`, `s-plus-8450`, `s-fe-8450`, `e55` e `m55s` via [`Profiles.withOneUi95OnA16`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/Profiles.kt#L1480-L1496) + [`PackageSets.COLOROS17_A16`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/PackageSets.kt#L1117-L1140) + [`Experimental.a17OnA16Pair`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/Experimental.kt#L33-L40) + [`oneos_root.sh`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/app/src/full/assets/root/oneos_root.sh#L812-L824).
- Perfis Exynos (como `a56`) mantêm bloqueio explícito (`R_ANDROID_DIFFERS`) e aparelhos Snapdragon já em One UI 9 continuam usando `x9u-in-1105-sultra` normalmente.

