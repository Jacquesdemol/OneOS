# Backlog e Próximos Passos: ColorOS 17 no OneOS (`TODO_COLOROS17.md`)

Este documento lista tudo o que foi **isolado, desativado ou adiado** no MVP da **ColorOS 17** (especialmente no cenário `A17-on-A16` / `SM-S908E`, One UI 8 SDK 36) e o caminho técnico recomendado para reativação gradual após o primeiro boot estável na Tela Inicial.

---

## 1. Itens Desativados / Isolados no MVP

### 1.1 Câmera ColorOS (`OplusCamera` / `samcam.tar` / `framework_patched_oneui8.jar`)
- **Estado no MVP:** `config.disable_cameraservice=true` via [`guest_props.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_props.sh#L1995-L2010), `ONEOS_A16_CAMERA=0` por padrão para `COLOROS_A16_IMAGE=1`, e diretório `OplusCamera` ocultado via `tmpfs ro` em [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L9447-L9454). `make-overlays.sh` também recebe `ONEOS_NO_CAMERA_ABI=1` / `ONEOS_NO_CAMERA_NATIVE=1` no modo `coloros_mvp`.
- **Motivo:** `com.oplus.camera` exige o SDK proprietário `com.oplus.ocs.camera` e configurações `/odm/etc/camera` do Find X9 Ultra (dando crash em `CameraAdapterUtils`), e os códigos Binder AIDL de câmera da ColorOS 17 divergem do `cameraserver` da One UI 8 (`SM-S908E`).
- **Caminho técnico pós-MVP:**
  1. **Via Camera2 / GCam (Menor risco):** aplicar [`a16_camera.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/a16_camera.py) + [`host_camera_oneui8.txt`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/host_camera_oneui8.txt) + [`camera_aux_id_filter.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/camera_aux_id_filter.py) + [`samsung_highspeed_surfaces.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/samsung_highspeed_surfaces.py) para gerar `framework_patched_oneui8.jar` e `libcamera_client_patched.so` para a ColorOS 17 (como já validado na `infinityx-a16`) e habilitar lanterna + apps Camera2/GCam mantendo `OplusCamera` oculto.
  2. **Via Samsung Camera (`samcam.tar`):** compilar [`scripts/samsung-camera/build.sh`](file:///home/antigravity/Jacquesdemol/OneOS/scripts/samsung-camera/build.sh) apontando para `OneOS_ColorOS17_FindX9Ultra_IN_1105.img` e testar em etapa posterior caso Camera2/GCam não atenda zoom 10x/vídeo.

### 1.2 IA Proprietária Oppo (`oplus_odm_ai.tar`, `StdSP`, `OplusAON`, `AONService`)
- **Estado no MVP:** Overlay `oplus_odm_ai.tar` sobre `/odm` é ignorado em [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L424-L438) (`ONEOS_GUEST_ODM_AI=1` restaura), e os diretórios `StdSP`, `OplusAON` e `AONService` são ocultados via `tmpfs ro`.
- **Motivo:** As bibliotecas LiteRT/QNN/AI (`libaiboost.so` e delegates) da ColorOS 17 usam instruções ARMv9 (`sve2`/`sme` conforme `Images.FIND_X9U_IN_1105`) ou hardware NPU da Find X9 Ultra ausentes no Snapdragon 8 Gen 1 (`SM8450`), gerando `SIGILL`, crashes silenciosos em background e consumo de RAM/bateria.
- **Caminho técnico pós-MVP:** Avaliar seletivamente no log quais recursos de UI funcionam apenas com `StdSP` em CPU (sem `oplus_odm_ai.tar`) e mapear bibliotecas que disparam `SIGILL` no `SM8450`.

### 1.3 Ecossistema HeyTap, Conectividade Cross-Device e Telemetria (`KeKeMarket`, `DeviceHub`, `OPSynergy`, `Olc`, `CrashBox`)
- **Estado no MVP:** Ocultados via `tmpfs ro` em [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L9473-L9487) quando `COLOROS_MVP=1` (`ONEOS_COLOROS_MVP_KEEP_BLOAT=1` desativa o filtro):
  - `KeKeMarket`, `KeKePay`, `FinShellPay`, `GlobalSearch` (lojas/pagamentos/busca HeyTap com wakelocks e push em segundo plano);
  - `DeviceHub`, `VDCService`, `OPSynergy` (PC Connect / cross-device que dependem de daemons e portas proprietárias);
  - `Olc` (`com.oplus.olc`) e `CrashBox` (coleta contínua de dumps e telemetria Oplus).
- **Caminho técnico pós-MVP:** Se algum app essencial (ex.: Galeria ou Arquivos) exigir `KeKeThemeSpace` ou provedor específico, manter apenas os essenciais (note: `KeKeThemeSpace_patched.apk` e `UXDesign` permanecem ativos no MVP!).

### 1.4 Efeitos Proprietários de Display & Composer (`UniRender compose-uni`, AOD Panorâmico, LTPO avançado)
- **Estado no MVP:** `ro.oplus.sys.unirender.composeuni.enable=false` e `persist.sys.unirender.composeuni.enable=false` forçados em [`guest_props.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_props.sh#L1702) quando `$STAGE/coloros_mvp` existe (mesmo em Qualcomm QTI); `surfaceflinger_patched` já pula `IQtiComposer3Client` e faz fallback para `IComposerClient.executeCommands`.
- **Caminho técnico pós-MVP:** Após confirmar estabilidade visual e térmica na `SM-S908E`, testar `ONEOS_GUEST_UNIRENDER=1` + `ColorPanoramicSystemUI.apk` (do conjunto `x9u-in-1105-sultra`) e ajustar `oplus_vrr_config.json` / refresh rate 120 Hz para o painel do S22 Ultra.

### 1.5 Daemons Oplus Nativos sem Equivalente no Kernel/Vendor Samsung (`horae`, `midasd`, `oplus_kevent`, `hans`)
- **Estado no MVP:** Tags de log silenciadas via `log.tag.<tag> SILENT` em [`oneos_switch.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/oneos_switch.sh#L1443-L1447) para evitar saturação do `logd` e contenção de CPU; chamadas `waitForService` convertidas em `checkService` por [`oplus_wait_for_service.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/oplus_wait_for_service.py); `zygote_ocomp` desativado (`persist.sys.oplus.aotcrash_controller_enabled=false`).
- **Caminho técnico pós-MVP:** Se algum serviço de sistema na ColorOS 17 travar esperando Binder específico de `horae`/`hans`/`midasd`, inspecionar via `oneos-logs` (`logcat` + `dropbox`) e adicionar guard pontual em `oplus-services_patched.jar`.

---

## 2. Itens Dependentes da Fase Pós-MVP (Hardware & Integração Profunda)

1. **Desbloqueio do Seletor no App (Concluído para Snapdragon):**
   - Conjunto `packages/coloros17-a16` gerado da imagem `OneOS_ColorOS17_FindX9Ultra_IN_1105.img` (`ONEOS_A16_HOST=1 ONEOS_COLOROS_MVP=1`), cadastrado em `PackageSets.COLOROS17_A16`, `app/build.gradle.kts`, `Experimental.kt`, `Gates.kt`, `CompatEvaluator.kt`, `Profiles.kt` (`e55`, `m55s`, `s-fe-8450`, `s-ultra-8450`, `s-ultra-8450-jp`, `s-8450`, `s-plus-8450`), e `oneos_root.sh`.
   - **Pendente apenas:** rodar sessão real no aparelho `SM-S908E` (coletar logs via `oneos-logs` caso algum daemon Oplus extra precise de ajuste).
2. **RIL / Dados Móveis / VoLTE (One UI 8 Host RIL vs Android 17 `oplus-telephony-common.jar`):**
   - `telephony-common_patched.jar` já recebe `guest_smsc_international.py`, `a16_connectivity_compat.py` e `guest_sms_invalid_response.py`, e `oplus-framework_patched.jar` recebe `oplus_ims_provision.py`.
   - **Pendente validar no hardware:** estabilidade da instância `SEH`/`Radio` One UI 8 (`libsec-ril-patch.sh`, `com.sec.imsservice` carve-out e VoLTE em ligações) sob ColorOS 17 no `SM-S908E`.
3. **Biometria sob a Tela (Ultrassônica no `SM-S908E` vs Óptica Oplus):**
   - O `SM-S908E` usa sensor **ultrassônico** Qualcomm (One UI 8 HIDL/AIDL), enquanto `guest_udfps_location.py` + `guest_seh_touch.py` + `ColorPanoramicSystemUI.apk` (`patch-coloros-keyguard-lhbm.py`) são voltados a fluxo/LHBM ou Samsung HIDL. No MVP, desbloqueio por PIN/padrão via `guest_local_lock.py` é o caminho garantido; validar leitor ultrassônico em etapa dedicada.
4. **Google Play Services (`guest_google.sh`) e Play Integrity:**
   - Em [`docs/coloros-google.md`](file:///home/antigravity/Jacquesdemol/OneOS/docs/coloros-google.md), `guest_google.sh` clona Play Services/Play Store do host (One UI 8) para `my_product/priv-app/GmsCore`. Validar se o GmsCore SDK 36 da One UI 8 opera sem alertas no guest ColorOS 17 SDK 37 ou se é preferível apresentar `gmssystem_payload.img` próprio (`presentsGms = true`). Play Integrity e persistência avançada de lockscreen permanecem fora do escopo MVP.
5. **Carregamento SuperVOOC & Vibração O-Haptics:**
   - Mantêm-se os limites e driver térmico do host Samsung (`oneos_heat_cap` + `battery/temp` + `siop_level`) para segurança da bateria no `SM-S908E`.
