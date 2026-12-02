# Estudo de Viabilidade Técnica: GSIs TrebleDroid (Android 17) no OneOS

> **Escopo:** Diagnóstico técnico, mapeamento arquitetural e análise de esforço vs. retorno (ROI) para expandir o OneOS além das builds baseadas em **MysticGSI**, passando a suportar **GSIs baseadas em TrebleDroid (Android 17 / SDK 37)**.
> **Restrição aplicada:** Somente diagnóstico e planejamento — nenhum script de produção, código do app Android ou workflow GitHub Actions foi alterado.

---

## Sumário Executivo e Veredito

### Veredito Objetivo: **Opção 2 — Viável, mas adiar (focar primeiro nos guests atuais)**

Suportar uma GSI TrebleDroid baseada em Android 17 no OneOS é **tecnicamente viável** para uma imagem **específica e fixada (pinned)** — cerca de **75% a 85%** da infraestrutura de runtime AOSP + Android 17 sobre host Android 16 (`A17_ON_A16`) já existe no repositório graças a **Infinity-X 4.1 (`infinityx-a16`)**, **LineageOS 24** e **PixelOS 17**.

Entretanto, **não é recomendável priorizar essa expansão agora** (e **suportar GSIs TrebleDroid arbitrárias/genéricas escolhidas pelo usuário é arquiteturalmente incompatível** com o modelo de segurança do OneOS), por quatro razões objetivas:

1. **Ecossistema TrebleDroid Android 17 imaturo e fragmentado:** O upstream oficial do TrebleDroid encontra-se essencialmente estagnado desde um pré-release de Android 16 (junho/2025), e o repositório de referência `ponces/treble_aosp` foi **arquivado em 8 de abril de 2026** (parando no Android 16 `android-16.0.0_r2`). As GSIs Android 17 disponíveis hoje dividem-se entre a **GSI oficial do Google** (sem patches Samsung/TrebleDroid) e **forks comunitários divergentes** (ex.: `Doze-off/ProjectInfinity-X_gsi`, `cawilliamson/treble_restlessos`, builds de Telegram), cada um com conjunto distinto de patches `device_phh_treble`, offsets binários e bugs de HAL.
2. **Acoplamento estrutural do OneOS não é ao MysticGSI, mas ao modelo de pinning por build:** O runtime (`switcher/assets/`) tem acoplamento quase zero ao MysticGSI (`0` ocorrências de `mystic` em `switcher/assets/`). O acoplamento real está na arquitetura de segurança do OneOS: toda imagem exige **patch server-side obrigatório** (`services_patched.jar` com guards de proteção ao host, `guards.txt`), **pinning por SHA-256 + offsets ELF** de `vold` → `gvld` e `service.incremental.so` para retorno *in-place* ([make-overlays.sh](file:///home/antigravity/Jacquesdemol/OneOS/scripts/make-overlays.sh#L100-L310)), e **pinning exato de tamanho e SHA-256** no app e no script root ([Images.kt](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/Images.kt#L43-L45), [oneos_root.sh](file:///home/antigravity/Jacquesdemol/OneOS/app-android/app/src/full/assets/root/oneos_root.sh#L1400-L1453)). Cada rebuild de uma GSI comunitária invalida todos esses pins.
3. **TrebleDroid não consegue executar sua camada `phh` de boot no OneOS:** O OneOS nunca executa o `/init` nem os scripts `/system/etc/init/*.rc` do guest ([guest_start.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_start.sh)). Logo, `rw-system.sh`, `phh-on-boot.sh`, `vndk-detect` e `persist.sys.phh.*` **nunca rodam** — e executá-los diretamente violaria o isolamento do `/vendor` do host. Além disso, `phh-su` conflita com o `guest_root` / NeoZygisk do OneOS.
4. **Baixo ROI incremental frente aos guests já existentes:** O OneOS já oferece três guests AOSP/AOSP-like Android 17 funcionais (**LineageOS 24**, **PixelOS 17**, **Infinity-X 4.1 / `infinityx-a16`**), além de **One UI 9.5 (`oneui95-a16`)** e do recém-implementado **ColorOS 17 MVP (`coloros17-a16`)**. Estabilizar câmera, RIL/VoLTE, biometria e térmica nesses sistemas entrega retorno muito maior do que abrir uma frente de manutenção de alto churn para GSIs TrebleDroid A17.

> **Quando reavaliar:** Se/quando surgir uma linha estável e mantida de GSIs TrebleDroid Android 17 (com releases trimestrais previsíveis) **ou** se houver necessidade explícita de **uma única imagem AOSP Vanilla/GApps pinada** como linha de base limpa para depuração. Nesse cenário, o **Roteiro MVP mínimo** na Seção 6 permite validar um primeiro boot em 2 a 4 dias sem afetar os guests atuais.

---

## 1. Comparativo: MysticGSI vs. TrebleDroid GSI (Android 17) no OneOS

| Dimensão | Builds MysticGSI atuais (ex.: Infinity-X / ColorOS / HyperOS) | TrebleDroid GSI (Android 17 / SDK 37) | Impacto no OneOS |
| :--- | :--- | :--- | :--- |
| **Origem e estabilidade** | Port empacotado por mantenedor específico, releases espaçados e previsíveis | Upstream oficial TrebleDroid estagnado (último pré-release A16 em jun/2025; `ponces/treble_aosp` arquivado abr/2026); A17 existe em forks comunitários fragmentados | **Alto (manutenção):** Alto churn de builds e patches divergentes por fork |
| **Formato de distribuição** | Repacotado/servido como `.img.gz` (ext4 raw) para o app | `.img.xz` (frequentemente Android **sparse** ou **EROFS** em builds recentes) | **Médio:** CI ([build-overlays.yml](file:///home/antigravity/Jacquesdemol/OneOS/.github/workflows/build-overlays.yml#L163-L286)) já converte `.xz`/sparse/EROFS → ext4, mas app ([PrepareJob.kt](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/root/src/main/kotlin/com/fahadali/oneos/core/root/PrepareJob.kt#L541-L617)) só aceita `.img.gz` + ext4 raw (`0xEF53`) |
| **Layout de partições** | System-as-root com partições mescladas (`/system/product`, `/system/system_ext`, `/system/mystic/vo`, e `my_*` em ColorOS) | System-as-root A/B (`system.img` único) com `/system/product` e `/system/system_ext` (ou `/product`, `/system_ext` na raiz); **sem `/vendor` nem `my_*`** | **Baixo:** [guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L350-L369) e [L481-L488](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L481-L488) já resolvem ambos os layouts |
| **Variantes (Vanilla vs. GApps)** | Geralmente já trazem GMS (`gmssystem_payload.img`) ou usam injeção FULL (LineageOS 24) | Distribuídas em variantes `vndklite`/`ab` × `vanilla`/`gapps` | **Baixo:** `gapps` funciona via `gmssystem_payload.img`; `vanilla` pode reusar modo `FULL` de [guest_google.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_google.sh#L48-L60) (hoje restrito a `set == lineage`) |
| **Scripts de boot próprios** | Mystic traz overlays/configs estáticos (ex.: `/system/mystic/vo`), mas OneOS não roda `/init` | Depende de `/system/bin/rw-system.sh`, `phh-on-boot.sh`, `init.phh.rc` e `persist.sys.phh.*` | **Alto:** OneOS **nunca** executa `init.rc` do guest; fixes dinâmicos do TrebleDroid ficam inativos |
| **Overlays de hardware** | MysticGSI já inclui overlays `treble-overlay-*.apk` em `/system/product/overlay` | Contém dezenas de `treble-overlay-*.apk` + `TrebleApp` (`me.phh.treble.app`) | **Médio:** Overlays estáticos em `/system/product/overlay` carregam, podendo colidir com `/oem/overlay` do OneOS (mas `/oem` vence por prioridade) |
| **Root embutido** | Sem `phh-su` (usa `guest_root` / NeoZygisk do OneOS) | Muitas variantes incluem `phh-su` / `su` em `/system/xbin` ou `/system/bin` | **Médio:** Conflita com [guest_root](file:///home/antigravity/Jacquesdemol/OneOS/app-android/app/src/full/assets/root/oneos_root.sh#L971) e políticas de isolamento do OneOS; precisa ser mascarado |
| **VNDK / HALs (Host SDK 36 / Kernel 5.10)** | Testado contra vendor HIDL/AIDL Samsung com shims específicos do OneOS | A17 removeu VNDK ≤ v30 e assume crescentemente AIDL HALs (Composer, Audio, Keystore2, RKPD) | **Médio-Alto:** Host `apexd` do One UI 8 ainda fornece `com.android.vndk.v31`, mas HALs HIDL antigos (ex.: `SM-S908E`) sofrem com regressões AIDL-only |
| **Guards & Retorno In-Place** | `services_patched.jar`, `guards.txt`, `vold_patched` → `gvld` pinados por build | Mesma exigência obrigatória; **nenhum binário TrebleDroid A17 está pinado hoje** | **Alto (operacional):** Sem `services_patched.jar` o OneOS recusa o boot; sem pin de `vold`, "Voltar ao One UI" exige reboot completo |

---

## 2. Análise Técnica Detalhada por Eixo

### 2.1. Anatomia das GSIs TrebleDroid (Android 17) vs. MysticGSI

#### A. Estrutura e empacotamento da imagem
A inspeção da imagem MysticGSI de referência (`OneOS_InfinityX_FindX9Ultra.img`, 6,3 GB ext4 raw) e dos scripts do OneOS mostra um fato importante: **no nível do sistema de arquivos, uma GSI TrebleDroid A/B Android 17 é estruturalmente mais simples que um port MysticGSI**.
- O OneOS já espera um único `system.raw` ext4 montado em `$ROOTFS` ([guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L280-L375)).
- [guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L481-L488) já resolve dinamicamente tanto `/system/system_ext` e `/system/product` (padrão GSI A/B) quanto `/system_ext` e `/product` na raiz, além de montar overlay de `/system_ext` quando `bootclasspath.pb` referencia `/system_ext/framework/` ([L350-L369](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L350-L369)).
- A busca por `mystic` em todo o diretório `switcher/assets/` retorna **zero ocorrências**. As únicas menções a `mysticgsi` no repositório inteiro estão em caminhos fallback de ferramentas auxiliares em [make-overlays.sh](file:///home/antigravity/Jacquesdemol/OneOS/scripts/make-overlays.sh#L13) e [L2009](file:///home/antigravity/Jacquesdemol/OneOS/scripts/make-overlays.sh#L2009).

**Onde há diferença real de empacotamento:**
- GSIs TrebleDroid são distribuídas como **`.img.xz`** (LZMA), frequentemente em formato **Android sparse** (`0xED26FF3A`) ou **EROFS** (read-only compressed FS, comum em A16/A17).
- O workflow de CI [.github/workflows/build-overlays.yml](file:///home/antigravity/Jacquesdemol/OneOS/.github/workflows/build-overlays.yml#L163-L286) **já resolve tudo isso no servidor**: detecta `.img.xz`, `.img.gz`, `simg2img` (sparse → raw), `lpunpack` (`super.img`), e converte EROFS → ext4 via `fsck.erofs` + `mke2fs`.
- Porém, o aplicativo Android ([Images.kt](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/Images.kt#L148-L150), [L865](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/Images.kt#L865) e [PrepareJob.kt](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/root/src/main/kotlin/com/fahadali/oneos/core/root/PrepareJob.kt#L541-L617)) faz streaming exclusivamente via `GZIPInputStream` (`.img.gz`), valida o magic ext4 (`0xEF53` no byte `1080`) e recusa qualquer arquivo cujo tamanho/SHA-256 difira dos metadados embutidos em `Images.kt`. Portanto, ou as GSIs são **repacotadas como `.img.gz` ext4 raw** antes da publicação, ou o app precisaria adicionar descompressão XZ + unsparse + reempacotamento (alto custo de CPU/armazenamento no telefone).

#### B. Evolução do Android 17 (Project Treble, VNDK, AIDL HALs, APEX e Linker)
Evidências coletadas diretamente nos logs reais de sessão do **Galaxy S22 Ultra (`SM-S908E`, `s-ultra-8450`, One UI 8 SDK 36, kernel 5.10, `infinityx41-findx9u`)** em `/tmp/oneos-logs-10f5fa8df4ce01be`:
- **VNDK depreciado, mas mitigado pelo host `apexd`:** Os logs do `nativeloader` já exibem `InitVndkspLibrariesProduct: VNDK is deprecated with product`. Mesmo com o Android 17 removendo snapshots VNDK ≤ v30 e depreciando VNDK em favor de bibliotecas vendor auto-contidas, no OneOS o `/vendor` e o `apexd` são do **host Samsung**. No S22 Ultra (vendor API 31/32), o próprio host fornece `/apex/com.android.vndk.v31`, e [guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L1718-L1735) (`VNDK_NEED` / `vndk_fragment()`) já injeta `<vendor-ndk><version>$VNDK_NEED</version></vendor-ndk>` no fragmento VINTF do guest.
- **Limitação do kernel 5.10 com `overlayfs`:** Em aparelhos mais antigos (ex.: `SM-S908E`, kernel 5.10), montagens overlayfs sobre certos trees falham com `Operation not supported on transport endpoint`; [guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L1912-L1960) já contorna isso via árvores de bind-mount (`farm_dir`), e o mesmo se aplica a uma GSI TrebleDroid.
- **Linker namespaces e APEXs:** O Android 17 introduziu/alterou módulos APEX críticos (`npumanager`, `webapp`, `telephonycore`, `conscrypt`, `profiling`, `uprobestats`, `os.statsd`, etc.) e símbolos nativos de tethering (`tethering_connectivity_native_a17.so`). O OneOS já patcha `/linkerconfig/ld.config.txt` em [guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L8238-L8320) e extrai os `*_payload.img` diretamente da imagem via [make-overlays.sh](file:///home/antigravity/Jacquesdemol/OneOS/scripts/make-overlays.sh). Isso funcionará para GSIs TrebleDroid desde que os payloads sejam gerados por build no CI.
- **Atrito real — HIDL vendor (host) vs. AIDL HALs (GSI A17):** Dispositivos como o `SM-S908E` usam HALs HIDL legados para Composer, Audio, Camera e Biometrics. Forks A17 baseados em TrebleDroid já precisaram de correções específicas para inicialização de AIDL Composer, máscara de entrada estéreo legada (`0x3`), `rkpd` IRPC e travamentos de binder no `keystore2`. No OneOS, `surfaceflinger`, áudio BT (`oneos_btaudio`), RIL (`libsec-ril-patch.sh`) e BPF (`oneos_bpf_ringbuf`) já têm pontes próprias, mas **cada fork TrebleDroid pode introduzir chamadas AIDL-only não tratadas**, especialmente em áudio, biometria e câmera.

#### C. Comportamento dos patches `phh` / TrebleDroid e Overlays no ambiente Guest
Este é um dos maiores pontos de divergência arquitetural:
- **Scripts `phh` não executam:** No boot nativo de uma GSI TrebleDroid, o `init` executa `/system/etc/init/init.phh.rc`, que dispara `/system/bin/rw-system.sh` e `phh-on-boot.sh` para: detectar o fabricante/SoC, aplicar `resetprop`/`setprop` (`persist.sys.phh.*`), bind-montar overlays/configs sobre `/vendor` (ex.: `audio_policy_configuration.xml`, brilho, RIL, IMS, FP under-display) e ajustar permissões. No OneOS, [guest_start.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_start.sh) sobe apenas daemons selecionados (`surfaceflinger`, `bootanimation`, `vold`, `idmap2d`, `zygote64`, `adbd`) dentro do mount namespace sobre o `init` do host. **Nada em `/system/etc/init/` roda.**
- **Não é seguro rodar `rw-system.sh` no OneOS:** `rw-system.sh` tenta `mount --bind` sobre `/vendor/*` e modifica propriedades globais. Isso colide diretamente com a política de isolamento de `/vendor` do OneOS (`host_part_mounts` em [guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L33-L36)) e pode corromper o estado do host ao retornar para o One UI.
- **Overlays estáticos em `/system/product/overlay`:** GSIs TrebleDroid trazem dezenas de `treble-overlay-*.apk`. Curiosamente, o OneOS já convive com parte deles (porque builds MysticGSI também empacotam overlays TrebleDroid):
  - [guest_props.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_props.sh#L1019-L1033) já detecta `/system/product/overlay/treble-overlay-NightMode.apk` para habilitar Night Light.
  - [make-overlays.sh](file:///home/antigravity/Jacquesdemol/OneOS/scripts/make-overlays.sh#L1020-L1082) documenta explicitamente a ordem de prioridade de RROs estáticos no guest: `system_ext < product < vendor < oem`. Assim, os RROs do OneOS montados em `/oem/overlay` ([guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L4134-L4275)) têm precedência sobre `treble-overlay-*.apk` em `/system/product/overlay` — **a menos que** a GSI inclua um arquivo `overlay/config/config.xml` reordenando partições (verificação já feita em [make-overlays.sh](file:///home/antigravity/Jacquesdemol/OneOS/scripts/make-overlays.sh#L1075-L1080)).
  - **Risco real:** Overlays TrebleDroid ativados via `ro.vendor.product.*` ou overlays estáticos genéricos (ex.: brilho, recorte de câmera/cutout, `config_enableAutoBrightness`, `telephony_injection`) podem conflitar com os overlays calibrados por modelo do OneOS (`OneOSBrightnessRange.apk`, `OneOSFoldCutout.apk`, `OneOSPixelStatusBar.apk`, `OneOSPhoneInjection.apk`) e exigir filtragem seletiva em `guest_prepare.sh`.
- **TrebleApp (`me.phh.treble.app`):** Sem os triggers `init.phh.rc`, a maioria dos toggles do Treble Settings (que apenas gravam `persist.sys.phh.*` esperando um `on property:` no `init` do guest) **não terá efeito algum** e poderá confundir o usuário; o ideal seria ocultá-lo ou desativá-lo no guest.

#### D. SELinux & Permissões
- **Política do kernel é sempre a do host Samsung:** O OneOS não carrega a `sepolicy` embutida na GSI; a sessão roda com o kernel em modo *permissive*, mas o kernel **continua rejeitando com `EINVAL`** qualquer contexto/domínio inexistente na política do host durante `selinux_android_setcontext`.
- **Mitigação existente:** [guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L4395-L4475) já lê todos os arquivos `*.cil` do host, comenta automaticamente linhas de `seapp_contexts` que referenciam tipos desconhecidos no host e remapeia domínios Android 17 `*_36` (`platform_app_36`, `priv_app_36`, etc.) para seus domínios base quando `A17_ON_A16=1`.
- **`neverallow`:** Restrições `neverallow` são verificadas em tempo de compilação da ROM, não em runtime. O risco real em runtime não é `neverallow`, mas sim:
  1. Domínios exclusivos do TrebleDroid (`phhsu_daemon`, `treble_app`, `su`) ausentes na política do host (filtrados pelo sanitizador de `seapp_contexts`, fazendo o serviço falhar se depender de transição de domínio).
  2. **`phh-su` / binário `su` da GSI:** Deve ser explicitamente ocultado/mascarado no `guest_prepare.sh` para não conflitar com `guest_root` / NeoZygisk nem criar vetor de escape de privilégio no namespace do guest.

---

### 2.2. Acoplamento Atual do OneOS e Sinergia com Infinity-X (Android 17)

#### Onde o OneOS realmente está acoplado (e o que precisaria mudar)

| Componente | Arquivo / Referência | Acoplamento identificado | Alteração necessária para TrebleDroid A17 |
| :--- | :--- | :--- | :--- |
| **Detecção `A17_ON_A16`** | [guest_prepare.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_prepare.sh#L504-L523), [guest_props.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_props.sh#L1958-L1984) | `A17_ON_A16=1` só dispara para `ro.build.version.oneui=`, `INFINITYX_A16_IMAGE=1` (`ro.infinity.*` / set `infinityx-a16`) ou `COLOROS_A16_IMAGE=1` | Generalizar para qualquer guest SDK 37 em host SDK 36 cujo set pertença à matriz A17-on-A16 (ex.: flag explícita ou detecção por SDK + `guards.txt`) |
| **Detecção AOSP SysUI** | [oneos_switch.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/oneos_switch.sh#L2626-L2644) | `GUEST_OPLUS=0`, `GUEST_MIUI=0` → `GUEST_AOSP_SYSUI=1` por padrão | **Já funciona nativamente** para GSIs AOSP puras |
| **Injeção de GMS (Vanilla)** | [guest_google.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_google.sh#L48-L60) | Modo `FULL=1` (empresta GMS/Play Store/GSF do One UI) está hardcoded para `"set": "lineage"` | Expandir condição para aceitar sets TrebleDroid Vanilla (ou detectar ausência de `gmssystem_payload.img` + ausência de GMS embutido) |
| **Identificação de dados (`data_family`)** | [oneos_root.sh](file:///home/antigravity/Jacquesdemol/OneOS/app-android/app/src/full/assets/root/oneos_root.sh#L917-L958) | `image_family()` e `data_family()` checam pacotes fixos (`net.pixelos.ota`, `com.infinity.updater`, `org.lineageos.updater`, etc.) | Adicionar família (ex.: `trebledroid` / `aosp`) e marcador em `packages.xml` (ex.: `me.phh.treble.app` ou fallback controlado) |
| **Segurança e integridade no boot** | [oneos_switch.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/oneos_switch.sh#L171-L249) | Exige `services_patched.jar`, `guards.txt`, `files.sha256` e `system.raw.id` com tamanho + SHA-256 exatos | **Inviolável:** toda GSI precisa passar por `make-overlays.sh` para gerar `services_patched.jar` + `guards.txt` |
| **Pinning de `vold` (`gvld`)** | [make-overlays.sh](file:///home/antigravity/Jacquesdemol/OneOS/scripts/make-overlays.sh#L100-L310), [new-guest-systems.md](file:///home/antigravity/Jacquesdemol/OneOS/docs/new-guest-systems.md#L50-L61) | Tabela `BUILDS` fixa SHA-256 e offsets de instrução de `vold` e `service.incremental.so` por build | Sem adicionar cada build GSI à tabela, o guest boota, mas **"Voltar ao One UI" força reboot total do telefone** |
| **Catálogo e ingestão no App** | [Images.kt](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/Images.kt#L13-L150), [PackageSets.kt](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/model/src/main/kotlin/com/fahadali/oneos/core/model/PackageSets.kt), [PrepareJob.kt](file:///home/antigravity/Jacquesdemol/OneOS/app-android/core/root/src/main/kotlin/com/fahadali/oneos/core/root/PrepareJob.kt#L541-L617) | `SystemFamily`, `ImageRef` (`gzBytes`/`gzSha256`/`rawBytes`/`rawSha256`), streaming `.img.gz` + ext4 raw | Requer repacote `.img.gz` + entrada pinada por imagem/set, **ou** mudança arquitetural pesada no `PrepareJob.kt` (não recomendada) |
| **Workflow de build de overlays** | [.github/workflows/build-overlays.yml](file:///home/antigravity/Jacquesdemol/OneOS/.github/workflows/build-overlays.yml#L163-L286) | Já suporta `.img.xz`, `simg2img`, `lpunpack` e conversão EROFS → ext4 | Apenas adicionar entrada de build/set no workflow quando uma GSI específica for selecionada |

#### Sinergia com Infinity-X (Android 17), LineageOS 24 e PixelOS 17
A sinergia é **muito alta (~75–85% de reaproveitamento direto)**:
- **Runtime AOSP já maduro:** `LineageOS 24` (`SET_LINEAGE`) e `PixelOS 17` (`SET_PIXELOS`) em [oneos_root.sh](file:///home/antigravity/Jacquesdemol/OneOS/app-android/app/src/full/assets/root/oneos_root.sh#L173-L175) provam que o OneOS já consegue bootar imagens AOSP sem frameworks proprietários OEM (`oplus-services`, `miui-services`, `vivo-services`).
- **Patches Android 17 em host Android 16 (`infinityx-a16`) já validados em hardware real (`SM-S908E`):**
  - `a16_adbd_wifi_legacy.py`, `a16_lmkd_procprio.py`, `a16_call_listener_stub.py`, `a16_connectivity_compat.py`, `a16_boot_phase_attribution.py`
  - `guest_fp_no_virtualhal.py`, `guest_no_sw_hotword.py`, `guest_storage_bridge.py`
  - `a16_camera.py` (**Opção A — Camera2 AOSP / Aperture / GCam**, `framework_patched_oneui8.jar` / `framework_patched_oneui85.jar`)
  - `oneos_bpf_ringbuf`, `tethering_connectivity_native_a17.so`, payloads APEX extras do A17 (`npumanager`, `webapp`, `telephonycore`, `conscrypt`, `profiling`, `uprobestats`, etc.)
  - `oneos-telephony.jar` + `OneOSPhoneInjection.apk` (polling de sinal AOSP em [make-overlays.sh](file:///home/antigravity/Jacquesdemol/OneOS/scripts/make-overlays.sh#L1005-L1085))
  - Controle térmico `siop_level` e modo `FULL` de GMS ([guest_google.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_google.sh#L48-L60)).

> **Ponto crítico sobre `make-overlays.sh`:** Como GSIs TrebleDroid frequentemente compilam `services.jar` e `framework.jar` a partir de AOSP limpo (ou Lineage/Infinity-X) com patches `phh` aplicados no Java (ex.: `DisplayPowerController`, `LightsService`, `FingerprintService`, `Telephony`), alguns patchers Smali/bytecode do OneOS que assumem assinaturas exatas de métodos AOSP podem exigir ajustes pontuais por fork.

---

## 3. Matriz de Riscos por Subsistema

| Subsistema | Probabilidade de quebra | Severidade | Causa técnica e mitigação |
| :--- | :---: | :---: | :--- |
| **Boot / Zygote / `system_server`** | Média | Alta | `A17_ON_A16` hoje não dispara para GSIs genéricas; assinatura de métodos em `services.jar` alterados por patches `phh` podem falhar no `make-overlays.sh` (fail-closed, não gera build quebrada). |
| **Retorno In-Place ("Voltar ao One UI")** | **Alta** | Média | Sem pin de SHA-256 + offsets ELF de `vold`/`service.incremental.so` por build em `make-overlays.sh`, o retorno cai no failsafe de **reboot completo**. |
| **Display / Brilho / SurfaceFlinger** | Média | Média | Overlays TrebleDroid em `/system/product/overlay` podem conflitar com brilho/cutout/VRR; `persist.sys.phh.backlight.*` não roda porque `rw-system.sh` não executa. |
| **RIL / Dados Móveis / VoLTE (IMS)** | Média-Alta | Alta | `libsec-ril-patch.sh` e `oneos-telephony.jar` cobrem dados e sinal básico; porém VoLTE/IMS em GSIs TrebleDroid depende de `phh-ims` / props `persist.sys.phh.ims.*` inativos no OneOS. |
| **Áudio / Bluetooth** | Média | Média | `oneos_btaudio` cobre BT A2DP/SCO em hosts HIDL; forks A17 que removem compatibilidade de áudio HIDL ou alteram `AudioPolicy` podem perder áudio em chamadas/BT. |
| **Câmera** | Baixa-Média | Média | Reaproveitando `a16_camera.py` (Opção A — Camera2 AOSP/GCam via `framework_patched_oneui8*.jar`), expectativa é similar ao `infinityx-a16`, mas dependente do `CameraManager` da GSI não divergir do AOSP 17 padrão. |
| **Biometria / Keystore2 / RKPD** | Alta | Média-Alta | Em hosts One UI 8 (`SM-S908E`, HIDL), GSIs A17 sofrem frequentemente com travamentos de `keystore2` / `rkpd` e incompatibilidade de fingerprint UDPS sem os hooks de `rw-system.sh`. |
| **Root / Isolamento de Segurança** | Média | **Alta** | Presença de `phh-su` ou scripts `rw-system` na GSI pode conflitar com `guest_root`/NeoZygisk ou enfraquecer o isolamento do host se não neutralizados em `guest_prepare.sh`. |
| **Manutenção Contínua (Churn)** | **Muito Alta** | Alta | Cada atualização de GSI comunitária muda hashes de `system.raw`, `services.jar`, `vold`, `service.incremental.so` e APEXs, exigindo novo ciclo completo de CI + revisão de offsets + atualização do app. |

---

## 4. Análise de Esforço, Custo de Manutenção e ROI

### Cenário A — Suporte a **1 GSI TrebleDroid Android 17 específica e pinada** (ex.: 1 build AOSP Vanilla ou GApps escolhida a dedo)
- **Esforço inicial (MVP bootável):** **Baixo a Médio (~2 a 4 dias)**
  - Generalizar gate `A17_ON_A16` em `guest_prepare.sh` e `guest_props.sh`.
  - Neutralizar `phh-su`, ocultar `me.phh.treble.app` e filtrar overlays TrebleDroid conflitantes em `guest_prepare.sh`.
  - Expandir `guest_google.sh` (`FULL=1`) se a imagem for Vanilla.
  - Rodar `make-overlays.sh` (via `build-overlays.yml`) sobre a imagem convertida para `.img.gz` ext4, validar patchers de `services.jar`/`framework.jar` e, opcionalmente, adicionar pin de `vold` (`gvld`) para retorno in-place.
  - Adicionar 1 `ImageRef` + 1 `PackageSet` + `data_family()` + teste unitário.
- **Custo de manutenção contínua:** **Médio** — cada atualização da GSI exige re-repacote `.img.gz`, nova rodada de `make-overlays.sh`, novo pin de `vold` e bump de SHA-256 em `Images.kt` e `oneos_root.sh`.
- **ROI atual:** **Baixo** — sobrepõe-se quase inteiramente ao que **LineageOS 24**, **PixelOS 17** e **Infinity-X 4.1 (`infinityx-a16`)** já entregam no OneOS, porém com menos maturidade upstream (ecossistema TrebleDroid A17 fragmentado).

### Cenário B — Suporte genérico a **"qualquer GSI TrebleDroid Android 17" escolhida pelo usuário**
- **Esforço inicial:** **Muito Alto (semanas)**
  - Exigiria patcher on-device (rodar `apktool`/smali/dex + verificação de guards no celular, sem garantia de sucesso) ou um serviço externo sob demanda; suporte a `.img.xz` + `simg2img` + conversão EROFS → ext4 dentro do app (`PrepareJob.kt`); disassembler/patcher dinâmico de `vold` → `gvld`.
- **Risco de segurança:** **Inaceitável** — flexibilizar `guards.txt`, `files.sha256` ou `services_patched.jar` comprometeria diretamente a proteção contra um guest tocar partições/dados reais do host One UI.
- **ROI:** **Negativo.**

---

## 5. Decisão Recomendada

**Adotar a Opção 2: Viável, mas adiar (focar primeiro nos guests atuais).**

**Justificativa objetiva:**
1. O OneOS já possui cobertura excelente em Android 17 (AOSP limpo com LineageOS 24, AOSP com extras em PixelOS 17 e Infinity-X 4.1 `infinityx-a16`, One UI 9.5 `oneui95-a16` e ColorOS 17 MVP `coloros17-a16`).
2. O upstream TrebleDroid para Android 17 ainda não convergiu para uma base estável e amplamente mantida após o arquivamento de `ponces/treble_aosp` em abril de 2026.
3. Investir agora em **testes em hardware real e estabilização dos guests A17 já integrados** (`coloros17-a16` MVP e `infinityx-a16` diário — câmera, áudio/BT, RIL/IMS, térmica e retorno in-place) traz retorno imediato muito superior sem adicionar débito de manutenção.

---

## 6. Roteiro MVP Mínimo Opcional (Somente se Decidir Testar 1 GSI Pinada)

Caso queira, no futuro (ou em uma branch experimental), validar um **primeiro boot** de **uma única GSI TrebleDroid Android 17 pinada** sem tocar nem arriscar os guests atuais:

1. **Seleção e normalização da imagem (fora do telefone):**
   - Escolher **uma** build específica de GSI TrebleDroid A17 `arm64-ab` (preferencialmente `vanilla` ou `gapps` sem `vndklite`, sem `su` se disponível).
   - No pipeline CI (reaproveitando [.github/workflows/build-overlays.yml](file:///home/antigravity/Jacquesdemol/OneOS/.github/workflows/build-overlays.yml#L163-L286)), converter `.img.xz` / sparse / EROFS → ext4 raw (`system.raw`) e gerar `.img.gz` + hashes (`gzBytes`, `gzSha256`, `rawBytes`, `rawSha256`).
2. **Dry-run do `make-overlays.sh` (validação sem alterar runtime):**
   - Rodar `scripts/make-overlays.sh` sobre a imagem ext4 para verificar imediatamente quais patchers (`services_patched.jar`, `framework_patched.jar`, `framework_patched_oneui8.jar`, `telephony-common_patched.jar`, `oneos-telephony.jar`, payloads APEX) aplicam limpo e quais falham por divergência de assinatura Smali.
   - *Primeiro boot pode pular o pin de `vold` (`gvld`)* — aceitar retorno via reboot até o boot estabilizar.
3. **Isolamento mínimo no `guest_prepare.sh` / `guest_props.sh` (atrás de flag/set dedicado):**
   - Liberar `A17_ON_A16=1` para o set experimental (ex.: `trebledroid17-a16`).
   - Mascarar `/system/xbin/su`, `/system/bin/phh-su` (se presentes) e ocultar `me.phh.treble.app` para evitar conflitos com `guest_root` e toggles mortos.
   - Checar se `/system/product/overlay` contém `config/config.xml` ou overlays de brilho/cutout/telefonia conflitantes com `/oem/overlay`.
   - Se a variante for `vanilla`, habilitar `FULL=1` em [guest_google.sh](file:///home/antigravity/Jacquesdemol/OneOS/switcher/assets/guest_google.sh#L51) para o set experimental (ou testar primeiro sem GMS com `ONEOS_GUEST_GMS=0`).
4. **Registro isolado (tester-only, sem expor para todos os usuários):**
   - Registrar o set atrás de `ONEOS_A17_ON_A16=1` (mesmo padrão seguro de `infinityx-a16` e `coloros17-a16` em [oneos_root.sh](file:///home/antigravity/Jacquesdemol/OneOS/app-android/app/src/full/assets/root/oneos_root.sh#L814-L822)), adicionar identificador em `data_family()` e testar via ADB/sessão de diagnóstico coletando `oneos-logs` antes de qualquer exposição no app de produção.
