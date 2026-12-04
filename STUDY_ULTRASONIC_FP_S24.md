# Estudo Técnico — Biometria Ultrassônica (Galaxy S24+ → `SM-S908E`) e Status da Análise (`c4d157fda71d98e5`)

> **Status das Frentes 1, 2 e 3 (`oneos-logs-c4d157fda71d98e5.zip`):**  
> **Concluído.** Os logs da sessão `oneos-logs-c4d157fda71d98e5.zip` foram extraídos via Google Drive e auditados na janela ativa (`19:43–19:48:00`, 372.536 linhas de `boot.log`). As correções das Frentes 1 (Background/Wakelocks/Log Spam), 2 (Camera2 AOSP/ColorOS no host One UI 8) e 3 (Login Google / GMS `BiometricService`) estão aplicadas no código e documentadas na **Seção 5** ao final deste arquivo.
>
> **Etapa 3 (Somente Leitura):** Concluída integralmente nas Seções 1–4 a partir da inspeção direta do código-fonte do repositório `OneOS`, sem alterações experimentais no código de biometria ultrassônica.

---

## 1. Mapeamento da Arquitetura Atual de Biometria no OneOS

O OneOS compartilha o hardware seguro e o daemon biométrico do host One UI (os templates biométricos nunca saem do TEE/QSEE nem do `/data` real do host). Para evitar corrupção de templates da One UI e fazer o sensor sob a tela funcionar no guest, a arquitetura atual se divide em **6 camadas**:

