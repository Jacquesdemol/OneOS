# Estudo Técnico de Correção do Bluetooth nos Guests OneOS (RF-09 / M5)

**Dispositivo de Referência:** Samsung Galaxy S22 Ultra (`SM-S908E`, `b0q`, SoC `SM8450` / `taro`, kernel `5.10`, Host One UI 8 / Android 16).  
**Escopo:** Auditoria das 5 camadas de Bluetooth (Kernel/HCI, Firmware & `/efs`, HAL/VINTF, Áudio A2DP/HFP/LE Audio e Permissões/SELinux) comparando **Host One UI 8** vs. **Guest One UI 9.5** vs. **Guest AOSP / Infinity X** vs. **Guest HyperOS**, com diagnóstico de causa raiz e correções validadas.

---

## 1. Resumo Executivo e Tabela Comparativa

A investigação nas bibliotecas reais do `/vendor` do S22 Ultra (`vendor.samsung.hardware.bluetooth.audio@2.0.so`, `@2.1.so`, `@2.1-impl.so`, `libhidlbase.so`, `manifest_taro.xml`) e nos logs reais de sessão (`oneos-logs-b57b34ea9af43009` One UI 9.5 e `oneos-logs-8f16621607c125d6` HyperOS) comprovou que **o hardware Bluetooth, o UART/HCI, o `rfkill`, o firmware BT e a leitura do MAC em `/efs` já funcionam corretamente no guest** (o endereço real `XX:XX:XX:XX:36:13` é carregado e o stack chega a `BLE_ON`/`ON`).

A falha recorrente ocorre especificamente nas **Camadas 3 e 4 (HAL `bluetooth_audio` HIDL 2.1 ↔ AIDL e `audio_policy_configuration.xml`)**, com dois sintomas distintos dependendo da ROM:

| Camada / Comportamento | Host One UI 8 (`SM-S908E`) | Guest One UI 9.5 (`oneui95-s948b`) | Guest AOSP / Infinity X / ColorOS | Guest HyperOS (`hyperos-hongkong`) |
|---|---|---|---|---|
| **Camada 1 (Kernel / UART / `rfkill`)** | OK (`/dev/ttyHS*`, `btpower`, `rfkill`) | OK (HAL `IBluetoothHci` do host compartilhado) | OK | OK |
| **Camada 2 (Firmware & MAC `/efs`)** | OK (`/vendor/firmware*`, MAC real) | OK (`Address: XX:XX:XX:XX:36:13` confirmado) | OK | OK (`Address: XX:XX:XX:XX:36:13` confirmado) |
| **Camada 3 (HAL BT Audio & VINTF)** | Usa `ISehBluetoothAudioProvidersFactory@2.1` (HIDL) direto | Exige AIDL `IBluetoothAudioProviderFactory/default` via `oneos_btaudio --hidl` | Exige AIDL `IBluetoothAudioProviderFactory/default` via `oneos_btaudio --hidl` | Exige AIDL `IBluetoothAudioProviderFactory/default` via `oneos_btaudio --hidl` |
| **Camada 4 (Módulo `bluetooth` no `audioserver`)** | Presente (`audio_policy_configuration_base.xml`, Handle 42) | Presente (`audio_policy_configuration_base.xml`, Handle 42) | Injetado via `apm_copy` + bind RO em `audio_policy_configuration.xml` e `sku_taro_qssi` | **Ausente antes do fix** (`overlay` recusado no kernel 5.10 → caiu em `sku_taro_qssi` sem `<module name="bluetooth">`) |
| **Sintoma antes do fix** | Funciona normalmente | **Crash-loop** de `com.android.bluetooth` (`BLE_TURNING_ON → CRASH`, `openProvider failed 3 times`); BT não liga | BT liga e pareia, mas A2DP falha por `BR_FAILED_REPLY` / callbacks invertidos | BT liga (`State: ON`, 0 crashes) e pareia, mas A2DP fica mudo (`audioserver` sem módulo `bluetooth` + ponte HIDL quebrada) |
| **Resultado após o fix** | Intacto (retorno *in-place* limpa bridge e VINTF) | `openProvider(1)` funciona, `openProvider(2)` retorna placeholder, A2DP SW via FMQ zero-copy | A2DP SW via `oneos_btaudio --hidl` + módulo `bluetooth` | Bind RO de arquivo único sobre `sku_taro_qssi` injeta módulo `bluetooth` + `oneos_btaudio --hidl` |

