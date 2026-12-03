# Estudo Técnico — Estado Residual do Guest após Retorno à One UI e Viabilidade de Reentrada Rápida

> **Escopo e Restrição de Execução:** Diagnóstico arquitetural estritamente *read-only* sobre o repositório `OneOS` (commit `9e28588`) e evidências reais de execução em dispositivo (`oneos-logs-4be047d8051d4114`, `oneos-logs-9d5509dc3159d10f`, `oneos-logs-f3d6b829000cf2e9`, `oneos-logs-10f5fa8df4ce01be`). Nenhum script, código do app ou workflow foi alterado.

---

## Sumário Executivo

A investigação do código-fonte e dos logs reais revela uma conclusão central contraintuitiva que muda completamente a premissa do problema:

1. **Nenhum processo do Guest OS permanece vivo após um retorno *in-place* bem-sucedido.** O script `switcher/assets/return_to_oneui.sh` (`L233-421`, `L912-972`, `L1073-1082`, `L1254-1273`) extermina com `SIGKILL` **100% dos processos do guest** (`system_server`, `zygote64`, `surfaceflinger`, `gvld`, `audioserver`, apps e *keepers*) e valida no **Gate B** que a contagem de processos no mount namespace ou rootfs do guest é exatamente **zero** — caso contrário, aciona `failsafe()` e força `reboot` imediato do aparelho.
2. **O OneOS já foi desenhado originalmente para permitir múltiplas sessões no mesmo boot**, e os logs reais provam que isso funciona quando o teardown fecha sem resíduos: no mesmo boot de kernel (`boot_reason: reboot,lpm`, `vold` PID `1110`), a sessão `4be047d8051d4114` iniciou em `uptime 2895s`, retornou *in-place* à One UI e, **11 horas depois sem reiniciar o aparelho** (`uptime 43280s`), a sessão `9d5509dc3159d10f` iniciou normalmente.
3. **Por que então o app exibe `"Part of the last session is still running. Restart, then open OneOS."` e bloqueia a volta?**
   Porque a UI do app (`Plain.kt:195-207, 462-480`) traduz **qualquer falha estrutural de estado residual** (`R_STAGE_RUNNING`, `R_STAGE_MOUNTED`, `R_STAGE_BRIDGE`) para essa mesma frase amigável. Na prática, o bloqueio **não vem de um Guest OS "suspenso em background"**, mas sim de **5 vazamentos/assimetrias específicas de estado residual**:
   * **Loop devices órfãos em `/sys/block/loop*/loop/backing_file`** (`return_to_oneui.sh:1002-1009` faz `losetup -d 2>/dev/null` logo após `umount -l` assíncrono e **não verifica** se sobrou algum loop preso a `$STAGE/...`, enquanto `status.list:122` + `StageStatus.kt:200` bloqueiam a UI se restar **qualquer** arquivo de `$STAGE/`, incluindo `oneos_frp.img`, `*_payload.img` ou `system.raw`);
   * **Mounts propagados para mount namespaces privados** de processos da One UI/root (`mnt:[4026531840]`, apps com namespace isolado, daemons de módulos root/Termux) quando algum `umount` falha ou o shell do gerenciador de root roda fora do namespace esperado (`status.list:107-108`);
   * **Retenção *fail-closed* de `persist_session.active` no mesmo `boot_id`** quando qualquer escrita do `resetprop` falha em `guest_props.sh:2482-2490` (`return_to_oneui.sh:1121` apenas registra `WARNING` e sobe a One UI, deixando o app permanentemente travado em `R_STAGE_RUNNING`);
   * **Exaustão física da memória de propriedades (`/dev/__properties__`)** após repetidas sessões ou troca entre ROMs diferentes no mesmo boot (`oneos_switch.sh:340-386`, `Plain.kt:470-474`);
   * **Trava `session_this_boot` (`oneos_root.sh:1812-1835, 1975-1980`)** para operações de troca/remoção/reset de stage quando `persist_session.active` ou `guest_props.boot` persistem.
   * Adicionalmente, há um **vazamento real de processo host-side**: o daemon `oneos_wdog_feeder.sh` (`guest_prepare.sh:210-271`) **nunca é encerrado** no retorno *in-place*, permanecendo vivo na One UI em loop de `sleep 2` por horas (`watchdog_feeder.log`).
4. **Veredito Estratégico:**
   * **Caminho A (Hot-Switch / Suspend-Resume real mantendo o Guest congelado em RAM):** **INVIÁVEL / IMPEDITIVO ARQUITETURAL E DE SEGURANÇA** na arquitetura de kernel/serviços compartilhados do OneOS (conflito insolúvel no `servicemanager` único, HALs exclusivos de display/áudio/câmera/RIL, bridges `/data/*` únicas para `installd`/`artd`, socket `/dev/socket/zygote` e pressão severa de 6–9 GB de RAM).
   * **Caminho B (Teardown Limpo Determinístico sem Reboot) combinado com Warm-Stage (Cache Persistente em Disco sem Processos Vivos):** **TOTALMENTE VIÁVEL, SEGURO E DE ALTO RETORNO (RECOMENDADO)**. Elimina os falsos bloqueios de `"still running"` e permite reentrar no guest em **~25–35 segundos** sem reiniciar o telefone e sem violar o isolamento da One UI.

---

## 1. Raio-X do Ciclo de Vida Atual

### 1.1. Diagrama Ponta a Ponta (`Boot do Guest` → `Retorno In-Place` → `Estado Residual` → `Bloqueio`)

