# UPSTREAM_SYNC_REPORT — Retorno Limpo & Rápido + Sync Seletivo Upstream

**Repositório:** `Jacquesdemol/OneOS` (`main` em `9e28588`)  
**Upstream auditado:** `fahadalijaved/OneOS` (`upstream/main` em `ab15e7e`, releases `0.5.47` a `0.5.56` — commits `ce7c691..ab15e7e`)  
**Base arquitetural:** [STUDY_GUEST_FAST_RESWITCH.md](file:///home/antigravity/Jacquesdemol/OneOS/STUDY_GUEST_FAST_RESWITCH.md) e PRD `PRD_CLEAN_RETURN_AND_UPSTREAM_SYNC.md`.

---

## 1. Resumo Executivo

1. **Frente 1 (Retorno Limpo, Rápido e Sem Resíduos em Segundo Plano + Reentrada *Warm-Stage*):**
   - Eliminado o daemon contínuo residual pós-retorno (`oneos_wdog_feeder.sh`, que despertava a cada 2s em segundo plano após voltar à One UI), encerrando-o logo após a estabilização da One UI (`Gate C`), além de eliminar os watchers background pós-retorno (`store_watch.log` de 180s+120s e tail de `logcat` por 600s) em retornos limpos (`ONEOS_RETURN_DEBUG_WATCHERS:-0`).
   - Drenagem determinística de `loop` devices após `umount -l` (retry sincronizado de até 5s, `25 x 200ms`) e desanexação explícita do loop de `oneos_frp.img` (`guest_frp_loop`), mantendo coerência com `oneos_root.sh` (`raw_attached()` verificando `"$STAGE/"`).
   - Redução de ~20s na latência total de retorno in-place via polling rápido de compositor HIDL (`0.2s`), audio HAL (`0.1s`) e soak pós-unlock configurável (`ONEOS_RETURN_SOAK:-10`).
   - Adicionado *Warm-Stage* para reentrada rápida no mesmo boot da One UI sem congelamento de namespaces: cache `stat` em `files.stat.boot` (evita re-hash SHA-256 de payloads extensos), `warm.stat` em `guest_google.sh`, reutilização de `warm_cache/ld.config.guest.txt` e `oneos_warm_classpath`, restauração antecipada de overlays via `ovl_early.sh` + `ovl_same`/`ovl_save` (com restart único via `SUIR`) e recuperação com retry para `persist_session.active` (`restore-persist`) + reciclagem ampliada de slots `<92B` via `props.pre_guest`.
2. **Frente 2 (Sync Seletivo Upstream com Foco em ColorOS 17 / A17-on-A16):**
   - Auditados todos os commits de `0.5.47` a `0.5.56` (`ce7c691..ab15e7e`).
   - Importadas e adaptadas todas as correções críticas de boot/estabilidade do **ColorOS 17 no One UI 8 (`x9u-in-1105-a16` -> `coloros17-a16`)** sem sobrescrever as customizações e catálogos do fork (`coloros17-a16`, `infinityx-a16`, `oneui95-a16`, workflows e patches próprios).

---

## 2. Frente 1 — Retorno Limpo, Rápido e *Warm-Stage* Re-entry

| Área | Arquivo(s) | Mudança Implementada | Efeito no Retorno / Reentrada |
| :--- | :--- | :--- | :--- |
| **Encerramento do Watchdog Feeder** | `switcher/assets/guest_prepare.sh`, `switcher/assets/return_to_oneui.sh` | Salva PID em `$STAGE/wdog_feeder.pid` na subida; em `return_to_oneui.sh`, após `Gate C` confirmar `system_server` + `zygote` ativos na One UI, envia `kill` para `wdog_feeder.pid` + `pkill -f "oneos_wdog_feeder.sh"` e remove o arquivo de PID. | Zero daemons em loop de 2s consumindo CPU/bateria após voltar à One UI. |
| **Supressão de Watchers Pós-Retorno** | `switcher/assets/return_to_oneui.sh` | Em retornos sem avisos (`RETURN_WARN=0` em `say()`) e sem `ONEOS_RETURN_DEBUG_WATCHERS=1`, não agenda `sleep 180` + `grep` 120s (`store_watch.log`) nem deixa `logcat` rodando 600s em background; encerra imediatamente o processo `logcat` da sessão mantendo `boot.log*` intactos no disco para coleta. | Zero I/O e zero processos residuais após retorno limpo à One UI. |
| **Drenagem Determinística de Loops e Mounts** | `switcher/assets/return_to_oneui.sh`, `switcher/assets/guest_props.sh`, `app-android/app/src/full/assets/root/oneos_root.sh` | Verificação de `/proc/1/mountinfo` e `/proc/[0-9]*/mountinfo` para zero resíduos de `$S/`; loop de retry em até `25 x 200ms` aguardando `delayed_mntput` do kernel após `umount -l` até `remaining=0` em `/sys/block/loop*/loop/backing_file`; registro de `guest_frp_loop` e detach explícito em `guest_props.sh remove`; `raw_attached()` em `oneos_root.sh` alinhado para `$STAGE/`. | Evita falso bloqueio ou `loop` preso após desmontagem lazy em retornos rápidos. |
| **Aceleração de Retorno (HALs & Gate C)** | `switcher/assets/return_to_oneui.sh` | Poll do compositor HIDL alterado de `sleep 1` + `0.5s` para `sleep 0.2` + `0.2s` (até 10s); espera de parada dos `host_audio_hal_svcs` via poll de `init.svc.$s` a cada `0.1s` (até 2s) em vez de `sleep 1` fixo; soak de estabilidade pós-unlock em `Gate C` configurável via `ONEOS_RETURN_SOAK` (padrão `10`s em vez de `30`s, mantendo failsafe e `RescueParty`). | Economia de ~21–22s por retorno in-place mantendo todas as barreiras dos Gates A/B/C. |
| **Persist Recovery + Property Slots** | `switcher/assets/guest_props.sh`, `switcher/assets/oneos_switch.sh` | `restore-persist` agora executa até 2 passes extras de retry (`sleep 0.1`) e valida estado final em `getprop` antes de manter `persist_session.active`; `oneos_switch.sh` grava `$STAGE/props.pre_guest` e `guest_props.sh remove` recicla por *blanking* (`resetprop -n ""`) propriedades runtime `<92B` exclusivas de namespaces convidados (`ro.oneos.*`, `ro.oplus.*`, `sys.oplus.*`, `ro.miui.*`, etc.). | Mitiga falhas transitórias de persist-restore sem perder `fail-closed` e evita esgotamento da área `system_prop` em múltiplos switches no mesmo boot. |
| **Warm-Stage (Reentrada Rápida)** | `switcher/assets/oneos_switch.sh`, `switcher/assets/guest_prepare.sh`, `switcher/assets/guest_google.sh`, `switcher/assets/guest_start.sh` | Cache de verificação no mesmo boot via `warm_cache/files.stat.boot` (preserva `root_only`, `! -L` e `dev:inode:size:mtime`, com fallback automático para `sha256sum`); cache `warm.stat` em `guest_google.sh verify()`; cache `warm_cache/ld.config.guest.txt` em `guest_prepare.sh`; reuso de `/data/oneos_warm_classpath` em `guest_start.sh`; restauração antecipada via `ovl_early.sh` + `ovl_same`/`ovl_save` antes do SystemUI subir. | Reduz drasticamente CPU/I/O e tempo de pré-boot e pós-boot em reentradas no mesmo boot da One UI. |

---

## 3. Frente 2 — Auditoria e Importação Seletiva do Upstream (`0.5.47`..`0.5.56`)

### 3.1 Correções Específicas de ColorOS 17 e A17-on-A16

| Recurso Upstream (Commit / Versão) | Ação | Descrição e Motivação para ColorOS 17 / S22 / Exynos / QTI |
| :--- | :--- | :--- |
| `useNetstatsPerQueryFlags` (`NSPQ`), `StatsPullAtomService` direto `(0,1)` e `query3` `setPollOnOpen(false)` (`0.5.51`, `0.5.56` — `5d0cddf`, `ab15e7e`) | **Adaptado** em `switcher/patches/a16_connectivity_compat.py` e `scripts/make-overlays.sh` | Em ColorOS 17 sobre One UI 8, ativar o Wi-Fi fazia `NetworkStatsManager` emitir `NETWORK_STATS_UPDATED` em loop (4–95 polls/s) até matar `system_server`. Mantido o alocador `_alloc_builder_scratch` do fork, deduplicação de lambda inline (Infinity-X) e flag `ONEOS_A16CC_ABSENT_OK=1` ativado automaticamente para imagens com `oplus-services.jar`. |
| `ConnectivityServiceInitializer` Attribution Tag Exynos (`0.5.54` `889273e`) | **Adaptado** em `switcher/patches/a16_boot_phase_attribution.py` | Em ColorOS 17 Exynos (boot phase 1000), `NearbyService` dispara `IllegalArgumentException: "System generic caller must set the Attribution tag"`, matando `system_server` ~60s após o boot. `OneOSBootPhaseGuard.ignorable(Throwable)` agora reconhece tanto `"Missing attribution tag for system component"` quanto `"System generic caller must set the Attribution tag"`, dispensando script separado. |
| Pular `cmd role remove-role-holder ASSISTANT` no ColorOS (`0.5.53` `6eae2f5`) | **Importado** em `switcher/assets/guest_start.sh` | Remover o holder de `ASSISTANT` no ColorOS disparava NPE em `AssistantRoleBehavior` no `RoleControllerService`, matando `system_server` ~70s após o boot. Mantido o guard `[ -e /system/framework/oplus-services.jar ] \|\|` junto com `s5e9925`/`kalama|SM8550` e `mtk_load_sound_model`. |
| `OneOSCfmsStub` para `vendor.oplus.hardware.performance.IPerformance/default` (`0.5.49` `6ce07ee`) | **Importado** (`OneOSCfmsStub.java`, `OneOSEdmStub.dex` recompilado, `oneos_switch.sh`) | Evita bloqueios de 2x5s nos codecs/audioserver do ColorOS esperando o serviço de performance OPPO a cada som de notificação ou alarme. |
| `rechal()` em `audio_keeper` e `host_audio_hal_svcs` em `guest_softreboot.sh` (`0.5.56` `ab15e7e`) | **Importado** em `switcher/assets/guest_start.sh`, `switcher/assets/guest_prepare.sh` | Evita perda silenciosa de saída no alto-falante em sessões ColorOS após reinicialização de `audioserver` ou soft reboot. |
| Ocultar `OplusCamera` com `A17_ON_A16=1` (`0.5.51` `5d0cddf`) | **Adaptado** em `switcher/assets/guest_prepare.sh` | Oculta `OplusCamera` sempre que `A17_ON_A16=1` (evita crashes do app OPPO contra códigos A16), preservando `NTCamera`/Aperture quando `A16_CAMERA=1` no Infinity-X. |
| Scaling de ícone biométrico OPPO via `UGW` + `ro.oneos.fp_wave=1` (`0.5.50`, `0.5.52`, `0.5.56`) | **Importado** em `switcher/assets/guest_props.sh` | Calcula posição e tamanho do ícone de impressão digital na resolução em que o *guest* roda (`UGW`, painel completo em QHD+ Snapdragon, largura One UI em Exynos). |
| Bloqueio em segundo plano da loja HeyTap `com.heytap.mall` (`0.5.51` `5d0cddf`) | **Importado** em `switcher/assets/oneos_switch.sh` | Encerra `com.heytap.mall` após sair de primeiro plano (`topResumedActivity`), evitando consumo contínuo de 1–2 cores em sessões ColorOS. |

### 3.2 Outras Importações, Adaptações e Descartes (`0.5.47`..`0.5.56`)

| Item / Commit Upstream | Classificação | Resumo Técnico |
| :--- | :--- | :--- |
| `switcher/native/oneos_bpf_ringbuf.c` (`sys_bpf_create` + `raise_memlock` — `0.5.47`, `0.5.49`) + binário `oneos_bpf_ringbuf` | **Adaptado** | Mesclado `sys_bpf_create` (retry `prctl("bpfloader")`) e `raise_memlock()` preservando o `pin_bpf_object` / `/proc/thread-self/attr/fscreate` e `gid = 3007` do fork (Linux 5.10 bpffs). |
| `guest_prepare.sh`: `/system/bin/runcon u:r:bpfloader:s0` + `exit 3` em `EPERM` (`0.5.47`) | **Importado** | Evita loop de bootchecker/resgate se o kernel negar `BPF_PROG_LOAD`. |
| `switcher/native/oneos_btaudio.cpp` + binário `oneos_btaudio` (`0.5.56`) | **Importado** | Logging de tipo de sessão BT em `streamStarted`/`streamSuspended`. |
| `switcher/patches/guest_power_guards.py` (`OPTIONAL_ENTRY_POINTS`), `guest_no_biometric_remove.py` (`face/sense`), `guest_blur_no_thermal.py` | **Importado** | Suporte a LineageOS/Evolution X (`rebootCustom`, `shutdownInner`, `beginShutdownSequence`), exclusão de ParanoidSense face HAL e fallback limpo sem `mDisabledByThermal`. |
| `switcher/patches/cci_oneui95_read_fix.py`, `a16_camera_result_extras.py` | **Importado** | Helpers adicionais do upstream sincronizados (mantendo `patch_capture_result_extras` nativo em `a16_camera.py`). |
| `guest_props.sh`: AAC offload Exynos, `ro.product.model.bbk` vivo, `host_install_orientation`, `tab-s9-fe-5g`/`tab-*`, fallback de áudio (`ringtone`/`notification_sound`/`alarm_alert`) | **Importado** | Corrige A2DP silencioso com AAC em Exynos, zoom da câmera vivo, orientação em tablets e toques padrão no OriginOS. |
| `guest_start.sh`: `/sys/class/power_supply/battery/lcd` (`0.5.56`), SUW US activation flow recovery (`0.5.48`), `tab-*`/`SM-X516` | **Importado** | Carregamento rápido em screen-off para guests não-OneUI e recuperação do Setup Wizard US em One UI 9.5. |
| `guest_prepare.sh`: `net_fix.sh` `nf_sum` md5 cache (`0.5.56`), `app_storage_loop` 30m (`0.5.56`), `appdata` relabel de categorias (`0.5.51`), remoção de Smart Switch (`0.5.56`) | **Importado** | Reduz uso de CPU em segundo plano e corrige EACCES de dados restaurados via Bring apps. |
| `oneos_switch.sh`: `ovl_early.sh` + `ovl_same`/`ovl_save` + restart único `SUIR` (`0.5.56`), `net_watch` 60s backoff (`0.5.56`), `ONEOS_FULL_LOGS` desliga `diag_series` + corte em 600s (`0.5.51`), `asleep:shutdown` (`0.5.51`), `renderIntent` `map unknown` fallback (`0.5.56`), `camdex` `# 3`, `local_hbm` keeper estado `2`, Bixby disable `SM8450` | **Importado** | Estabilidade de display/wallpaper, menor aquecimento/logd e coleta mais enxuta. |
| `return_to_oneui.sh`: `sys.shutdown.requested` put_back+failsafe, `local_hbm` `1\|2 -> 0`, `battery/lcd -> 1` (`0.5.56`) | **Importado** | Evita reboot inesperado 1s após retorno in-place e limpa spot óptico travado aceso. |
| `app-android`: `StageStatus.RUNTIME` (`bring_watch.sh`, `guest_panel_fit.sh`), `ReturnOutcomes.currentBootReason`, `asleep:shutdown`, nota `ONEOS_FULL_LOGS=0`, `oneos_root.sh` limpeza `.aside` (`0.5.53`) | **Importado** | Elimina falso aviso "Update" após retornos, classifica corretamente boot reason prévio e limpa cache `.aside`. |
| `scripts/test-guest-power-request.py` | **Importado + Fix local** | Trazidos novos testes de `asleep:shutdown`; ajustada checagem `endswith(...)` na linha 130 para compatibilidade com dias de 1 dígito em `date`. |
| **Itens Descartados / Preservados do Fork** | **Descartado / Preservado** | Descartados: perfil `evox17-garnet`, asset binário `oneos_devpics.tar` (2 MB), `SystemUI_glyph.apk`, overlays específicos EvoX/OneOSPixelCorners/DefaultRefresh, locks de assinatura/OTA upstream e remoção de `oneos_storaged` / `capture_guest_crash.sh` / `gpu_cap`/`siop_level` / `Infinity-X` (`infinityx-a16`) / `coloros17-a16` / `oneui95-a16`. Preservação explícita de `ONEOS_MERGE_UP:-0` (não reativado por padrão). |

---

## 4. Validação Executada

As verificações abaixo foram executadas sobre o estado final dos arquivos modificados no repositório:

- `python3 scripts/check-shell.py` → **PASS** (`embedded scripts checked: 43`, todos válidos em `dash` e `busybox`).
- `python3 scripts/check-oneos-refs.py /opt/android-sdk/build-tools/35.0.0/dexdump` → **PASS** (exit 0).
- `sh switcher/patches/build_edm_stub.sh` → **PASS** (`built switcher/assets/OneOSEdmStub.dex (43932 bytes)`).
- `clang -fsyntax-only -Wall -Wextra switcher/native/oneos_bpf_ringbuf.c` → **PASS** (exit 0; obs.: `oneos_btaudio.cpp` requer headers NDK `android/binder_ibinder.h`, não instalados nesta VM e compilados pelo CI).
- `sh -n switcher/assets/*.sh app-android/app/src/full/assets/root/oneos_root.sh scripts/make-overlays.sh` → **PASS** (exit 0).
- `python3 scripts/test-boot-fixes.py` → **PASS** (`ALL 12 BOOT FIX TESTS PASSED`).
- `python3 scripts/test-guest-power-request.py` → **PASS** (`Ran 9 tests ... OK`).
- `python3 scripts/test-persist-restore-plan.py` → **PASS** (`Ran 5 tests ... OK`).
- `python3 scripts/test-launch-switch-verdict.py` → **PASS** (`Ran 18 tests ... OK`).
- `python3 scripts/test-host-lock-guard.py` → **PASS** (`Ran 4 tests ... OK`).
- `python3 scripts/test-clean-return.py` → **PASS** (`Ran 4 tests ... OK`).

**Limitações conhecidas do ambiente (VM):**
- `./gradlew :core:model:test :core:root:test` / build APK e `switcher/native/build.sh` completo (NDK): requerem token GitHub Packages (`GPR_TOKEN`) / Android NDK `27.2.12479018` disponíveis no workflow CI `.github/workflows/android.yml`.
- Scripts legados pré-existentes no upstream/fork (`scripts/test-host-apex-bind.py`: 3 falhas por `grep -aq oneos-guest-apexes`; `scripts/test-oplus-aod-feature.py`: 13 falhas por linhas extras `ColorOS refresh-rate menu` / `ColorOS wallpaper AOD`) falhavam por desalinhamento prévio entre esses testes antigos e features anteriores do repositório e não fazem parte dos checks do CI.