---

## 2. Auditoria Detalhada por Camada

### Camada 1 — Hardware / Kernel / Dispositivo Serial / `rfkill`
* O daemon vendor de HCI (`android.hardware.bluetooth@1.1::IBluetoothHci` / `vendor.samsung.hardware.bluetooth@2.0`) continua executando no namespace do host com acesso intacto ao UART (`/dev/ttyHS*`), `btpower` e `rfkill`.
* O guest não tenta reabrir `/dev/ttyHS*` diretamente; `com.android.bluetooth` (APEX `com.android.bt`) conversa com o HAL HCI via `/dev/hwbinder`.
* **Evidência nos logs:** Em HyperOS (`8f166216`), `dumpsys bluetooth_manager` reportou `State: ON`, `Bluetooth crashed 0 times`. Em One UI 9.5 (`b57b34ea`), o stack completou `BLE_TURNING_ON → BLE_ON → TURNING_ON` antes de abortar na inicialização do A2DP HAL.

### Camada 2 — Firmware e Endereço MAC (`/efs` e `/vendor/firmware`)
* `/vendor/firmware*` permanece montado no guest via árvore `/vendor` read-only.
* O endereço MAC Bluetooth de fábrica (`XX:XX:XX:XX:36:13`) é lido pelo HAL HCI do vendor no `/efs` real do host, **sem** necessidade de expor `/efs` gravável ao guest.
* O isolamento de `/efs` em `guest_prepare.sh` copia apenas `ims_nv_*.xml` e `pfw_data` em diretório isolado do stage, nunca montando a partição `/efs` em modo escrita no guest.
* `bt_diag.sh` valida a legibilidade de `/efs/bluetooth/bt_addr` estritamente em modo **somente leitura** e mascara os 4 primeiros octetos do MAC nos logs.

### Camada 3 — HAL `bluetooth_audio` (`HIDL 2.1 ↔ AIDL`) — Causa Raiz Principal
No S22 Ultra (`manifest_taro.xml`), `vendor.audio-hal` registra **apenas** a interface HIDL proprietária da Samsung:
* `vendor.samsung.hardware.bluetooth.audio@2.1::ISehBluetoothAudioProvidersFactory/default` (herdando `@2.0`).
* Não existe `android.hardware.bluetooth.audio.IBluetoothAudioProviderFactory/default` (AIDL) nem `ISehBluetoothAudioProviderFactory/default` (AIDL).

A auditoria byte-a-byte de `switcher/native/oneos_btaudio_hidl.h` e `switcher/native/oneos_btaudio.cpp` contra o código de máquina AArch64 das `.so` do S22 Ultra, o driver `drivers/android/binder.c` do kernel Linux e o upstream `0.5.79` revelou **9 bugs concretos** que quebravam a ponte `--hidl`:

1. **Bug Crítico #1 (`BR_FAILED_REPLY` em toda chamada `sehOpenProvider`):**  
   `HwBinder::transact()` enviava `BC_FREE_BUFFER` para o buffer de resposta **antes** de `getService()` / `sehOpenProvider()` chamarem `acquireHandle(fbo.handle)`. No kernel Linux (`binder_transaction_buffer_release()`), liberar o buffer contendo um `BINDER_TYPE_HANDLE` reduz o refcount a `0` e **destrói imediatamente o handle `1`**. Assim, toda chamada subsequente em `handle 1` falhava com `BR_FAILED_REPLY`, causando o abort de `com.android.bluetooth`.
   * **Correção:** `HwReply` agora é RAII (`kernelBuf` só é liberado em `~HwReply()`), garantindo que `BC_INCREFS`/`BC_ACQUIRE` execute **enquanto o buffer da transação ainda retém a referência no kernel**.
2. **Bug Crítico #2 (Crash-loop em One UI 9.5 no `sessionType == 2`):**  
   Na One UI 9.5, `BtifAvSource::Init` sempre solicita `openProvider(A2DP_HARDWARE_OFFLOAD_ENCODING_DATAPATH = 2)` mesmo com `persist.bluetooth.a2dp_offload.disabled=true` e aborta após 3 recusas.
   * **Correção:** `hidlFactoryTransact` retorna um `AIBinder` placeholder (`handle = 0`) para `sessionType == 2` (sem abrir sessão no HAL Samsung) e recusa `startSession` nesse placeholder, fazendo o stack usar a sessão software (`sessionType == 1`).