```mermaid
flowchart TD
    subgraph P1["1. Launch & Preflight (One UI ativa)"]
        A1["App: SwitchGates.check() + status.list<br/>(Gates.kt:634, StageStatus.kt:200)"] --> A2["oneos_root.sh: do_launch()<br/>idle_or_refuse launch (L1076, L1633)"]
        A2 --> A3["nsenter -t 1 -m -> oneos_switch.sh<br/>Preflight: mounts, bridges, pa_free(/dev/__properties__) (L315-390)"]
        A3 --> A4["return_to_oneui.sh baseline (L950)<br/>Salva APEXes, mounts, init services, SELinux"]
    end

    subgraph P2["2. Parada da One UI & Entrada no Guest"]
        B1["guest_props.sh snapshot-persist (oneos_switch.sh:1337)<br/>Cria persist_session.active (boot_id atual)"] --> B2["oneos_switch.sh [4b/6] (L1562-1675)<br/>SIGSTOP surfaceflinger (gap splash)<br/>ctl.stop zygote + audioserver + framework One UI"]
        B2 --> B3["guest_prepare.sh [5/6]<br/>Inicia oneos_wdog_feeder.sh (L214)<br/>losetup -r system.raw + ~31 *_payload.img (L7867)<br/>Monta $STAGE/rootfs + bridges /data/* (bridges.sh)"]
        B3 --> B4["guest_props.sh add (guest_prepare.sh:10128)<br/>Cria guest_props.boot + loop oneos_frp.img (L153, L259)<br/>Injeta ~450 props em /dev/__properties__"]
        B4 --> B5["unshare -m -> guest_start.sh (oneos_switch.sh:2580)<br/>pivot_root $STAGE/rootfs (L14)<br/>Reinicia composer + sobe gvld, SF, audioserver, zygote_exec"]
    end

    subgraph P3["3. Retorno In-Place à One UI (return_to_oneui.sh)"]
        C1["[1/4] Mata supervisores, watchers e guest zygote/system_server<br/>5 passes de SIGTERM/SIGKILL em $GUEST_NS e $GUEST_DEV (L233-421)"] --> C2["[2/4] Remove bridges /data/* e bind de /dev/socket/zygote<br/>umount -l em $STAGE/rootfs (L490-615)"]
        C2 --> C3["[3/4] Varre /proc/*/mountinfo (outros namespaces) com umount -l (L933-979)<br/>losetup -d nos loops de $STAGE/* SEM checar sobras (L1002-1009)<br/>Gate A: valida dm-verity/loops dos APEXes da One UI via O_DIRECT (L1015-1055)"]
        C3 --> C4["[4/4] guest_props.sh remove + restore-persist (L1119-1122)<br/>Blanking de props (<92B), restaura /data/property<br/>Reinicia composer, SF, HALs, setenforce 1, ctl.start zygote (L1150-1285)"]
        C4 --> C5["Gate B (0 proc guest) -> Unlock User 0 -> Gate C (+30s)<br/>Grava return_inplace.done (L1272-1364)"]
    end

    subgraph P4["4. Estado Residual & Bloqueio na Nova Tentativa"]
        D1["Resíduos que sobrevivem:<br/>1) Loop preso em /sys/block/loop*/backing_file (pós umount -l)<br/>2) Mount em namespace self/privado<br/>3) persist_session.active se resetprop falhou<br/>4) Slots gastos em /dev/__properties__<br/>5) Daemon oneos_wdog_feeder.sh vivo (sleep 2)"] --> D2["Usuário abre o App OneOS na One UI<br/>status.list coleta stage.mounts, stage.loops, stage.session"]
        D2 --> D3{"StageStatus.sessionActive?<br/>mounts != empty || loops != empty || persistActive"}
        D3 -- "Sim" --> D4["SwitchGates.ID_STAGE falha:<br/>R_STAGE_MOUNTED / R_STAGE_BRIDGE / R_STAGE_RUNNING<br/>Plain.kt:203 -> 'Restart your phone first:<br/>Part of the last session is still running.'"]
        D3 -- "Não, mas pa_free < PA_NEED" --> D5["oneos_switch.sh:385 recusa no preflight:<br/>'One UI property space is nearly full'<br/>Plain.kt:471 -> 'Restart your phone first'"]
    end

    P1 --> P2 --> P3 --> P4
```

### 1.2. Mapeamento Exato de Arquivos e Funções no Ciclo de Vida

| Etapa | Arquivo e Linhas | O que acontece exatamente |
| :--- | :--- | :--- |
| **Gate de UI (App)** | `app-android/app/src/full/assets/root/status.list` (`L102-134`)<br>`app-android/core/root/.../StageStatus.kt` (`L194-210`)<br>`app-android/core/model/.../Gates.kt` (`L634-656`)<br>`app-android/core/model/.../Plain.kt` (`L195-207`) | O app executa `status.list` via root shell e preenche `mounts`, `bridges`, `loops` e `persistActive`. Se qualquer um estiver ativo, `SwitchGates.ID_STAGE` bloqueia o botão **Switch** com `FixAction.NONE` e mostra `"Part of the last session is still running. Restart, then open OneOS."`. |
| **Launch Root** | `app-android/app/src/full/assets/root/oneos_root.sh` (`L1038-1085`, `L1596-1735`) | `do_launch()` chama `idle_or_refuse launch` (`L1633`), verifica `persist_session.active` (`L1634`), move o shell para `/sys/fs/cgroup/cgroup.procs` (`L1713`), entra no mount namespace do `init` (`nsenter -t 1 -m`, `L1717`) e aguarda até 90s pelo veredito do preflight em `takeover_app.log` (`switch_verdict`, `L1581-1594`, `L1730`). |
| **Preflight do Switch** | `switcher/assets/oneos_switch.sh` (`L17-420`, `L949-957`) | Verifica integridade SHA-256 (`files.sha256`, `system.raw.id`), ausência de mounts em `$STAGE/` (`L315-316`), ausência de bridges em `/data/*` (`L317-320`), bytes livres em `/dev/__properties__` (`pa_free`, `L340-390`) e captura o snapshot de referência `return_to_oneui.sh baseline` (`L950`). |
| **Takeover da One UI** | `switcher/assets/oneos_switch.sh` (`L1337`, `L1562-1675`) | Grava `persist_session.active` + `persist_props.snapshot` (`guest_props.sh snapshot-persist`), congela o `surfaceflinger` da One UI no splash (`SIGSTOP`), para o `zygote` e `audioserver` da One UI e mata `system_server` + processos de apps/serviços do host que usam `/data` ou HALs exclusivos. |
| **Preparação do Stage** | `switcher/assets/guest_prepare.sh` (`L210-271`, `L7585-7895`, `L10050-10140`)<br>`switcher/assets/bridges.sh` (`L19`) | Inicia `oneos_wdog_feeder.sh` (`L214`); anexa `system.raw` (`losetup -r`) e ~31 `*_payload.img` de APEXes (`L7867`); monta `$STAGE/rootfs`; faz `mount --bind` das 14 árvores de `/data/*` (`app`, `user`, `user_de`, `data`, `media`, `dalvik-cache`, `resource-cache`, etc.) para `$STAGE/data/*`; chama `guest_props.sh add` (`L10128`) e faz self-bind sobre `/dev/socket/zygote*`. |
| **Namespace do Guest** | `switcher/assets/oneos_switch.sh` (`L2580`)<br>`switcher/assets/guest_start.sh` (`L12-137`, `L268-415`, `L1181-1600`) | Cria um mount namespace isolado (`unshare -m`), torna `/` `rprivate`, executa `pivot_root . postinstall` (`L14`), desmonta `/postinstall` e views `/mnt`/`/storage` do host (`L81-103`), reinicia o display `composer` (`L314-319`), inicia `gvld` (guest `vold`), `surfaceflinger` do guest, `audioserver` do guest e `zygote_exec`. |
| **Retorno In-Place** | `switcher/assets/return_to_oneui.sh` (`L233-1399`) | Mata todos os processos do guest (`[1/4]`), desfaz bridges `/data/*` e socket do zygote (`[2/4]`), limpa mounts do stage em outros namespaces e solta loops (`[3/4]` + **Gate A**), restaura propriedades e reinicia serviços da One UI em `Enforcing` (`[4/4]` + **Gate B** + **Gate C**). |

