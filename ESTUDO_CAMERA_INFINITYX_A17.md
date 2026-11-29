# Estudo Técnico: Câmera no Project Infinity-X 4.1 (Android 17) sobre Host One UI 8 (`SM-S908E`)

> [!IMPORTANT]
> **Escopo deste documento (Somente Estudo — Sem implementação):** Nenhuma alteração de código ou runtime de câmera foi feita neste ciclo. O guest `infinityx-a16` permanece com `ONEOS_A16_CAMERA=0` e `config.disable_cameraservice=true` em [guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L505-L526) e [guest_props.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_props.sh#L1987-L2003).

---

## 1. Diagnóstico do Estado Atual (`oneos-logs-10f5fa8df4ce01be` + Código)

Evidências coletadas na sessão `10f5fa8df4ce01be` (`App 0.5.46 (189)`, perfil `s-ultra-8450`, imagem `infinityx41-findx9u`, host One UI `80000` `S908EXXSEGZH4` / SDK 36):

1. **Bloqueio intencional no guest:**
   - [guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L510-L525) define `A16_CAM_DEF=0` quando `INFINITYX_A16_IMAGE=1` e registra no log (`takeover_app.log`):
     `Experimental Android 17 on One UI 8 (SDK 36, One UI 80000): camera off (ONEOS_A16_CAMERA=0, config.disable_cameraservice=true)`.
   - [guest_props.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_props.sh#L1989-L2002) injeta `config.disable_cameraservice=true` para que `SystemServer` não inicie `CameraServiceProxy` e o `CameraManager` dos apps não conecte ao `media.camera` do host.
   - Consequência observada nos logs (`boot.log.02`):
     - `E FlashlightController: Camera ID list is null or empty.` (tile de lanterna sem acesso ao `CameraManager`).
     - O `media.camera.worker` do host sobe normalmente (`READY media.camera.worker uid=0 guest=1836` em `data_local_tmp_oneos_camera_worker.log`), mas nenhuma sessão Camera2 é aberta pelo guest.

2. **Inventário da imagem `OneOS_InfinityX_FindX9Ultra.img`:**
   - Aplicativos presentes na imagem: `/product/app/Aperture` (LineageOS Camera2 AOSP), `/product/app/ApertureLensLauncher`, `/product/app/Camelot`, `/system/app/CameraExtensionsProxy` e `/system_ext/priv-app/OplusCamera` (base Find X9 Ultra).
   - No `guest_prepare.sh` ([linhas 9406-9413](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L9406-L9413)), quando há `Aperture`, `OplusCamera` é ocultado via `tmpfs` somente leitura (`Hid guest system_ext/priv-app/OplusCamera`) porque ele exige `odm/etc/camera/config/oplus_camera_config` e o SDK proprietário `com.oplus.ocs.camera` do Find X9 Ultra (inexistentes no Galaxy).
   - Bibliotecas nativas presentes na imagem: `/system/lib64/libcamera_client.so` e `/system/lib64/libcameracompatbilityinfo.so`.

3. **Infraestrutura de câmera já pré-estagiada em `packages/infinityx-a16`:**
   - `framework_patched_oneui8.jar` (~43 MB): gerado por [a16_camera.py](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/a16_camera.py), [pixel_camera_abi.py](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/pixel_camera_abi.py) usando a tabela real extraída do `SM-S908E` ([host_camera_oneui8.txt](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/host_camera_oneui8.txt)) e [a16_camera_batch_off.py](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/a16_camera_batch_off.py) (`configureStreamsBatch = false`, evitando chamadas em lote A17 inexistentes no `ICameraDeviceUser` da One UI 8).
   - `libcamera_client_patched.so` (~635 KB): gerado por [pixel_camera_native.py](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/pixel_camera_native.py) com os códigos de transação de `BpCameraService` e `BpCameraDeviceUser` alinhados à One UI 8.
   - Diagnóstico do `cameraserver` do host (`diag_90_camera.txt`): o serviço do `SM-S908E` anuncia **13 IDs** físicos/lógicos (`0, 1, 2, 3, 4, 20, 21, 23, 52, 54, 56, 58, 90`), dos quais `Number of camera devices: 4` e `Number of normal camera devices: 3` (`0`, `1`, `3`). Sem filtragem por ID, a ordem de anúncio faz apps AOSP/SystemUI enxergarem câmeras auxiliares primeiro (tratado em [camera_aux_id_filter.py](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/camera_aux_id_filter.py)).

---

## 2. Opção A — Câmera AOSP / Camera2 (Aperture, Open Camera, GCam) via `cameraserver` do Host

### Arquitetura e Princípio
- Apps Camera2/NDK do guest (`Aperture`, `Open Camera`, `GCam`) falam via Binder com o `media.camera` (One UI 8 / SDK 36) do host, usando `framework_patched_oneui8.jar` + `libcamera_client_patched.so`.
- O `cameraserver` do host responde através da HAL Samsung (`unihal`), expondo os sensores reais como dispositivos Camera2 padrão (IDs públicos `0`, `1` e auxiliares conforme allowlist/filtragem).

### Viabilidade e Riscos Conhecidos
- **Prós:**
  - **Custo de engenharia baixo:** A maior parte da ponte ABI Binder (Java + `libcamera_client.so`) **já está construída e validada** nos artefatos `framework_patched_oneui8.jar` e `libcamera_client_patched.so` de `infinityx-a16`.
  - **Estabilidade isolada:** Não injeta centenas de `.so` Samsung, `/system/cameradata` nem `/system/saiv` no rootfs AOSP, mantendo o boot limpo e reversível por flag (`ONEOS_A16_CAMERA=1` / `0`).
  - **Baixo impacto em SELinux / Permissões:** Apps AOSP já possuem `CameraManager` e permissões padrão sem precisar de assinaturas platform Samsung.
- **Contras / Pontos de Atenção:**
  - **Pós-processamento Samsung limitado:** O HAL executa em modo `"Unihal is bypass mode"` (`isSamsungCamera(0)`) quando não recebe parâmetros `samsungcamera=true` (`scamera_sdk_util` / tags proprietárias). HDR multi-frame avançado, Super Night proprietário, Expert RAW e troca contínua de teleobjetiva 10x/100x podem ficar limitados aos streams Camera2 padrão ou exigir mapeamento de IDs auxiliares.
  - **`libcameracompatbilityinfo.so` (A17 -> A16):** A imagem Infinity-X 4.1 contém `/system/lib64/libcameracompatbilityinfo.so`, mas `packages/infinityx-a16` atualmente entrega apenas `libcamera_client_patched.so`. É preciso validar via `--dump` se a leitura nativa de `CameraCompatibilityInfo` (campo extra A17 `shouldOverrideLensFacingFrontToBack`) causa desserialização incorreta em chamadas NDK ou se já coincide (`pixel_camera_native.py` só gera o arquivo quando há diferença).
  - **Permissões/SystemUI (Lanterna e Proxy):** Ao ligar `ONEOS_A16_CAMERA=1`, verificar se `CameraServiceProxy` (`services.jar`) e `FlashlightController` resolvem corretamente o ID `"0"` (com `camera_aux_id_filter.py` ativo no `framework_patched_oneui8.jar`) e não geram wakelocks ou loops em `com.sec.sve`/vendor se alguma transação retornar `unknown transaction` (`UNUSED_CODE=200`).
  - **GCam / Mods:** Podem funcionar muito bem no sensor principal/ultrawide/tele se os IDs forem expostos via Camera2 RAW/YUV, mas exigem perfis/configs específicos para o `SM8450` (S22 Ultra) e podem falhar em `CameraExtensionsProxy` se tentarem CameraX extensions inexistentes.

---

## 3. Opção B — Câmera Nativa da Samsung (`com.sec.android.app.camera`) no Guest AOSP / Infinity-X

### Arquitetura e Princípio (Comparação com `scripts/samsung-camera/`)
- O repositório já possui uma implementação completa de portabilidade do `SamsungCamera.apk` para guests não-Samsung (testada originalmente no Nothing OS / Fold8 com `One UI 9`): [scripts/samsung-camera/build.sh](file:///home/antigravity/Jacquesdemol/OneOS/scripts/samsung-camera/build.sh), [build_samcam.py](file:///home/antigravity/Jacquesdemol/OneOS/scripts/samsung-camera/build_samcam.py) e [gen_sem.py](file:///home/antigravity/Jacquesdemol/OneOS/scripts/samsung-camera/gen_sem.py).
- O pipeline faz reescrita estática de bytecode (`smali`) apenas do APK da Samsung Camera (`SamsungCamera.apk`), de suas 2 libs Java (`semextendedformat.jar`, `secimaging.jar`) e extrai ~341 classes `Sem*` do `framework.jar`/`worker_wrapper_compat.jar` do host para `oneos-camera-compat.jar`, redirecionando chamadas `sem*` em classes da plataforma para shims em `Loneos/semcompat/Sem;` (ex.: `Build.VERSION.SEM_PLATFORM_INT`, `MediaRecorder.semSetCameraInfo`, `OutputConfiguration`).
- Além disso, o runtime em [guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L895-L985) precisa montar no guest:
  - Mais de **40–100+ bibliotecas nativas** Samsung (`/system/lib64/*.camera.samsung.so`, `*.arcsoft.so`, `*.vexfwk.samsung.so`, `*.snap.samsung.so`, `libsimba.*`, `libsuperresolution*`, etc.) + libs do APEX `com.samsung.android.media.imagecodec.system`.
  - Árvores inteiras do host: `/system/cameradata` (~376 MB), `/system/saiv` (~230 MB) e `floating_feature.xml` mapeado para `/system_ext/etc/floating_feature.xml`.
  - `scamera_sdk_util.jar` com `com/oneos/camera/SamsungParams` para sinalizar `samsungcamera=true` ao `unihal`.

### Obstáculos e Complexidade Específicos no Infinity-X 4.1 (Android 17 sobre One UI 8)
1. **Diferença de SDK entre Host (One UI 8 / SDK 36) e Guest (Infinity-X / SDK 37):**
   - Os shims e reescritas de [scripts/samsung-camera/](file:///home/antigravity/Jacquesdemol/OneOS/scripts/samsung-camera/build.sh) precisam mapear o `SamsungCamera.apk` da **One UI 8 (`SM-S908E`)** contra os JARs de **SDK 37 (Android 17)** do Infinity-X (incluindo `org.lineageos.platform.jar` e APEXs de mídia/conectividade do A17), além de garantir `android:minSdkVersion`/reassinatura compatível e permissões privilegiadas (`privapp-permissions`, `CONTROL_DEVICE_STATE`, `CAPTURE_VIDEO_OUTPUT`, acesso a `/data/vendor/camera`, `secmedia`).
2. **Acoplamento profundo de recursos, Vídeo e Motion Photo:**
   - Como documentado em [switcher/samsung-camera.md](file:///home/antigravity/Jacquesdemol/OneOS/switcher/samsung-camera.md), membros proprietários como `MediaRecorder.sem*`, `SemMediaPlayer`, `CameraServiceWorker` (`ICameraServiceWorker` inexistente no guest) e integração com `Samsung Gallery` / `SecMediaProvider` exigem stubs dedicados (`fix_recorder_track_started.py`, `fix_gallery_fallback.py`, `fix_secmedia_insert.py`). Gravação de vídeo, troca de lentes 3x/10x, Super Steady e Pro Video são pontos comuns de regressão sem o framework completo da One UI.
3. **Peso de armazenamento, RAM e manutenção:**
   - Exige um `samcam.tar` específico extraído localmente do aparelho do usuário (~400–600 MB entre APK, `cameradata`, `saiv` e `.so`s — não redistribuível em `package sets` públicos por direitos Samsung).
   - Alta chance de conflito com bibliotecas `OplusCamera` / `Vexfwk` / A17 `nativeloader` namespaces (`InitLlndkLibrariesProduct`) e necessidade de atualizações a cada atualização do APK da câmera da One UI 8 ou rebase do Infinity-X.

---

## 4. Comparativo Técnico e Veredicto

| Critério | Opção A: Camera2 AOSP (`Aperture` / `OpenCamera` / `GCam`) | Opção B: Samsung Camera Nativa (`samcam.tar` no Infinity-X) |
| --- | --- | --- |
| **Base já pronta no repo** | **Sim** (`framework_patched_oneui8.jar` + `libcamera_client_patched.so`) | **Parcial** (`scripts/samsung-camera/` existe para Nothing/OneUI 9, não validado em `Infinity-X A17 + Host One UI 8`) |
| **Complexidade de manutenção** | Baixa (apenas Binder AIDL/NDK + filtro de IDs) | Alta (~340 classes compat, 100+ `.so`, shims `Sem*`, permissões, recursos `cameradata`/`saiv`) |
| **Risco de instabilidade no guest** | Baixo (isolado pela flag `ONEOS_A16_CAMERA`; sem libs proprietárias em `/system`) | Alto (`dlopen` de libs vendor/system, `MediaRecorder.sem*`, conflitos com APEX/nativeloader A17) |
| **Qualidade de imagem / Zoom 10x** | Média/Boa (GCam supera AOSP se compatível; Aperture básico; HAL em bypass mode) | Máxima em hardware Samsung (tele 3x/10x, AI HDR, Night), se vídeo/pós-processamento estabilizarem |
| **Redistribuição em package set** | Total (apenas patches de bytecode AOSP/Binder) | Proibida (binários/APKs/modelos Samsung proprietários precisam ser extraídos do próprio aparelho) |

### Veredicto Recomendado
1. **Curto Prazo (Recomendado): Opção A (Camera2 AOSP — `Aperture` / `OpenCamera` / `GCam`)** é drasticamente mais viável, limpa e sustentável para o `infinityx-a16`. A maior parte do trabalho pesado de Binder já foi gerada (`framework_patched_oneui8.jar`, `libcamera_client_patched.so`), restando validar um ciclo isolado com `ONEOS_A16_CAMERA=1` agora que os loops críticos de CPU/log (`adbd_auth`, `lmkd`, `IVirtualHal`) foram resolvidos.
2. **Médio/Longo Prazo (Opcional / Avançado): Opção B (`samcam.tar`)** só faz sentido se a Opção A não atender requisitos específicos (como zoom óptico periscópico 10x completo ou vídeo 4K60 estabilizado da Samsung) **e** após a base `ONEOS_A16_CAMERA=1` estar 100% estável em foto, lanterna e vídeo Camera2.

---

## 5. Plano de Ação em 3 Etapas (Para Ciclos Futuros)

### Etapa 1 — Validação Controlada do Caminho Camera2 já Pré-Estagiado (`ONEOS_A16_CAMERA=1`)
- **Objetivo:** Testar foto básica, preview e lanterna em `Aperture` e `OpenCamera` sem alterar a câmera padrão (`ONEOS_A16_CAMERA=0`).
- **Ações:**
  1. Verificar se `libcameracompatbilityinfo.so` da imagem `OneOS_InfinityX_FindX9Ultra.img` difere da expectativa do `cameraserver` da One UI 8 (testando `pixel_camera_native.py` contra `host_camera_oneui8.txt`) e confirmar se `camera_aux_id_filter.py` já está aplicado no `framework_patched_oneui8.jar`.
  2. Rodar sessão de teste pontual com `ONEOS_A16_CAMERA=1` (mantendo `OplusCamera` oculto pelo `guest_prepare.sh` para evitar crash do `CameraAdapterUtils`).
  3. Coletar logs específicos de `CameraService`, `CameraManagerGlobal`, `media.camera.worker`, `FlashlightController` e `SELinux`/`tombstones` caso ocorra erro de Binder parcel ou timeout ao abrir/fechar sessão.

### Etapa 2 — Ajuste Fino Camera2 / NDK + Compatibilidade com GCam e Torch
- **Objetivo:** Estabilizar troca de lentes (UW / Wide / Tele), gravação de vídeo Camera2 e controle da lanterna (`FlashlightController`) na SystemUI do Infinity-X.
- **Ações:**
  1. Corrigir eventuais incompatibilidades de `CaptureResult` / `OutputConfiguration` / `CameraCompatibilityInfo` entre Android 17 e One UI 8 reveladas na Etapa 1.
  2. Garantir exposição segura dos IDs auxiliares (ou filtro controlado para não quebrar apps como Telegram/WhatsApp mantendo tele/ultrawide acessíveis para Aperture/GCam quando permitido).
  3. Validar temperatura e consumo de `cameraserver` + `thermal-engine` sob gravação de vídeo contínua com `oneos_heat_cap` ativo.

### Etapa 3 — Protótipo Experimental de `samcam.tar` para `infinityx-a16` (Apenas se Opção A não bastar)
- **Objetivo:** Avaliar execução de `SamsungCamera.apk` da One UI 8 (`SM-S908E`) dentro do container `infinityx-a16` via [scripts/samsung-camera/build.sh](file:///home/antigravity/Jacquesdemol/OneOS/scripts/samsung-camera/build.sh).
- **Ações:**
  1. Rodar `build.sh` localmente apontando para `OneOS_InfinityX_FindX9Ultra.img` + overlay `infinityx-a16` (capturando os JARs de `/system`, `/system_ext`, `/product` e APEX payloads de SDK 37).
  2. Auditar as divergências geradas em `out/shims.txt` para métodos One UI 8 sobre APIs Android 17 (especialmente `MediaRecorder`, `Surface`/`Display` e `SemWindowManager`), adicionando eventuais shims faltantes em `gen_sem.py` / `compat_extra`.
  3. Testar inicialização com `ONEOS_A16_CAMERA=1 ONEOS_GUEST_SAMSUNG_CAMERA=1`, verificando carregamento das libs de `/system/lib64` via linker namespaces do A17 e integridade do retorno à One UI 8 sem locks residuais no `media.camera`.