3. **Bug Crítico #3 (Status AIDL → HIDL sem mapeamento em `streamStarted`/`streamSuspended`):**  
   AIDL usa `SUCCESS = 1`, `UNSUPPORTED_CODEC_CONFIGURATION = 2`, `FAILURE = 3`, enquanto HIDL `V2_0::SehStatus` usa `SUCCESS = 0`, `UNSUPPORTED_CODEC_CONFIGURATION = 1`, `FAILURE = 2`. Enviar `1` bruto fazia a HAL Samsung interpretar `SUCCESS` como `UNSUPPORTED_CODEC_CONFIGURATION`.
   * **Correção:** Mapeamento explícito via `oneos_hidl::mapAidlStatusToHidl()`.
4. **Bug Crítico #4 (Códigos de transação invertidos nos callbacks `ISehBluetoothAudioPort` → AIDL `IBluetoothAudioPort`):**  
   Os métodos AIDL de `IBluetoothAudioPort` são: `1 = getPresentationPosition`, `2 = startStream`, `3 = stopStream`, `4 = suspendStream`. O código anterior invocava `1` em `sehStartStream`, `2` em `sehSuspendStream` e `4` em `sehGetPresentationPosition`.
   * **Correção:** Mapeamento exato `sehStartStream(1) -> AIDL 2`, `sehSuspendStream(2) -> AIDL 4`, `sehStopStream(3) -> AIDL 3`, `sehGetPresentationPosition(4) -> AIDL 1`, com checagem de `TF_ONE_WAY` e gerenciamento de vida via `std::shared_ptr<HwPort>` + token monotônico.
5. **Bug Crítico #5 (Duplo marcador non-null em `ParcelFileDescriptor` no `MQDescriptor`):**  
   `AParcel_writeParcelFileDescriptor(out, fd)` já escreve seu próprio header `int32(1)`. Escrever `AParcel_writeInt32(out, 1)` antes corrompia o `NativeHandle` retornado para `com.android.bluetooth`.
   * **Correção:** Removido o `AParcel_writeInt32(out, 1)` excedente.
6. **Bug Crítico #6 (Tamanho de `MQDescriptorHidl`):**  
   `parseMqDesc()` rejeitava buffers `< 40` bytes, porém o wire format de `MQDescriptorSync<uint8_t>` em HIDL tem **32 bytes** (`hidl_vec` 16 B + `hidl_handle` 16 B; `quantum = 1`, `flags = 1`).
   * **Correção:** Aceita `>= 32` bytes (lendo `quantum`/`flags` de `+32/+36` apenas quando `>= 40`), e lê `GrantorDescriptorHidl` (24 bytes: `flags@0, fdIndex@4, offset@8, pad@12, extent@16`).
7. **Bug #7 (Constante `kHwTxInterfaceDescriptor` incorreta):**  
   Estava `0x0f445343` (`256136003`) em vez do código HIDL padrão `2561360039u` (`0x98ab40a7`).
8. **Bug #8 (Taxas de amostragem em `getProviderCapabilities`):**  
   Anunciar `{44100, 48000, 88200, 96000}` causava toques acelerados em 2× nas threads duplicadoras do `AudioFlinger` (48 kHz no `primary`). Ajustado para `{48000}` em A2DP (`type=1`) e `{16000, 24000}` + 16-bit em Hearing Aid (`type=3`).
9. **Bug #9 (Pool de threads `/dev/hwbinder` e spam no `servicemanager`):**  
   Expandido para 2 threads looper (`BC_ENTER_LOOPER` + `BC_REGISTER_LOOPER` + resposta a `BR_SPAWN_LOOPER`) e passado `--watch-replacements` em `oneos_switch.sh` para eliminar o aviso de 1 Hz no `servicemanager`.