---

## 2. Respostas Diretas às 4 Perguntas de Investigação

### Pergunta 1: O que exatamente está rodando (ou travado) após voltar à One UI?

**Resposta direta:** **Zero processos do Guest OS continuam vivos.** O bloqueio de `"Part of the last session is still running"` **não** significa que o framework ou apps do guest continuam executando em background; ele representa **resíduos de kernel/mounts/loops/flags de teardown parcial** (somados a um daemon host-side de watchdog esquecido vivo).

#### 1.1. Processos do Guest OS: 100% encerrados (comprovado em código e logs)
* Em `switcher/assets/return_to_oneui.sh`, a função `guest_pids()` (`L367-382`, reforçada em `L912-932`) identifica qualquer processo cujo mount namespace seja `$GUEST_NS` (`$STAGE/guest_mntns`) ou cujo dispositivo raiz `/` em `/proc/<pid>/mountinfo` seja `$GUEST_DEV` (`$STAGE/guest_rootdev`, o loop de `system.raw`).
* Durante `[1/4]` (`L233-421`), o script mata explicitamente os keepers (`adb_watchdog.sh`, `ims_watchdog.sh`, `oneos_heat_cap`, `app_storage_loop.sh`, `ui_activator`, `sound_watch`), o `zygote_exec`, `system_server`, `gvld`, `surfaceflinger`, `audioserver`, `artd`, `oneos_storaged` e `oneos_btaudio`, seguido de até **5 varreduras `SIGKILL`** em todos os PIDs remanescentes do guest.
* No **Gate B** (`return_to_oneui.sh:1073-1082` antes de subir a One UI, e `L1254-1273` antes de iniciar o `zygote` da One UI), o script exige:
  ```sh
  g=$(guest_count)
  [ $g = 0 ] || failsafe "$g guest processes still running"
  ```
  Se sobrasse **1 único processo** do guest, o aparelho teria reiniciado via `failsafe()`. Nos logs reais (`9d5509dc3159d10f/stage/return_inplace.log`), o retorno registra literalmente: `09:35:01 Gate B: no guest process, One UI's services up, SELinux Enforcing`.

#### 1.2. Processos Host-Side que REALMENTE continuam rodando após o retorno
Apesar de nenhum processo do guest sobreviver, **4 processos auxiliares no namespace do host** continuam rodando após a tela da One UI desbloquear:

1. **`oneos_wdog_feeder.sh` (Vazamento permanente até o próximo switch ou reboot):**
   * Criado e iniciado em `switcher/assets/guest_prepare.sh` (`L210-271`) via `$BB setsid /system/bin/sh "$WDOG_FEEDER"` para alimentar `/dev/watchdog` durante a janela sem `system_server`.
   * **`return_to_oneui.sh` nunca mata `oneos_wdog_feeder.sh`!** (Ele só é morto no *próximo* `guest_prepare.sh:212` com `pkill -9 -f oneos_wdog_feeder.sh`).
   * **Evidência real nos logs (`9d5509dc3159d10f/stage/watchdog_feeder.log`):** Após a sessão `4be047d8` retornar à One UI às `22:18`, o `oneos_wdog_feeder.sh` permaneceu vivo **a noite inteira por mais de 11 horas** (`22:18` até `09:36` da manhã seguinte), acordando **a cada 2 segundos** (`sleep 2`), tentando abrir `/dev/watchdog` (`Device or resource busy`, pois o `system_server` `30689` da One UI já havia reassumido o `/dev/watchdog`) e lendo `/sys/class/watchdog/watchdog*`.
2. **Captura `logcat -b all ... boot.log` (Temporário — 10 minutos pós-retorno):**
   * Agendada em `return_to_oneui.sh:1397-1398` (`sleep 600; kill -s INT ...`) para capturar eventuais instabilidades tardias da One UI pós-retorno.
3. **`store_watch` (Temporário — até 5 minutos pós-retorno):**
   * Agendado em `return_to_oneui.sh:1391-1395` (`sleep 180` + `nice -n 19 timeout 120 grep ... boot.log*`) para auditar crash pós-retorno do Google Play Store (`deliverBroadcast`).
4. **`check_host_apex.sh after-inplace` (Temporário — poucos segundos pós-retorno):**
   * Disparado em background em `return_to_oneui.sh:1368-1370` para ler os 847 arquivos dos 27 APEXes do host em `/data/apex`.

#### 1.3. Estruturas de Sistema Residuais e os Gatilhos Reais do Bloqueio `"still running"`
Quando o usuário tenta voltar ao guest e vê `"Restart your phone first — Part of the last session is still running. Restart, then open OneOS."` (`Plain.kt:202-206`), o bloqueio vem de `StageStatus.kt:200` (`val sessionActive = mounts.isNotEmpty() || loops.isNotEmpty() || (ours && persistActive)`) ou do preflight de `oneos_switch.sh`, acionado por uma das seguintes estruturas residuais:

1. **Loop devices residuais em `/sys/block/loop*/loop/backing_file` (`loops.isNotEmpty()` → `R_STAGE_RUNNING`):**
   * Durante a sessão, o OneOS anexa **33 a 36 loop devices** apontando para arquivos dentro de `/data/local/tmp/oneos/`: `system.raw` + ~31 `*_payload.img` (`guest_prepare.sh:7867`) + `$STAGE/data/oneos_frp.img` anexado via toybox `losetup -s -f` (`guest_props.sh:259`).
   * Em `return_to_oneui.sh:607` e `L955`, os mounts da stage são desmontados com **`umount -l` (lazy unmount / `MNT_DETACH`)**. Segundos depois, em `L1002-1009`, o script tenta desanexar os loops:
     ```sh
     for b in /sys/block/loop*; do
         f=$("$BB" cat $b/loop/backing_file 2>/dev/null) || continue
         case "$f" in "$S/"*) ;; *) continue ;; esac
         [ -z "$("$BB" ls $b/holders 2>/dev/null)" ] || continue
         nd=$(node ${b##*/}) && "$BB" losetup -d $nd 2>/dev/null && freed=$((freed + 1))
     done
     say "stage loop devices detached: $freed"
     ```
   * **Falha crítica de simetria:** Ao contrário dos mounts (`L977-979`), **`return_to_oneui.sh` não verifica se restou algum loop com `backing_file` em `$S/*`!** Se o teardown assíncrono do `umount -l` (`delayed_mntput_work` no kernel) ou qualquer referência aberta ainda segurar 1 único loop no instante de `L1007`, o `losetup -d` falha silenciosamente (`2>/dev/null`) ou deixa `backing_file` visível até a liberação final; `return_to_oneui.sh` conclui o retorno normalmente, mas `status.list:122` (`grep -F "$S/" /sys/block/loop*/loop/backing_file`) encontra esse loop e trava o app inteiro em `R_STAGE_RUNNING`!
   * Há ainda uma segunda assimetria: `oneos_root.sh:1055` (`raw_attached`) só testa `system.raw`, mas `status.list:122` (`StageStatus.loops`) testa **qualquer arquivo sob `$S/`** (como `oneos_frp.img` ou `*_payload.img`).