### 1.1. Guarda de Isolamento e Espelhamento de Lista (Host vs. Guest)
* **Bloqueio de segurança no preflight:** [`oneos_switch.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/oneos_switch.sh#L326-L344) detecta `/data/system/users/0/settings_fingerprint*.xml` ou `/data/vendor_de/0/fpdata/*` e recusa o switch caso `guards.txt` não declare `# biometric-remove guard` (a menos que `ONEOS_GUEST_BIOMETRICS=0` ou `ONEOS_ALLOW_UNGUARDED_LOCK=1`).
* **Impedimento de remoção no HAL:**
  * [`guest_no_biometric_cleanup.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/guest_no_biometric_cleanup.py#L14-L82): intercepta `InternalCleanupClient.startCleanupUnknownHalTemplates()` para limpar `mUnknownHALTemplates` e finalizar sem deletar templates da One UI armazenados no TEE.
  * [`guest_no_biometric_remove.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/guest_no_biometric_remove.py#L35-L85): bloqueia `(Fingerprint|Face)RemovalClient.startHalOperation()` em HIDL e AIDL para que apagar uma digital nos Ajustes do guest não apague a digital da One UI.
* **Espelhamento apenas de metadados + pasta de dados isolada:**
  * [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L4577-L4639) copia `settings_fingerprint*.xml` (criando ambos os nomes `settings_fingerprint_0.xml` e `settings_fingerprint.xml` porque frameworks AOSP leem `_0` e ColorOS lê o arquivo legado) para `$STAGE/data/system/users/0`. O cadastro dentro do guest não funciona porque exige `HardwareAuthToken` do Gatekeeper real; portanto o guest reutiliza as digitais já cadastradas na One UI.
  * [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L5726-L5729) cria `$STAGE/data/vendor_de/0/fpdata` (`1000:1000`, `700`, `u:object_r:fingerprint_vendor_data_file:s0`) antes do framework definir o usuário ativo no HAL.

### 1.2. Declaração de Features e Supressão do Virtual HAL
* [`bio_features_into`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L1316-L1328) injeta `android.hardware.fingerprint.xml` e `android.hardware.biometrics.face.xml` em `/system/etc/permissions` via overlay ou no fallback sem `overlayfs` em `system_ext/etc/permissions` via [`farm_dir`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L2022-L2053).
* [`guest_fp_no_virtualhal.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/guest_fp_no_virtualhal.py#L24-L66) condiciona a entrada `"virtual"` em `FingerprintService.getDeclaredInstances()` à propriedade `persist.sys.oneos.fp_virtual_hal` (default `false`), evitando que o `system_server` do Android 17 trave em `ServiceManager.waitForService("...IVirtualHal/virtual")` quando o host usa HAL Samsung/HIDL sem instância AIDL padrão.
* [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L9129-L9190) mescla as tags `<SEC_FLOATING_FEATURE_BIOAUTH_*>` do host no `/system/etc/floating_feature.xml` do guest.

### 1.3. Seleção de Transporte HAL (`AIDL` vs `HIDL`)
* [`guest_force_aidl_fingerprint.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/guest_force_aidl_fingerprint.py#L40-L61) modifica `FingerprintService.getProviders(FingerprintSensorConfigurations)` para consultar `ServiceManager.getService("android.hardware.biometrics.fingerprint.IFingerprint/default")`:
  * Se `IFingerprint/default` existir no host, força o adapter AIDL (`v3 = 1`).
  * Se retornar `null`, cai para o valor original da ROM (`getResetLockoutRequiresHardwareAuthToken()`), usando o caminho HIDL (`HidlToAidlSensorAdapter` → `hwservicemanager` → `IBiometricsFingerprint@2.1`).
* Adicionalmente, [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L655-L707) decide se expõe o `hwservicemanager` do host ao guest (criando o marcador vazio em `$GUEST_SYSTEM_EXT/bin/hwservicemanager`) quando a imagem não traz o binário próprio e o vendor depende de serviços HIDL.

### 1.4. Geometria Física do Sensor UDFPS (`/data/system/oneos_udfps`)
* [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L4644-L4668) lê `/sys/class/fingerprint/fingerprint/position` (em mm a partir da borda inferior) e o DPI nativo do maior modo do painel em `$STAGE/display_modes_host.log`, convertendo para pixels naturais `(x, y, radius)` em `$STAGE/data/system/oneos_udfps`.
* [`guest_udfps_location.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/guest_udfps_location.py#L55-L68) + [`OneOSUdfps.java`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/OneOSUdfps.java#L21-L40) interceptam `FingerprintProvider.getWorkaroundSensorProps(Context)` (no pacote `...fingerprint.aidl`) para devolver essa geometria porque o HAL Samsung não informa localização via `SensorProps` padrão AOSP.

### 1.5. Propriedades de UI no ColorOS / OxygenOS
* [`guest_props.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_props.sh#L1648-L1702) lê `SEC_FLOATING_FEATURE_BIOAUTH_CONFIG_FINGERPRINT_FEATURES` do host:
  * Quando contém `ultrasonic`: define `persist.vendor.fingerprint.sensor_type=ultrasonic` e `ro.oneos.fp_wave=1` (onda ultrassônica do ColorOS);
  * Quando contém `optical`: define `persist.vendor.fingerprint.sensor_type=optical` e, se houver `LOCAL_HBM>1` + `/sys/class/lcd/panel/local_hbm`, define `ro.oneos.fp_lhbm=1`.
  * Calcula `persist.vendor.fingerprint.optical.iconlocation` e `.iconsize` escalados para a resolução ativa do guest (correção de `0.5.22`/`0.5.32` aplicada inicialmente para QHD como S24 Ultra / S24+ / S25+).
* No `ColorPanoramicSystemUI.apk`, os scripts [`patch-coloros-fp-icon-nodoze.py`](file:///home/antigravity/Jacquesdemol/OneOS/scripts/patch-coloros-fp-icon-nodoze.py), [`patch-coloros-fp-icon-screenon.py`](file:///home/antigravity/Jacquesdemol/OneOS/scripts/patch-coloros-fp-icon-screenon.py) e [`patch-coloros-keyguard-lhbm.py`](file:///home/antigravity/Jacquesdemol/OneOS/scripts/patch-coloros-keyguard-lhbm.py) mantêm o ícone de digital visível na tela de bloqueio mesmo sem o fluxo de doze/display HAL da OPPO.
* Em [`oneos_switch.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/oneos_switch.sh#L1996-L2007), quando existe `/data/system/oneos_udfps`, o OneOS trava o adaptive refresh no máximo para não perder capturas.

### 1.6. Disparo de Toque e Acionamento do Sensor (`OneOSSehTouch` + `OneOSFpTouch`)
Aqui está a peça mais importante do estudo:
* [`guest_seh_touch.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/guest_seh_touch.py#L49-L63) + [`OneOSSehTouch.java`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/OneOSSehTouch.java#L29-L104) interceptam `FingerprintProvider.onPointerDown` e `onPointerUp` no provider **AIDL**, mas **executam apenas se existir `/data/system/oneos_fp_lhbm`**, que hoje só é criado para sensor **óptico** com `LOCAL_HBM`:
  1. Sobe brilho temporário (`DisplayManager.setTemporaryBrightness(0, 1f)`);
  2. Acende o spot em `/sys/class/lcd/panel/local_hbm` (`"2"`);
  3. Chama a extensão vendor da Samsung `vendor.samsung.hardware.biometrics.fingerprint.ISehFingerprint` via `IBinder.getExtension()` no serviço `IFingerprint/default`, transação `1` (`sehRequest(sensor=0, cmd=43, param=1, {2 down | 1 up})`).
* [`guest_fp_touchwatch.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/guest_fp_touchwatch.py#L35-L50) + [`OneOSFpTouch.java`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/OneOSFpTouch.java#L87-L448) monitora `/dev/input/event*` (`sec_touchscreen`) porque a SystemUI do ColorOS/HyperOS espera que o driver de touch da OPPO/Xiaomi notifique o HAL nativo, nunca chamando `FingerprintProvider.onPointerDown()`. Quando o dedo toca o círculo de `oneos_udfps`, o watcher:
  1. Chama `mFingerprintProviderExt.dispatchTouchDown()` / `dispatchTouchUp()` (impedindo a SystemUI do ColorOS de cancelar a autenticação após 3 ms interpretando como swipe);
  2. Invoca `FingerprintProvider.onPointerDown()` / `onPointerUp()`;
  3. **Limitação atual:** em [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L4688-L4690), `$TFILE` (`oneos_fp_touch`) exige `[ -f "$LFILE" ]` (`oneos_fp_lhbm`), logo **o watcher de toque nunca é iniciado em sensores ultrassônicos**.

---

## 2. Comparativo Técnico: Linha Galaxy S24/S24+ vs. `SM-S908E` (Galaxy S22 Ultra)

| Camada / Componente | Galaxy S24 / S24+ / S24 Ultra (`SM-S92x`, Snapdragon `SM8650` / Exynos `s5e9945`) | Galaxy S22 Ultra (`SM-S908E`, `s-ultra-8450`, Snapdragon `SM8450` / `b0q`) | Impacto na Portabilidade |
|---|---|---|---|
| **Hardware Biométrico** | Qualcomm 3D Sonic Gen 2 / Max (`QBT2608` ultrassônico) | Qualcomm 3D Sonic Gen 2 (`QBT2000` / série `qbt*` ultrassônico) | Ambos são ultrassônicos piezoelétricos; **não** usam `local_hbm` nem iluminação de brilho máximo da tela. |
| **Kernel do Host & FS** | Kernel `6.1` (vendor API `34`, Android 14 de fábrica atualizado até One UI 8/9) | Kernel `5.10` (`android12-5.10`), vendor API `31` atualizado para host One UI 8 (`SDK 36`) | Kernel `5.10` recusa `overlayfs` em cenários sobre `/data` casefold/erofs (já contornado via `farm_dir`), e impõe restrições se VINTF/HAL for HIDL. |
| **Transporte do HAL no Host** | AIDL nativo (`android.hardware.biometrics.fingerprint.IFingerprint/default` + extensão `ISehFingerprint`) | Depende do vendor mantido na atualização One UI 8: vendors lançados no Android 12 (`vendor API 31`) tipicamente operam **HIDL `IBiometricsFingerprint@2.1` + `vendor.samsung.hardware.biometrics.fingerprint@3.0::ISehBiometricsFingerprint`** (ou AIDL caso a Samsung tenha migrado o binário vendor no upgrade) | **Ponto crítico:** todos os helpers atuais (`OneOSUdfps`, `OneOSSehTouch`, `OneOSFpTouch`) vivem em `...fingerprint/aidl/FingerprintProvider.smali`, **não** em `...fingerprint/hidl/Fingerprint21.smali` (ou `HidlToAidlSensorAdapter`). |
| **Controle de Touch / Área FOD** | `OneOSUdfps` + `guest_props.sh` (`sensor_type=ultrasonic`, `ro.oneos.fp_wave=1`, correção QHD DPI `0.5.32`). `OneOSSehTouch` / `OneOSFpTouch` estão acoplados a `oneos_fp_lhbm` (óptico). | Mesma lógica de geometria `/sys/class/fingerprint/fingerprint/position` + DPI funciona no `SM-S908E`; porém o driver `sec_touchscreen` e o HAL `qbt` comunicam estado de dedo/FOD em kernel `5.10` (muitas vezes via `sehRequest(43, ...)` ou sysfs `tsp/cmd`: `set_fod_rect` / `fod_enable` / `fod_lp_mode` além de `onPointerDown`). | Requer separar o acionamento do toque/extensão Samsung (`ISehFingerprint` / `ISehBiometricsFingerprint`) do acionamento óptico (`local_hbm` + brilho). |
| **Serviço de Identificação / TEE** | `fpdata` no TEE (QSEE/TrustZone do `SM8650` / TEEgris `s5e9945`) ligado ao daemon do host | `fpdata` no TEE (QSEE do `SM8450`) ligado ao daemon do host que sobrevive ao switch | **Compartilhado e funcional sem portar blobs**, desde que o guest fale com o HAL do próprio host no mesmo transporte (AIDL ou HIDL). |

> **Observação sobre o comportamento atual no S24+ / S24 / S22 Ultra:**  
> Mesmo no próprio código atual do OneOS, o suporte completo a toque/LHBM (`OneOSSehTouch` + `OneOSFpTouch`) foi validado em sensores **ópticos** (Galaxy A36, S24 FE). Para **ultrassônicos**, o repositório já entrega a geometria (`oneos_udfps`), a propriedade `persist.vendor.fingerprint.sensor_type=ultrasonic` + `ro.oneos.fp_wave=1`, a correção de DPI QHD e a remoção/isolamento (`guest_no_biometric_cleanup/remove`), mas **desliga `oneos_fp_touch` e `oneos_fp_lhbm`** por estarem condicionados ao flag `*optical` + `local_hbm`.

---

## 3. Avaliação de Portabilidade e Fronteiras Duras (`SM-S908E`)

### 3.1. O que PODE ser portado / adaptado para o `SM-S908E` (Camada Framework / Scripts)
1. **Desacoplamento de `OneOSFpTouch` do `local_hbm` (ColorOS / HyperOS em qualquer Galaxy ultrassônico, S24+ e S22 Ultra):**
   * Hoje `guest_prepare.sh` (`L4688`) só cria `/data/system/oneos_fp_touch` se existir `oneos_fp_lhbm` (apenas óptico).
   * Para ColorOS 17 no S22 Ultra (ou S24/S24+/S25), a SystemUI da OPPO continua **não** chamando `FingerprintProvider.onPointerDown()`, cancelando o leitor em ~3 ms ao interpretar o toque como swipe (`OneOSFpTouch.java:420-433`).
   * **Portável 100% em Java/Shell:** criar um marcador separado (ex.: `/data/system/oneos_fp_ultrasonic` ou permitir `oneos_fp_touch` sem `oneos_fp_lhbm`), fazendo [`OneOSFpTouch`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/OneOSFpTouch.java#L186-L255) chamar apenas `oplusTouch(true/false)` + `onPointerDown/Up` + extensão Samsung **sem** tocar em `/sys/class/lcd/panel/local_hbm` nem subir o brilho da tela para `1.0f`/`60%`.
2. **Extensão Samsung `ISehFingerprint` / `ISehBiometricsFingerprint` para ultrassônico:**
   * A transação `sehRequest(sensor=0, 43, ...)` em [`OneOSSehTouch`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/OneOSSehTouch.java#L34-L104) ou comandos equivalentes de aquisição no HAL Samsung podem ser disparados sem `local_hbm` nem alteração de brilho quando o sensor for ultrassônico (`oneos_fp_ultrasonic`), caso o HAL `qbt` da Samsung exija sinalização explícita de touch-down além do `onPointerDown` AOSP.
3. **Ponte para HAL HIDL (`HidlToAidlSensorAdapter` / `Fingerprint21`) caso o `SM-S908E` não exponha AIDL `IFingerprint/default`:**
   * No One UI 8 do S22 Ultra (`SM-S908E`), se `service check android.hardware.biometrics.fingerprint.IFingerprint/default` retornar `not found` e `lshal` mostrar `vendor.samsung.hardware.biometrics.fingerprint@3.0::ISehBiometricsFingerprint` / `android.hardware.biometrics.fingerprint@2.1::IBiometricsFingerprint`:
     * [`guest_force_aidl_fingerprint.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/guest_force_aidl_fingerprint.py) já cai corretamente para HIDL (`:oneos_fingerprint_hidl`).
     * Porém **`guest_udfps_location.py`**, **`guest_seh_touch.py`** e **`guest_fp_touchwatch.py`** falhariam/ficariam inertes no caminho HIDL porque hoje só patcheiam `.../fingerprint/aidl/FingerprintProvider.smali`!
     * **Portável em Smali/Python:** adicionar suporte equivalente (ou wrapper no `HidlToAidlSensorAdapter` / `FingerprintProvider` AOSP do Android 16/17, já que o Android 17 usa `FingerprintProvider` unificado com `HidlToAidlSensorAdapter` quando `v3=0`!) — observando se no Android 17 `ColorOS 17` o `HidlToAidlSensorAdapter` delega ou ignora `onPointerDown`/`getWorkaroundSensorProps` em `FingerprintProvider` vs `HidlToAidlCallbackConverter`.
4. **Geometria e Overlay de Ícone ColorOS em QHD (`SM-S908E`):**
   * `SM-S908E` tem painel QHD+ (`1440 x 3088`), assim como o S24+/S24 Ultra. A lógica de [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L4644-L4667) e [`guest_props.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_props.sh#L1652-L1691) que usa `display_modes_host.log` e escala `iconlocation`/`iconsize` + `ro.oneos.fp_wave=1` já é diretamente compatível.
5. **Garantia de `hwservicemanager` sem `overlayfs` (kernel `5.10`):**
   * Caso o HAL do `SM-S908E` seja HIDL, é obrigatório que `guest_prepare.sh` identifique também `android.hardware.biometrics.fingerprint` como razão para `HWSM=1` (`HWSM_WHY`, em [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L655-L707)), pois hoje `HWSM_WHY` só checa `composer3`, `audio.core` e `radio.sim`! Em hosts que já tenham `composer3` e `radio AIDL`, mas HAL biométrico ainda HIDL, o marcador `hwservicemanager` poderia não ser criado.

### 3.2. O que é Bloqueio Duro de Hardware / Kernel / TEE (NÃO Portável do S24+)
1. **Blobs proprietários do `QBT2608` (S24/S24+/S25) e firmware/TA QSEE:**
   * O firmware SPI, trustlets (`tz`/`qsee` TA assinados pela Samsung/Qualcomm) e a lib HAL do `QBT2608` são vinculados ao SoC (`SM8650`/`s5e9945`) e assinados por chave de boot/TEE do aparelho. Não é possível rodar o HAL do S24+ no S22 Ultra (`SM8450`). O guest deve obrigatoriamente consumir o HAL já em execução no host `SM-S908E`.
2. **Driver de Touch Kernel (`5.10` vs `6.1`) e Comunicação Direta SPI/Interrupt (`fd_gpio` / `tsp`):**
   * O comportamento interno do driver de kernel `qbt2000` / `sec_tsp` em kernel `5.10` (como eventos AOD/low-power `fod_lp_mode` ou `set_fod_rect` enviados pelo daemon do host) não pode ser alterado a partir da camada `system`/`rootfs` do guest sem módulo de kernel. Se o HAL do host no `SM-S908E` exigir alguma chamada proprietária na camada `sec_tsp` que a One UI só envia em tela desligada/AOD, o desbloqueio com tela desligada (Screen-Off UDFPS) continuará bloqueado ou limitado à tela acesa.
3. **Cadastro de novas digitais no Guest (`HardwareAuthToken` / Gatekeeper):**
   * Assim como no S24+ e no A36, cadastrar novas digitais dentro do guest permanece **bloqueado por arquitetura** enquanto o Gatekeeper/Weaver do host estiver isolado por segurança (para não quebrar a criptografia FBE da One UI). Apenas as digitais previamente cadastradas na One UI podem autenticar no guest.

---

## 4. Veredito Objetivo e Plano de Ação

### Veredito: **VIÁVEL (para autenticação com tela ligada usando as digitais já cadastradas na One UI)**
Não é necessário (nem possível) portar blobs/HAL do S24+. O que falta para o sensor ultrassônico do `SM-S908E` (e de outros Galaxy ultrassônicos em ColorOS 17) é adaptar a **camada Java/Smali e os scripts de preparação** que hoje assumem exclusivamente o fluxo **óptico + Local HBM**.

### Passo a Passo Técnico para o Próximo Ciclo (Somente após validar com os logs reais do `SM-S908E`):
1. **Auditoria de runtime no `SM-S908E` (pré-requisito na próxima sessão com logs):**
   * Verificar em `lshal` / `service list` do host `SM-S908E`: se `android.hardware.biometrics.fingerprint.IFingerprint/default` existe (AIDL) ou se o host responde apenas em `IBiometricsFingerprint@2.1` / `ISehBiometricsFingerprint@3.0` (HIDL).
   * Verificar se `/sys/class/fingerprint/fingerprint/position` e `SEC_FLOATING_FEATURE_BIOAUTH_CONFIG_FINGERPRINT_FEATURES` reportam `ultrasonic` e coordenadas válidas em `boot.log` (`guest_props: OPPO fingerprint: ultrasonic sensor...`).
2. **Adaptar `guest_prepare.sh` (`L655-L707` e `L4669-L4704`):**
   * Caso o `SM-S908E` use HAL biométrico HIDL, incluir `android.hardware.biometrics.fingerprint@2.1` na detecção de `HWSM_WHY` para garantir o marcador `hwservicemanager`.
   * Separar o gatilho de `oneos_fp_touch` do `oneos_fp_lhbm`: gerar `/data/system/oneos_fp_touch` + um flag `/data/system/oneos_fp_no_lhbm` (ou `oneos_fp_mode=ultrasonic`) sempre que o sensor for `ultrasonic` em ColorOS/HyperOS.
3. **Atualizar `OneOSFpTouch.java` e `OneOSSehTouch.java` (`scripts/build-udfps-smali.sh`):**
   * Em `OneOSFpTouch`: quando em modo ultrassônico, suprimir `spot("2")` (`local_hbm`), `backlight(true)` e `repaint()`, preservando `oplusTouch(true/false)` + `onPointerDown/Up` na detecção do `sec_touchscreen`.
   * Em `OneOSSehTouch`: permitir enviar apenas a extensão Samsung (`ISehFingerprint.sehRequest` ou equivalente HIDL `ISehBiometricsFingerprint` se o host for HIDL) quando configurado para ultrassônico, sem `brightness(1f)` nem escrita em `local_hbm`.
4. **Suporte ao caminho `HidlToAidlSensorAdapter` (somente se o passo 1 confirmar HAL HIDL no `SM-S908E`):**
   * Verificar no smali do `services.jar` do ColorOS 17 se `HidlToAidlSensorAdapter` passa por `FingerprintProvider` (onde `OneOSUdfps` e `OneOSFpTouch` já operam) ou se exige hook adicional em `HidlToAidlSensorAdapter` / `HidlToAidlCallbackConverter` para aceitar `onPointerDown` e `SensorLocationInternal`.
5. **Validação em teste:**
   * Rodar `scripts/test-guest-fingerprint-aidl.py`, `scripts/check-shell.py`, `scripts/check-oneos-refs.py` e validar um ciclo completo de boot + desbloqueio na lockscreen + biometria em app no `SM-S908E` sem afetar as digitais da One UI.

---

## 5. Resumo das Correções Aplicadas nas Frentes 1 a 3 (`oneos-logs-c4d157fda71d98e5`)

Auditoria realizada sobre os logs da sessão ativa (`19:43–19:48:00`, `boot.log` com 372.536 linhas; eventos a partir de `19:48:02` correspondem ao teardown controlado com `DeadSystemException`).

### Frente 1 — Limpeza de Processos em Segundo Plano, Watchers e Flood de Logs
* **Diagnóstico (`oneos-logs-c4d157fda71d98e5`):**
  * Watchers já encerrados no retorno (`oneos_wdog_feeder.sh`, `app_storage_loop.sh`, `adb_watchdog.sh`, `ims_watchdog.sh`, `oneos_heat_cap`, `sound_watch`, além do skip de `store_watch` e parada do `logcat` de boot).
  * **Vazamento identificado:** [`oneos_switch.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/oneos_switch.sh#L4205-L4275) iniciava `charge_watch` (`timeout 7200`, `$STAGE/charge_watch.pid`), mas [`return_to_oneui.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/return_to_oneui.sh#L669-L675) nunca o encerrava.
  * **Tempestades de log/CPU em runtime:** `System.err` (51.094 linhas de `CameraAccessException: CAMERA_DISCONNECTED (2)` via `OplusCameraManagerGlobal` devido a `config.disable_cameraservice=true`), `BufferQueueProducer` (47.959), `BlurApp_1.0.52-BaseDrawable` (3.310), `OplusCameraManagerGlobal` (3.189), `OplusOptimizeRUSHelper` (2.820) e `HeatmapThread` (1.999 linhas a 1 Hz).
* **Correções implementadas:**
  * [`return_to_oneui.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/return_to_oneui.sh#L669-L675): encerra explicitamente `charge_watch.pid` e executa `pkill -9 -f "charge_watch"` no retorno.
  * [`oneos_switch.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/oneos_switch.sh#L1487-L1492): silencia `log.tag.<tag>=SILENT` não persistente para `HeatmapThread`, `OplusOptimizeRUSHelper`, `OplusCameraManagerGlobal` e `BlurApp_1.0.52-BaseDrawable`.
  * [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L9590-L9600): oculta `Midas` e `OplusMidas` no modo `COLOROS_MVP` em loop separado (mantendo os serviços essenciais e OPPO AI ativos).

### Frente 2 — Habilitação do Camera2 no ColorOS 17 sobre Host One UI 8
* **Diagnóstico:** O pacote `coloros17-a16` omitia `framework_patched_oneui8.jar` e [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L546-L571) forçava `A16_CAM_DEF=0`, ativando `config.disable_cameraservice=true` e provocando o flood de `CAMERA_DISCONNECTED (2)` sem enumerar câmeras. Além disso, o ColorOS 17 requer os shims de cliente câmera (`coloros_camera_client.py`) e superfícies high-speed Samsung (`samsung_highspeed_surfaces.py`) sem sobrescrever `libcamera_client.so` com o binário de One UI 9.
* **Correções implementadas:**
  * [`framework_patched_oneui8.jar`](file:///home/antigravity/Jacquesdemol/OneOS/packages/coloros17-a16/framework_patched_oneui8.jar): gerado a partir de `packages/coloros17-a16/framework_patched.jar` (`classes2.dex`) aplicando [`a16_camera.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/a16_camera.py) (`host_camera_oneui8.txt`, `ONEOS_CAMERA_COMPAT_AS_INT=1`), [`coloros_camera_client.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/coloros_camera_client.py) e [`samsung_highspeed_surfaces.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/samsung_highspeed_surfaces.py).
  * [`guest_prepare.sh`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L551-L571): define `A16_CAM_DEF=1` para ColorOS 17 quando `framework_patched_oneui8.jar` está presente e listado em `guards.txt` (mantendo `OplusCamera` oculto para apps Camera2/Aperture/GCam funcionarem via API padrão).
  * Manifestos sincronizados em [`PackageSets.kt`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/PackageSets.kt#L1119-L1141), [`oneos_root.sh`](file:///home/antigravity/Jacquesdemol/OneOS/app-android/app/src/full/assets/root/oneos_root.sh#L194-L195), `guards.txt` e `.sha256`.

### Frente 3 — Desbloqueio do Login Google (`GmsBiometricPrompt` / `PreAddAccountActivity`)
* **Diagnóstico (`boot.log.01:115545-118220`):** `PreAddAccountActivity` concluía `PhenotypeSync`, `KeyAttestation`, `FrpSnapshot[supported=true,required=false,ls=false]`, `Checkin` e `AccountSeeding`, mas falhava em menos de 10 ms com `BIOMETRIC_ERROR_NONE_ENROLLED` (`status(11)`) -> `RESULT_CANCELED` (`Finsky: UAth: No new account added: Assume the user canceled`). A causa raiz estava em [`guest_local_lock.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/guest_local_lock.py#L722-L775), onde `patch_pre()` sobrescrevia `ITrustManager.isDeviceSecure(II)Z` com `const/16 v21, 0x0` em `PreAuthInfo.smali`, fazendo o `BiometricService` enxergar `Eligible:{}` para `DEVICE_CREDENTIAL (65536)` apesar do `KeyguardManager.isDeviceSecure()` ser verdadeiro com o bloqueio local do guest.
* **Correções implementadas:**
  * [`guest_local_lock.py`](file:///home/antigravity/Jacquesdemol/OneOS/switcher/patches/guest_local_lock.py#L722-L775): preserva `ITrustManager.isDeviceSecure` em `PreAuthInfo` por padrão (restringindo o override `0x0` apenas a `ONEOS_LOCAL_LOCK_NO_CREDENTIAL=1`), permitindo que `ConfirmDeviceCredentialActivity` valide a credencial local via `LockSettingsService` / `OneOSGuestLock.hat()` e conclua o login Google.
  * [`services_patched.jar`](file:///home/antigravity/Jacquesdemol/OneOS/packages/coloros17-a16/services_patched.jar): reconstruído em `classes.dex` removendo `const/16 v21, 0x0` de `com/android/server/biometrics/PreAuthInfo.smali` e validado em [`test-guest-local-lock.py`](file:///home/antigravity/Jacquesdemol/OneOS/scripts/test-guest-local-lock.py).