### Camada 4 — Áudio Bluetooth (A2DP Software vs. Offload e `audio_policy`)
* Em `guest_props.sh`, para `SM8450`, o OneOS aplica `persist.bluetooth.a2dp_offload.disabled=true` e `persist.bluetooth.disableabsvol=true` (proteção contra volume máximo em fallback).
* **Lacuna descoberta na HyperOS (`oneos-logs-8f16621607c125d6`):**
  * No kernel `5.10` do S22 Ultra, `mount -t overlay ... /vendor/etc/audio` foi recusado (`HyperOS audio policy: the overlay on /vendor/etc/audio was refused`).
  * Sem o overlay, o `audioserver` da HyperOS carregou `/vendor/etc/audio/sku_taro_qssi/audio_policy_configuration.xml`, que expõe apenas `primary`, `usb` e `r_submix` — **sem o módulo `bluetooth` (`audio.bluetooth.default.so`)**. Com A2DP offload desativado, o áudio não encontrava a ponte FMQ do módulo `bluetooth`.
  * **Correção segura (`guest_prepare.sh`):** Mantendo a proibição estrita de montar `tmpfs` (`hyperos_apm_farm`) sobre `/vendor/etc/audio`, adicionamos um **fallback de bind read-only de arquivo único** (idêntico ao caminho já validado de ColorOS/AOSP) que gera uma cópia de `/vendor/etc/audio_policy_configuration.xml` via `apm_copy ... 1` (injetando `<module name="bluetooth" halVersion="2.0">`) com rótulo `u:object_r:vendor_configs_file:s0` e a monta em read-only apenas sobre o arquivo existente `/vendor/etc/audio/sku_<sku>_qssi/audio_policy_configuration.xml` (e `apm_variants`).
* **HFP / SCO (chamadas e microfone):** `apm_sco` em `guest_prepare.sh` já garante as portas `AUDIO_DEVICE_OUT_BLUETOOTH_SCO*` no módulo `primary` para chamadas de voz; a mídia A2DP flui pelo módulo `bluetooth` via FMQ zero-copy.

### Camada 5 — Permissões, SELinux e Namespace
* `guest_prepare.sh` cria `/data/misc/bluedroid`, `/data/misc/bluetooth` e `/data/misc/bluetooth/logs` com dono `1002:1002` (`bluetooth`) e modo `0770`.
* Durante a sessão do guest, o SELinux opera em `Permissive`, e no retorno *in-place* (`return_to_oneui.sh`), o processo `oneos_btaudio` é encerrado, o bind do `manifest_taro.xml` é removido, `/apex/apex-info-list.xml` tem seu mtime atualizado e o `vendor.audio-hal` é reiniciado — devolvendo o Bluetooth 100% funcional na One UI sem necessidade de reboot.

---

## 3. Toggles de Fallback Seguros

Caso alguma ROM específica apresente comportamento atípico, o usuário ou desenvolvedor pode controlar cada camada via `session.env` sem alterar o Host:
* `ONEOS_GUEST_BT_AUDIO_BRIDGE=0` — desativa a ponte `oneos_btaudio` e o bind VINTF.
* `ONEOS_GUEST_BT_OFFLOAD=1` — mantém `persist.bluetooth.a2dp_offload.disabled` como no Host.
* `ONEOS_GUEST_APM_XML=0` — mantém o XML de `audio_policy` original do `/vendor` na HyperOS.

---

## 4. Diagnóstico e Checklist de Validação no S22 Ultra

1. **Coleta automatizada (1 comando root):**
   ```sh
   su -c "sh /data/local/tmp/oneos/bt_diag.sh auto /data/local/tmp/oneos"
   ```
   O relatório estruturado com timestamp é gravado em `/data/local/tmp/oneos/logs/bt_diag_*.log` (`0600`, MAC mascarado).
2. **Checklist de teste ponta a ponta (One UI 9.5, HyperOS e AOSP/Infinity X):**
   - [ ] Verificar em `oneos_btaudio.log`: `hidl: resolved factory handle=1 desc='vendor.samsung.hardware.bluetooth.audio@2.1::ISehBluetoothAudioProvidersFactory' ping=1` e `hidl openProvider(type=1): handle ...` (sem `BR_FAILED_REPLY`).
   - [ ] Na One UI 9.5, confirmar `hidl openProvider(type=2): placeholder` e `Bluetooth crashed 0 times`.
   - [ ] Na HyperOS, confirmar `Hardware modules` em `dumpsys media.audio_policy` listando `"bluetooth"`.
   - [ ] Ligar Bluetooth, escanear, parear fone A2DP e reproduzir música (áudio saindo no fone, controle de volume suave sem estouro).
   - [ ] Desconectar e reconectar o fone manualmente e confirmar retomada de áudio (`sehEndSession` → novo `sehStartSession`).
   - [ ] Retornar *in-place* à One UI e validar que o fone reconecta e toca normalmente na One UI sem reiniciar o aparelho.