2. **Mounts propagados para outros mount namespaces (`mounts.isNotEmpty()` → `R_STAGE_MOUNTED`):**
   * Os logs reais (`9d5509dc3159d10f` e `f3d6b829000cf2e9` `return_inplace.log`) mostram que toda sessão propaga 9 mounts da stage para múltiplos mount namespaces paralelos — incluindo `mnt:[4026531840]` (`pid 10 rcu_tasks_kthre`, o **mount namespace raiz do kernel**, usado por shells globais do KernelSU/Magisk!), `dbus-daemon`, `g.opengrind.fcm`, `android.aremoji`, `stagram.android`, etc.
   * `return_to_oneui.sh:933-972` tenta limpá-los com `nsenter -m$p/ns/mnt -- umount -l`, mas `status.list:107-108` inspeciona `/proc/self/mountinfo` do próprio root shell do app (`self`). Se um módulo root criar ou preservar um mount em `self` ou se `oneos_logs` tiver mount ativo em `do_remove` (`oneos_root.sh:1935`), o app cai na mesma tela `"Part of the last session is still running"`.
3. **Arquivo de lock `persist_session.active` retido no mesmo `boot_id` (`persistActive` → `R_STAGE_RUNNING`):**
   * Em `guest_props.sh:2482-2490` (`restore-persist`), se **qualquer** chamada `resetprop` falhar (`$failed -gt 0`), o script mantém `$STAGE/persist_session.active` por segurança (*fail-closed*) e sai com código `1`.
   * Porém, `return_to_oneui.sh:1121` **não aciona `failsafe`** quando `restore-persist` falha — apenas imprime `WARNING` e inicia a One UI! Como o `boot_id` gravado em `persist_session.active` é igual ao boot atual, `StageStatus.kt:200,207` classifica a sessão como **rodando agora (`sessionActive = true`, `unfinishedSession = false`)**, impedindo tanto um novo **Switch** quanto o botão **Recover** (`oneos_root.sh:1763`), exigindo reboot obrigatório.
4. **Slots permanentes em `/dev/__properties__` (`pa_free` → bloqueio no preflight após várias trocas):**
   * Em `9d5509dc3159d10f/stage/return_inplace.log`, mesmo com `guest_props.sh` zerando (`blanked`) 457 props do guest e 39 `persist.*`, **4 props longas (`>= 92` bytes) foram deletadas sem liberar bytes** e **21 propriedades criadas em runtime pelo guest/vendor** (`oplus.device.firstboot`, `ro.com.google.ime.*`, `ro.runtime.agingbootcheck`, `sys.oplus.ring_not_duplicate_output`, `sys.theia.*`, etc.) permaneceram alocadas em `/dev/__properties__` até o próximo reboot.
5. **Overlays de módulos root perdidos em `/apex`:**
   * `return_inplace.log` (`L14`) documenta que mounts internos que ferramentas de root (ex.: wrapper `dex2oat32`/`dex2oat64` do LSPosed em `/apex/com.android.art/bin/`) haviam colocado sobre APEXes da One UI desaparecem após o ciclo de sessão até o reboot.

---

### Pergunta 2: Como isso continua rodando (ou existindo) junto com a One UI?

#### 2.1. Como o OneOS devolve Display, Áudio, RIL, Sensores, Storage e Input para a One UI
Não há coexistência simultânea de dois frameworks Android: o OneOS opera por **multiplexação temporal destrutiva (*stop-and-handover*)** sobre um conjunto fixo de daemons base do host que nunca param (`init`, `servicemanager`, `hwservicemanager`, `vndservicemanager`, `vold`, `keystore2`, `installd`, `logd`, `lmkd`):

* **Display (`SurfaceFlinger` & `IComposer`):** No retorno (`return_to_oneui.sh:258, 1152-1198`), o `SurfaceFlinger` do guest é morto; o HAL vendor de composição (`vendor.qti.hardware.display.composer` / `vendor.hwcomposer-3` / `composer3`) é parado e reiniciado para limpar o cliente morto (`NO_RESOURCES`), e o `surfaceflinger` nativo da One UI é iniciado via `ctl.start surfaceflinger` junto com `bootanim`.
* **Áudio (`audioserver` & Audio HAL):** O `audioserver` do guest é morto e o `audioserver` da One UI + serviços `audio-hal` / `SoundTrigger` são reiniciados em `return_to_oneui.sh:1200-1228`, liberando os streams exclusivos do ADSP/PAL.
* **RIL / Modem e Sensores:** Se `libsec-ril-patch.sh` aplicou bind mount sobre `/vendor/lib64/libsec-ril.so` para corrigir SMS inbound no guest, `return_to_oneui.sh:645-647` desmonta a biblioteca patcheada e reinicia `rild` (`slot1`/`slot2`). Da mesma forma, binds de `sensors.*.so` (`guest_prepare.sh`) são desmontados e o HAL `vendor.sensors-hal-multihal` é reiniciado.
* **Storage / Criptografia (`vold` vs. `gvld`):** O `vold` da One UI (ex.: PID `1110`) **nunca é parado** durante toda a sessão (pois possui `reboot_on_failure reboot,vold-failed` no `.rc`). O guest roda um `vold` binariamente patcheado que se registra no `servicemanager` sob o nome **`gvld`** (`guest_start.sh:1181-1295`) e opera apenas dentro do mount namespace privado do guest. No retorno, `gvld` é morto e o `vold` original da One UI continua intacto.
* **Input e Sockets (`zygote`):** As teclas e touchscreens (`/dev/input/event*`) são lidos diretamente do kernel pelo `InputReader` do `system_server` ativo no momento. Os sockets `/dev/socket/zygote` e `/dev/socket/zygote_secondary` (que tinham recebido self-bind durante o guest em `guest_prepare.sh` — ver `docs/zygote-sockets.md`) são desmontados em `return_to_oneui.sh:506-515` antes de `setprop ctl.start zygote` recriar os descritores da One UI.

#### 2.2. Consumo Real de RAM, CPU, Wakelocks e Impacto Térmico na One UI Pós-Retorno
Com base no código e nos logs reais das sessões `4be047d8` e `9d5509dc`:

| Recurso na One UI Pós-Retorno | Impacto Real Observado | Causa Técnica Exata |
| :--- | :--- | :--- |
| **RAM** | **Desprezível (~1–4 MB)** após o fim do `logcat` de 10 min | Todos os processos do guest (`system_server`, `zygote`, apps) são mortos (`SIGKILL`) e o page cache dos loops desmontados é liberado; `/dev/__properties__` já tem tamanho fixo pré-alocado em `tmpfs`. |
| **CPU (Curto prazo: 0–10 min)** | **Baixo a moderado** nos primeiros 5–10 min | `check_host_apex.sh after-inplace` lê 847 arquivos (~segundos); `logcat -b all` roda por 600s (`return_to_oneui.sh:1397`); `store_watch` roda `nice -n 19 timeout 120 grep` aos +180s (`L1393`, limitado a 120s justamente porque antes consumia 90–100% de 1 core). |
| **CPU / Bateria / Idle Wakeups (Longo prazo: horas)** | **Vazamento contínuo de wakeups a cada 2 segundos** (sem wakelock explícito de kernel, mas impede *deep idle* de userspace enquanto acordado) | **`oneos_wdog_feeder.sh`** (`guest_prepare.sh:210-271`) nunca é encerrado no retorno e executa fork/open em `/dev/watchdog` + leitura de `/sys/class/watchdog/*` a cada `2s` indefinidamente (`watchdog_feeder.log`). |
| **Térmica** | **Zero impacto térmico residual** após os primeiros ~60s de boot da One UI | O pico térmico ocorre apenas durante o re-boot userspace do `system_server` + `SystemUI` + reconexão de apps da One UI (`09:35:01`–`09:35:55`). |

---

### Pergunta 3: Por que o OneOS foi projetado para deixar isso assim e bloquear a volta?

A arquitetura de bloqueio do OneOS **não foi criada por esquecimento da possibilidade de reentrada**, mas sim por uma política deliberada de **segurança *fail-closed*** (`docs/inplace-return.md`, `Gates.kt`, `oneos_root.sh`) combinada com **três restrições duras do Android** e **duas lacunas de implementação no teardown**:

1. **Proteção contra Kernel Panic e `SIGBUS` nos APEXes da One UI (`Gate A`):**
   Todos os binários C++ da One UI mapeiam `libc.so` e `libart.so` de `/apex/com.android.runtime` e `/apex/com.android.art` sobre `dm-verity` + `loop` devices. No histórico do projeto (documentado em `return_to_oneui.sh:1011-1036`), um `losetup -d` mal direcionado ou corrupção de loop durante o teardown causava `SIGBUS` em cascata ou `ext4 errors=panic` no kernel. Por isso, qualquer resíduo de loop ou mount em `$STAGE` faz o app recusar qualquer nova operação de montagem/preparação até um reboot limpo.
2. **Proteção absoluta dos dados criptografados (FBE) da One UI contra `installd` / `vold`:**
   O `installd` e o `artd` da One UI rodam no mount namespace do `init` (`PID 1`). Se uma nova sessão começasse (ou se um `rm -rf` / `begin aside` rodasse) enquanto uma bridge `/data/data` ou `/data/media` (`bridges.sh`) ainda estivesse ativa ou semi-montada, o `installd` ou o script de limpeza poderia apagar fotos reais (`/data/media` — incidente histórico da *run 25* citado em `bridges.sh:9`) ou corromper chaves/perfis de apps da One UI.
3. **Proteção de `persist.*`, PIN/Biometria (Gatekeeper/Weaver) e FRP:**
   Como `/data/property/persistent_properties` é compartilhado no hardware se o bind falhar, `persist_session.active` atua como *write-ahead lock*: se `guest_props.sh restore-persist` não conseguir provar que 100% das propriedades persistentes da One UI voltaram ao valor original, ele se recusa a apagar `persist_session.active` (`guest_props.sh:2486`).
4. **Limitação dura do alocador de propriedades do Bionic/Init (`/dev/__properties__`):**
   Os arquivos em `/dev/__properties__` usam uma *trie* binária *append-only* de tamanho fixo (tipicamente 128 KB a 192 KB por contexto SELinux). Nem mesmo o root (`resetprop --delete`) consegue compactar ou devolver bytes já alocados sem reiniciar o `init` (reboot do kernel). `guest_props.sh` mitiga isso sobrescrevendo valores curtos com `""` (*blanking* para reuso do slot na próxima sessão da mesma ROM), mas props `ro.* >= 92` bytes e props dinâmicas criadas em runtime pelo guest consomem espaço irreversível a cada sessão (`oneos_switch.sh:330-386`).
5. **Lacunas não intencionais que geram "falsos positivos" de bloqueio após retorno limpo:**
   * A ausência de espera sincronizada + retry de `losetup -d` após `umount -l` em `return_to_oneui.sh:1002-1009`;
   * O fato de `StageStatus.kt:200` tratar `persist_session.active` remanescente pós-falha parcial de `restore-persist` como "sessão rodando" sem rota de recuperação no mesmo boot.

---

### Pergunta 4: Isso pode ser usado a favor (Reentrada Rápida / Hot-Switch) ou é um impeditivo de segurança/estabilidade?

#### Avaliação do Caminho A — Reaproveitamento de Processos Vivos (*Suspend/Resume* via `cgroup.freeze` ou *Hot-Switch*)

Manter o Guest OS carregado em memória (congelando sua árvore de processos via **cgroup v2 freezer** `cgroup.freeze = 1` ou `SIGSTOP`) enquanto a One UI volta a assumir a tela **NÃO É VIÁVEL** na arquitetura atual de container em userspace sobre kernel/init únicos do Android. Existem **6 impeditivos duros de Android/Kernel e de segurança**:

1. **Conflito Insolúvel no `servicemanager` / `hwservicemanager` / `vndservicemanager` Único:**
   * Existe apenas **uma** instância global de `/system/bin/servicemanager` (SELinux `u:r:servicemanager:s0`, nó contexto `0` do driver `/dev/binder`).
   * Tanto o `system_server` + `SurfaceFlinger` + `audioserver` da One UI quanto os do Guest registram exatamente os **mesmos nomes canônicos globais** (`activity`, `window`, `package`, `power`, `display`, `input`, `mount`, `SurfaceFlinger`, `media.audio_flinger`, `media.audio_policy`, `connectivity`, `telephony.registry`, etc.).
   * Se o Guest for congelado (`cgroup.freeze = 1`) e a One UI iniciar, o `system_server` da One UI sobrescreve todos esses registros no `servicemanager`. Quando a One UI fosse congelada para "descongelar" o Guest:
     * Não existe API no `servicemanager` para "salvar e restaurar" tabelas de handles `IBinder` de outro processo vivo;
     * Os processos congelados do Guest que fizerem qualquer novo `getService()` receberão o `IBinder` **da One UI congelada** (causando deadlock cruzado imediato — como o próprio código já alerta em `oneos_switch.sh:1575-1577`: *"Freezing them with kill -STOP is the worst of both worlds - the binder registration survives while the process can never answer"*);
     * Transações binder assíncronas (`oneway`) enviadas por HALs do vendor para processos congelados esgotam o buffer mmap de 1 MB de `/dev/binder` (`BR_FAILED_REPLY` / `-ENOSPC`), derrubando os HALs do telefone.
2. **Exclusividade Física dos HALs do Vendor (Display `IComposer`, Audio HAL, Camera, Bluetooth, RIL):**
   * O Qualcomm SDM / Samsung Exynos `IComposer` aceita apenas **um** cliente `SurfaceFlinger` primário por vez (`guest_start.sh:282-319`). Para devolver o painel à One UI é obrigatório **reiniciar o processo do `composer`**. Reiniciar o `composer` invalida imediatamente todos os `IComposerClient`, `BufferQueue` e layers HWC de um `SurfaceFlinger` congelado do Guest — ao descongelar, o `SurfaceFlinger` do Guest sofre `DeadObjectException` / abort fatal.
   * O mesmo ocorre com o Audio HAL (`IModule` / ADSP streams), `cameraserver`, Bluetooth HCI (`ibs`/`bt_linux`) e `rild`.
3. **Impossibilidade de Coexistência das Bridges `/data/*` para `installd` e `artd` (Risco Crítico de Segurança/Corrupção):**
   * Enquanto o Guest roda, `bridges.sh` mantém 14 bind mounts ativos **no mount namespace do `init`** (`/data/app`, `/data/data`, `/data/user/0`, `/data/media`, `/data/dalvik-cache`, etc. → `$STAGE/data/*`) para que o único `installd` do host opere sobre os dados do Guest sem tocar nos dados da One UI.
   * Com a One UI ativa, `/data/*` no namespace do `init` **obrigatoriamente** aponta para a partição real da One UI. Se um Guest congelado sofresse qualquer wake/rebind parcial ou se `installd` tivesse descritores abertos cruzados entre sessões, ocorreria **vazamento/corrupção direta dos dados criptografados (FBE) da One UI**.
4. **Colisão Global de Propriedades (`/dev/__properties__` e `ro.build.version.sdk`):**
   * Todos os processos leem o mesmo `/dev/__properties__` mapeado em memória via Bionic. Por exemplo, um Guest Android 17 (`SDK 37`, ex.: ColorOS 17 / Infinity-X 4.1) precisa de `ro.build.version.sdk=37` e `ro.oplus.*`, enquanto a One UI 8 precisa de `ro.build.version.sdk=36` e `ro.build.version.oneui=80000`. Mudar essas props em memória sob um Guest apenas congelado quebra checagens JNI/ART e caches `SystemProperties` assim que ele descongelar.
5. **Exclusividade de `/dev/socket/zygote` e `/dev/watchdog`:**
   * `/dev/watchdog` só aceita um único file descriptor aberto no kernel (`guest_prepare.sh:218`). O `Watchdog` interno do `system_server` congelado veria um salto temporal (`SystemClock.uptimeMillis()`) ou conflito de FD ao descongelar.
6. **Pressão Extrema de RAM e `lmkd`:**
   * Dois stacks completos (`2x system_server` + `2x SystemUI` + `2x SurfaceFlinger` + `2x GMS/Play Services` + `2x Zygote` + apps) retêm **6 GB a 9 GB de páginas anônimas não descartáveis**, saturando ZRAM em aparelhos de 8–12 GB e fazendo o `lmkd` (que é global no kernel!) matar processos da One UI ou do Guest congelado.

> [!CAUTION]
> **Conclusão sobre Caminho A Puro:** Tentar manter processos do Guest vivos/congelados durante o uso da One UI **não é apenas instável — é um impeditivo real de segurança e integridade**, pois expõe o `servicemanager`, o `binder`, o `lmkd` e as fronteiras de `/data` (`installd`/FBE) a estado compartilhado inconsistente entre dois sistemas Android com UIDs sobrepostos (`uid 1000 = system`, `uid 10000+` vs `15000+`).

---

#### Avaliação do Caminho B — Teardown Limpo Determinístico + *Warm-Stage* (Novo Boot Rápido sem Reiniciar o Aparelho)

Encerrar 100% dos processos do Guest (como `return_to_oneui.sh` já faz no Gate B), **corrigir os 5 resíduos que travam os gates de reentrada** e **reaproveitar em disco todo o trabalho pesado de preparação (*Warm-Stage*)** para acelerar a próxima ida ao Guest **É TOTALMENTE VIÁVEL E SEGURO**:

1. **Segurança intacta:** One UI e Guest nunca coexistem em execução; `Gate A` (integridade O_DIRECT dos APEXes da One UI) e `Gate B` (0 processos do guest + `SELinux Enforcing`) continuam protegendo o host integralmente.
2. **Eliminação dos falsos bloqueios de `"still running"`:** Drenando o teardown assíncrono dos mounts antes do `losetup -d`, validando explicitamente zero loops residuais sob `$STAGE/` (incluindo `oneos_frp.img`), matando `oneos_wdog_feeder.sh` no retorno e tratando eventuais falhas de `resetprop` em `restore-persist` com retry/recuperação segura, o retorno *in-place* passa a deixar o stage **100% `idle`** de forma determinística.
3. **Aceleração drástica de Reentrada (*Warm-Stage*, estilo "Caminho A sem processos vivos"):**
   * Por que a entrada atual no Guest leva ~60–110 segundos? Grande parte do tempo de `guest_prepare.sh` (`20–45s`) é gasta **reconstruindo do zero a cada sessão** artefatos idênticos: extração/montagem dos 31 payloads de APEX, geração da árvore `/system_ext` e `/linkerconfig`, cópia/snapshot do GMS (`guest_google.sh snapshot`), compilação/validação de overlays RRO, `derive_classpath` e caches ART/shader.
   * Como `system.raw`, `files.sha256` e o fingerprint da One UI **não mudam** entre duas sessões no mesmo boot, é possível persistir um **cache imutável assinado por hash (`$STAGE/warm_cache/`)** (artefatos gerados de `/linkerconfig`, `classpath`, `floating_feature` mesclado, overlays compilados e APK snapshot do GMS verificado por `stat`/`sha256`), além de reutilizar os slots *blanked* em `/dev/__properties__` (`guest_props.sh` já faz isso para 457+ props!).
   * Isso reduz a fase host-side (`oneos_switch.sh` + `guest_prepare.sh`) de ~30–45s para **~6–10s**, permitindo sair da One UI e chegar à tela inicial do Guest em **~25–35 segundos**, sem reiniciar o kernel e com risco zero de colisão de Binder/HALs/FBE.

---

## 3. Veredito de Viabilidade e Segurança

### 3.1. Classificação Objetiva por Caminho

| Caminho Avaliado | Veredito | Nível de Segurança | Tempo Estimado de Reentrada | Recomendação |
| :--- | :--- | :--- | :--- | :--- |
| **Caminho A — Suspend/Resume Real (Processos do Guest congelados via `cgroup.freeze` / `SIGSTOP`)** | **INVIÁVEL** (Impeditivo duro de arquitetura Android/Binder/HALs) | **Crítico / Inseguro** (Risco de deadlock de Binder, crash de HALs e vazamento em `installd`/`/data`) | Teórico 3–8s (na prática resulta em crash de `SurfaceFlinger`/`system_server`) | **Descartar.** Exigiria virtualização completa de kernel (pKVM/crosvm) ou namespaces de Binder (`binderfs` isolado por container + proxy completo de todos os HALs AIDL/HIDL), o que equivale a reescrever o OneOS do zero. |
| **Caminho B — Teardown Limpo Determinístico (Clean Reset sem Reboot)** | **TOTALMENTE VIÁVEL** (Já 85% implementado em `return_to_oneui.sh`, faltando fechar 5 vazamentos pontuais) | **Alto** (Mantém Gates A/B/C, FBE isolado e `SELinux Enforcing` na One UI) | ~50–75s (boot normal do container sem reboot físico do celular) | **Recomendado como Fase 1 imediata (Bugfix de Confiabilidade).** |
| **Caminho B+ — Teardown Limpo + *Warm-Stage* (Cache Persistente de Preparação em Disco)** | **VIÁVEL E ALTO ROI** | **Alto** (Zero processos ou mounts residuais durante uso da One UI; cache validado por SHA-256) | **~25–35s** (corta 60–75% do tempo de `guest_prepare.sh`) | **Recomendado como Fase 2 (Fast Re-Switch seguro).** |

### 3.2. Matriz de Riscos Reais

| Dimensão de Risco | Caminho A (Guest Congelado em RAM) | Caminho B / B+ (Teardown Limpo + *Warm-Stage*) |
| :--- | :--- | :--- |
| **Consumo de RAM / `lmkd`** | **Alto/Severo:** +3,5 a +5,5 GB retidos pelo guest congelado; `lmkd` mata apps ativos da One UI ou corrompe estado do guest congelado. | **Nulo:** 0 MB de processos do guest em RAM enquanto na One UI. |
| **Bateria e Térmica em Idle** | **Moderado/Alto:** Risco de wakelocks órfãos no kernel/HALs e timers pendentes ao descongelar. | **Nulo** (desde que `oneos_wdog_feeder.sh` seja encerrado em `return_to_oneui.sh`, eliminando o wakeup atual de `2s`). |
| **Estabilidade de HALs (Display, Áudio, RIL, Câmera)** | **Quebra Garantida:** Reinício obrigatório de `IComposer` e `audio-hal` mata as conexões do guest congelado (`DeadObjectException`). | **Estável / Já validado em produção:** Cada transição faz *stop-and-start* limpo do `composer` e `audio-hal` (comprovado entre sessões `4be047d8` → `9d5509dc`). |
| **Integridade de `/data` e FBE (`vold`/`installd`)** | **Alto Risco:** `installd` único não pode servir `/data` real e `$STAGE/data` ao mesmo tempo. | **Seguro:** Bridges `/data/*` só existem enquanto a One UI está parada; `Gate A` e `Gate B` garantem desmontagem total antes do `zygote` da One UI subir. |
| **Exaustão de `/dev/__properties__`** | **Médio/Alto:** Mudar `ro.build.version.sdk` em memória quebra processos congelados. | **Limite Conhecido e Controlado:** Permite tipicamente **3 a 8 sessões** da mesma ROM no mesmo boot graças ao *blanking* de slots (`guest_props.sh:2230`), e recusa de forma limpa no preflight (`pa_free`, `oneos_switch.sh:385`) quando o buffer fixo do `init` realmente enche. |

---

## 4. Plano Arquitetural Proposto (Caminho B + *Warm-Stage*)

### 4.1. Fluxo Técnico Passo a Passo da Troca Rápida (`One UI ↔ Guest ↔ One UI ↔ Guest`)

1. **Ida 1 (`One UI → Guest`):**
   * Executa preflight, salva `baseline` e prepara o stage normalmente.
   * Ao final de `guest_prepare.sh`, grava o manifesto `$STAGE/warm_cache/manifest.sha256` contendo a chave composta `(boot_id, files.sha256, system.raw.id, session.env, ro.build.fingerprint)` junto aos artefatos gerados que hoje custam dezenas de segundos (snapshot verificado de APKs do Play Services, `/linkerconfig` do guest, `classpath` derivado, XMLs mesclados de `floating_feature`/display/codecs).
2. **Retorno *In-Place* Determinístico (`Guest → One UI`):**
   * **Passo 1 (Kill completo de auxiliares):** Além dos processos do guest e watchers atuais, `return_to_oneui.sh` encerra explicitamente **`oneos_wdog_feeder.sh`** assim que o `system_server` da One UI assume `/dev/watchdog` (ou antes de `ctl.start zygote` se o watchdog kernel estiver fechado com magic `'V'`), eliminando o loop infinito de `sleep 2`.
   * **Passo 2 (Drenagem determinística de Loops pós-`umount -l`):** Em `return_to_oneui.sh:1002-1009`, substitui o passe único cego de `losetup -d` por um loop de até `5s` (`25 x 200ms`) que:
     1. Aguarda o esvaziamento de referências assíncronas do kernel (`delayed_mntput`) para todos os loops cujo `backing_file` comece com `/data/local/tmp/oneos/` (incluindo `$STAGE/data/oneos_frp.img`);
     2. Executa `losetup -d` e verifica que `/sys/block/loop*/loop/backing_file` **não contém nenhuma entrada sob `$STAGE/`**;
     3. Se restar qualquer loop preso após o timeout, registra o holder exato em `return_inplace.log` e decide de forma explícita (ou aciona `failsafe` se for `system.raw`).
   * **Passo 3 (Tratamento resiliente de `restore-persist`):** Em `guest_props.sh:2482`, faz até 2 retentativas nas chaves `persist.*` que falharem transitoriamente e, caso todas as propriedades críticas tenham voltado ao valor do snapshot (confirmado via `getprop`), remove `persist_session.active` para não deixar o stage falsamente travado em `R_STAGE_RUNNING` no mesmo `boot_id`.
   * **Passo 4 (Alinhamento de namespace no `status.list`):** Em `status.list:107-108`, diferencia claramente mounts órfãos reais no namespace do `init` (`PID 1`) de mounts herdados por um shell isolado do gerenciador de root, ou limpa o namespace `mnt:[4026531840]` antes de concluir o retorno (como `return_to_oneui.sh:933` já faz para processos vivos).
3. **Reentrada Rápida (`One UI → Guest`, 2ª+ vez no mesmo boot):**
   * O usuário abre o app OneOS na One UI: `mounts == empty`, `loops == empty`, `persistActive == false` → **botão Switch habilitado imediatamente**, sem mensagem `"Restart your phone first"`.
   * `oneos_switch.sh` valida `pa_free` em `/dev/__properties__` e reutiliza os ~450–500 slots *blanked* deixados em memória pela sessão anterior (`guest_props.blanked`).
   * `guest_prepare.sh` detecta `$STAGE/warm_cache/manifest.sha256` válido para o mesmo `boot_id` e pula re-snapshot de GMS (`guest_google.sh`), regeneração redundante de overlays/configs e re-otimizações de primeiro boot, montando os loops em paralelo/batch e saltando direto para `unshare -m` → `guest_start.sh`.

### 4.2. Componentes que Precisariam Ser Alterados (em Futura Implementação)

| Componente / Arquivo | Alteração Proposta | Complexidade |
| :--- | :--- | :--- |
| `switcher/assets/return_to_oneui.sh` (`L233-260`, `L1002-1010`, `L1121`, `L1285`) | 1) Encerrar `oneos_wdog_feeder.sh` após o `system_server` da One UI abrir `/dev/watchdog`;<br>2) Adicionar retry sincronizado + verificação pós-`losetup -d` garantindo 0 entradas `$S/*` em `/sys/block/loop*/loop/backing_file` (cobrindo `system.raw`, `*_payload.img` e `oneos_frp.img`);<br>3) Tratar retorno de `restore-persist` sem deixar `persist_session.active` órfão silencioso. | **Baixa** (~45–60 linhas shell) |
| `switcher/assets/guest_props.sh` (`L259-279`, `L2220-2295`, `L2480-2492`) | 1) Garantir detach explícito do loop de `oneos_frp.img` em `guest_props.sh remove`;<br>2) Estender a lista de *blanking* no retorno para capturar prefixos conhecidos criados em runtime pelo guest (`oplus.*`, `sys.oplus.*`, `sys.theia.*`, `ro.com.google.ime.*` quando curtos e mutáveis), reduzindo o gasto de `/dev/__properties__` por sessão;<br>3) Retry em `restore-persist` antes de reter `persist_session.active`. | **Baixa/Média** (~50–80 linhas shell) |
| `app-android/app/src/full/assets/root/oneos_root.sh` (`L1055-1084`, `L1812-1835`, `L1975-1980`) | Alinhar `raw_attached()` com `backed_by_files_in "$STAGE"` e permitir `recover` seguro ou diagnóstico explícito caso `persist_session.active` tenha ficado de um retorno *in-place* já concluído (`return_inplace.done` do mesmo `boot_id`). | **Baixa** (~25–40 linhas shell + testes em `StageScriptTest.kt`) |
| `switcher/assets/guest_prepare.sh` & `switcher/assets/guest_google.sh` *(Fase 2 — Warm-Stage)* | Reutilizar snapshot de APKs do Play Services, `/linkerconfig`, `derive_classpath` e XMLs mesclados quando `$STAGE/warm_cache/manifest.sha256` bater com `(boot_id, files.sha256, system.raw.id)`. | **Média** (~120–180 linhas shell) |
| `app-android/core/model/.../Plain.kt` & `Gates.kt` *(Opcional — UX)* | Separar visualmente a mensagem de "sessão realmente ativa" vs. "loop/mount residual de retorno incompleto" vs. "memória de propriedades cheia após N trocas", evitando mensagens genéricas ambíguas. | **Baixa** (~20–30 linhas Kotlin + `PlainTest.kt`) |

### 4.3. Estimativa de Esforço, Pré-Requisitos e Limitações Conhecidas

* **Complexidade e Esforço Estimado:**
  * **Fase 1 (Fim dos falsos bloqueios pós-retorno *in-place* + correção do `watchdog_feeder`):** **Baixa complexidade** (1 a 2 dias de implementação + validação em `StageScriptTest` e teste real de 3 ciclos consecutivos `One UI ↔ Guest` no mesmo boot).
  * **Fase 2 (*Warm-Stage* para reduzir reentrada a ~25–35s):** **Média complexidade** (2 a 4 dias de implementação e medição de tempos por etapa em `takeover_app.log`).
* **Pré-Requisitos:**
  * Nenhuma mudança de kernel, módulo root ou formato de imagem (`system.raw` / `files.sha256` permanecem 100% compatíveis).
* **Limitações Duras Conhecidas (que continuarão exigindo reboot eventual):**
  1. **Teto físico de `/dev/__properties__` após múltiplas trocas no mesmo boot:** Mesmo reutilizando 95%+ dos slots via *blanking*, toda sessão cria ~15–25 propriedades dinâmicas novas em runtime (ou centenas ao alternar entre famílias de ROM diferentes no mesmo boot, como ColorOS → Vivo OriginOS → HyperOS). Após cerca de **4 a 10 trocas no mesmo boot** (dependendo do espaço livre inicial de `default_prop` na One UI do aparelho), o preflight (`oneos_switch.sh:385`) continuará pedindo um reboot preventivo de forma limpa e segura **antes** de parar a One UI.
  2. **Módulos de root que injetam bind mounts dentro de `/apex/*` (ex.: LSPosed):** Como documentado em `return_to_oneui.sh:1020-1022`, os overlays internos sobre `/apex/com.android.art/bin/dex2oat*` caem na primeira sessão e só são remontados pelo daemon do módulo root em um reboot completo do aparelho (a One UI e o OneOS continuam funcionando normalmente sem eles).
