# Rawarch

Rawarch archivia i file RAW delle fotocamere (Canon CR3, Sony ARW, Nikon NEF, Fujifilm RAF, DNG e altri) in archivi `.rawa` molto più piccoli e li ripristina come **DNG** pronti da sviluppare in Lightroom, Capture One, darktable, RawTherapee e programmi simili. Dalla versione 1.2.0 archivia anche i file **TIFF** (scansioni, esportazioni sviluppate, stack astronomici) in modalità lossless e li ripristina come TIFF con gli stessi pixel e gli stessi metadati. Dalla 1.3.0 le modalità con perdita usano il dithering sottrattivo (predefinito) e c'è la modalità `q100`.

Rawarch si usa dall'app macOS **Rawarch.app** (interfaccia grafica) oppure da riga di comando. Ogni archivio viene decompresso e verificato automaticamente prima di essere scritto con il nome definitivo: un file `.rawa` presente è un archivio già verificato.

## Caratteristiche principali

- Compressione **lossless** bit per bit oppure modalità **q025**, **q050** e **q100** con perdita controllata e limitata, con dithering sottrattivo predefinito.
- Due codec: **OpenZL** (predefinito, veloce) e **licmt** (compressione massima, molto più lento).
- RAW e TIFF nello stesso strumento, con ripristino in DNG o TIFF.
- Verifica SHA-256 dei pixel durante la scrittura, con i comandi `verify` e `restore`.
- Miniature JPEG opzionali (`--thumbs`) e anteprime nella interfaccia grafica.
- Formato di archivio aperto e documentato: un normale ZIP con manifesto JSON e un flusso compresso descritto in [`docs/ARCHIVE_FORMAT.md`](docs/ARCHIVE_FORMAT.md).

## Installazione

### macOS: app Rawarch.app

Rawarch per macOS è distribuito come app `Rawarch.app` tramite il tap Homebrew [GGrassia/homebrew-tap](https://github.com/GGrassia/homebrew-tap). Il cask compila l'app **sul Mac dell'utente** dai sorgenti e la installa in `/Applications`: non serve Python né un comando da terminale. La compilazione è locale, quindi l'app non ha la quarantena di Gatekeeper e si apre al doppio clic anche senza una firma Developer ID. Viene compilata per l'architettura del Mac: arm64 su Apple Silicon, x86-64 su Intel. La prima installazione richiede alcuni minuti perché scarica le dipendenze di build, compila `licmt` e `zli` e prepara l'app.

#### Con CaskHub (consigliato per la maggior parte degli utenti)

[CaskHub](https://caskhub.app/) è un'app macOS gratuita e open source che offre un'interfaccia grafica per Homebrew Cask, senza bisogno di usare il terminale. Esegue il vero `brew`, quindi Rawarch resta gestibile anche da riga di comando. Richiede macOS 15.6 o successivo e Homebrew (CaskHub può installarlo guidandoti se manca).

Rawarch è pubblicato in un tap di terze parti, non nel catalogo ufficiale Homebrew: non comparirà in Discover, Top Charts o nelle categorie di CaskHub, ma nella sezione **Taps** dopo aver aggiunto `ggrassia/tap`.

1. Installa CaskHub da <https://caskhub.app/> oppure con:

   ```bash
   brew install --cask caskhub
   ```

2. Apri CaskHub e seleziona **Taps** nella barra laterale. Se la voce non è visibile, attivala in Impostazioni → **Show Taps**.
3. Clicca **+** (**Add Tap**) in alto, oppure **Add Tap** nella schermata vuota.
4. Nel campo incolla il comando:

   ```bash
   brew install --cask ggrassia/tap/rawarch
   ```

   CaskHub riconosce il comando, aggiunge il tap `ggrassia/tap` e propone di installare `rawarch` con una finestra "Install rawarch?" che avvisa che il cask viene da `ggrassia/tap`, non da Homebrew, e che installarlo autorizza Homebrew a eseguire il suo codice su questo Mac. In alternativa puoi incollare `ggrassia/tap` (o l'URL `https://github.com/GGrassia/homebrew-tap`), cliccare **Add Tap**, scegliere Rawarch dalla sezione **Taps** e cliccare **Install**: in questo caso compare l'avviso "Trust and install rawarch from ggrassia/tap?".
5. Clicca **Install** per confermare. Da quel momento Homebrew è autorizzato a caricare il cask ed eseguire il suo script di compilazione su questo Mac.
6. Attendi qualche minuto. CaskHub mostra lo stato dell'operazione, ma la compilazione locale può restare a lungo sulla fase di installazione senza messaggi nuovi: è normale. Non chiudere CaskHub durante la compilazione.
   - Se `Rawarch.app` è aperta, chiudila e riprova: l'installazione si ferma per non sovrascrivere un'app in uso.
   - Se macOS chiede il permesso **App Management**, abilitalo in Impostazioni di Sistema → Privacy e Sicurezza → App Management per CaskHub (o per il Terminale, se usi Homebrew da riga di comando), poi riprova.
   - Se CaskHub segnala che il tap non è affidabile per le dipendenze di Rawarch, esegui una volta da Terminale `brew trust ggrassia/tap` e riprova da CaskHub.
7. Al termine `Rawarch.app` è in `/Applications`. La trovi anche in CaskHub sotto **Taps** e **Library → Installed**.

**Aggiornare e disinstallare con CaskHub**

- CaskHub aggiorna periodicamente i tap e controlla gli aggiornamenti con `brew outdated`. Quando viene pubblicata una nuova versione di Rawarch, l'app compare in **Library → Updates**: clicca **Update** e attendi la nuova compilazione locale. Puoi forzare il controllo dei tap con **Refresh Taps** nella sezione Taps o **Refresh Updates** in Updates.
- Per disinstallare, seleziona Rawarch in **Taps** o **Library → Installed** e scegli **Uninstall**. Se CaskHub propone **Trust and Uninstall**, significa che Homebrew non ha più fiducia nel tap: la conferma serve a completare la disinstallazione.
- CaskHub permette anche di bloccare gli aggiornamenti di un cask (**Pin**) e di gestire i tap di terze parti come qualsiasi altro cask Homebrew.

#### Da Terminale con Homebrew

```bash
brew tap ggrassia/tap
brew trust ggrassia/tap          # Homebrew 7 richiede di fidarsi esplicitamente dei tap di terze parti
brew install --cask ggrassia/tap/rawarch
```

Su versioni più vecchie di Homebrew senza il comando `brew trust`, salta quella riga: Homebrew chiede conferma al momento dell'installazione. Se `Rawarch.app` è aperta, l'installazione o l'aggiornamento si fermano e chiedono di chiuderla prima di continuare.

Per aggiornare:

```bash
brew update && brew upgrade --cask rawarch
```

Per forzare una ricompilazione:

```bash
brew reinstall --cask rawarch
```

Per disinstallare:

```bash
brew uninstall --cask rawarch
brew autoremove                 # facoltativo: rimuove python@3.12, licmt e openzl se non servono più
```

Maggiori dettagli su trust, permessi, aggiornamenti e disinstallazione sono nel [README del tap](https://github.com/GGrassia/homebrew-tap).

Se avevi installato la vecchia formula `rawarch` (solo riga di comando), rimuovila prima di passare al cask:

```bash
brew uninstall --formula rawarch
brew autoremove
rm -f "$(brew --prefix)/bin/rawarch"   # solo se il vecchio symlink è rimasto
brew update && brew install --cask ggrassia/tap/rawarch
```

Controlla che non sia più avanzato niente: `brew list --versions rawarch` non deve stampare nulla.

### Windows e Linux

Le [release su GitHub](https://github.com/GGrassia/rawarch/releases) contengono i file pronti, ciascuno con la sua impronta `.sha256`:

- **Windows x64:** `rawarch-<versione>-windows-x64.exe`. Doppio clic per la GUI, da terminale è la CLI. Non è firmato: SmartScreen può avvisare la prima volta ("Ulteriori informazioni" → "Esegui comunque").
- **Linux x64:** `rawarch-<versione>-linux-x64.AppImage` (consigliato per il desktop: parte subito, con icona e voce di menu se lo integri con il tuo gestore di AppImage) oppure `rawarch-<versione>-linux-x64`, eseguibile singolo. Dopo il download: `chmod +x FILE`. Servono glibc 2.35 o successiva (Ubuntu 22.04+, Debian 12+, Fedora 35+); l'AppImage senza FUSE si avvia con `--appimage-extract-and-run`.

Il repository include anche gli script in `packaging/` che costruiscono gli stessi file, con Python, le librerie, la GUI, `licmt` e `zli` inclusi:

```
powershell -ExecutionPolicy Bypass -File packaging\build-windows.ps1       # Windows
powershell -ExecutionPolicy Bypass -File packaging\build-linux-docker.ps1  # Linux, da Windows con Docker Desktop (--appimage per l'AppImage)
bash packaging/build-linux-docker.sh                                       # Linux, da Linux/macOS con Docker
bash packaging/build-unix.sh                                               # sul sistema stesso (Linux o macOS)
```

Ogni build controlla `licmt` con i test di conformità, prova il file prodotto (archivia, verifica e ripristina DNG sintetici con entrambi i codec, avvia la GUI) e scrive l'impronta `.sha256`. Dettagli in [`packaging/README.md`](packaging/README.md).

### Da sorgente

Requisiti: Python 3.9 o successivo, sistema a 64 bit (Windows, macOS o Linux). Serve almeno uno dei due compressori:

- **licmt**: progetto separato (cartella `../licmt`). Va compilato con gcc o clang e testato prima dell'uso.
- **zli** (OpenZL 0.3.0): su Windows esiste il programma ufficiale (per esempio in `../dist/windows/zli.exe`); su macOS e Linux va compilato dai sorgenti di OpenZL (<https://github.com/facebook/openzl>, tag `v0.3.0`) con `make zli` (servono cmake e un compilatore C/C++), poi copiato in `../dist/macos/` o `../dist/linux/`, oppure messo nel `PATH`.

```bash
cd licmt
make && make test                      # compila licmt; entrambi i test devono passare
cd ../rawarch
pip install -r requirements.txt        # oppure: pip install .[gui]  (installa i comandi "rawarch" e "rawarch-gui")
python3 tests/test_end_to_end.py       # test completo su DNG sintetici, qualche minuto
python3 rawarch.py --version
```

`imagecodecs` serve per leggere i TIFF compressi (LZW, JPEG, predittore per i float): senza, `tifffile` legge solo i TIFF non compressi o compressi zlib. `PySide6` (in `requirements.txt`) serve solo per l'interfaccia grafica. Il programma per scrivere i DNG (`pidng` 4.0.9, licenza MIT) è incluso in `rawarch_vendor/`: non serve un compilatore C per Python, nemmeno su Windows.

Rawarch cerca `licmt` e `zli` in quest'ordine: variabile `RAWARCH_LICMT` / `RAWARCH_ZLI`, accanto a `rawarch.py`, nel progetto affiancato (`../licmt`, `../openzl`), in `../dist/<windows|macos|linux>/`, nel `PATH`. Ne controlla la versione prima di usarli, e ogni archivio registra le versioni di rawarch e del compressore usato.

**Esegui `make test` di licmt su ogni macchina e dopo ogni ricompilazione.** Controlla che la compilazione produca esattamente gli stessi bit della versione di riferimento: è la garanzia che gli archivi creati su un computer si leggono su un altro (vedi "Riproducibilità della compilazione").

**Windows nativo:** usa i programmi già compilati in `../dist/windows/` (`licmt.exe`, `zli.exe`; controlla le impronte nei file `.sha256`) oppure compila `licmt` con `build-windows.bat` (gcc MinGW-w64, per esempio da MSYS2 o WinLibs). Per `licmt` esegui `python tests\selftest.py` e `python tests\run_vectors.py` nella cartella `licmt`: **devono passare entrambi prima di usare gli archivi su quella macchina**. Il resto è identico: `pip install -r requirements.txt` e `python rawarch.py ...` (oppure `pythonw rawarch_gui.py`).

## Uso

### Interfaccia grafica

Con l'app macOS, apri `Rawarch.app` (doppio clic o dalla cartella Applicazioni); senza argomenti apre la finestra:

```bash
python3 rawarch_gui.py [CARTELLA]      # Windows: pythonw rawarch_gui.py; dopo pip install .[gui]: rawarch-gui
```

L'interfaccia è in inglese. A sinistra si scelgono (o si trascinano) la cartella di origine e quella di destinazione, il codec e la modalità; a destra compaiono le miniature dei RAW e degli archivi presenti. **Compress!** si attiva solo se nella cartella ci sono RAW o TIFF, **Decompress!** solo se ci sono archivi `.rawa`. Prima di partire mostra una stima di dimensione e tempo con la percentuale di riduzione attesa (es. `from 145.6 GB, -49%`; il tooltip spiega che varia per fotocamera, ISO e fallback); durante il lavoro avanzamento e tempo residuo, con "Stop after this file" e "Cancel now". Doppio clic su una miniatura: visualizzatore con zoom (rotella, `F` adatta, `1` dimensioni reali), frecce ←/→, dati di scatto e, per gli archivi, ripristino e verifica del singolo file.

La casella **Compress in place (output = source folder)**, sotto Output folder, blocca la cartella di output su quella di origine: gli archivi (e i ripristini) finiscono accanto ai file originali, anche nelle sottocartelle se "Include subfolders" è attiva, mentre i file non RAW/TIFF vengono ignorati e lasciati intatti. Togliendo la spunta l'output torna al valore precedente.

L'opzione "Delete originals after compressing" non viene mai ricordata e chiede conferma ogni volta. Ogni lavoro esegue `rawarch.py` in un processo separato: le opzioni corrispondono a quelle della riga di comando.

### Riga di comando

Su macOS, `Rawarch.app` funziona anche da riga di comando:

```bash
/Applications/Rawarch.app/Contents/MacOS/Rawarch --version
/Applications/Rawarch.app/Contents/MacOS/Rawarch verify /archivio
```

Da sorgente o dopo `pip install .`:

```bash
python3 rawarch.py --version          # oppure il comando installato: rawarch --version
```

#### Archiviare

```bash
# un file
python3 rawarch.py archive IMG_0001.CR3 -o /archivio/matrimonio_rossi

# una cartella intera (ricorsiva), mantenendo le sottocartelle; veloce, con miniature
python3 rawarch.py archive /foto/2026-06-14_matrimonio -o /archivio/2026-06-14 --keep-tree --codec openzl --thumbs

# modalità con perdita
python3 rawarch.py archive /foto/panoramica_via_lattea -o /archivio/pano --mode q025

# TIFF: stesso comando, anche mescolati ai RAW (sempre lossless, sempre openzl)
python3 rawarch.py archive /scansioni/rullino_12 -o /archivio/rullino_12 --thumbs
```

Nelle cartelle vengono presi i RAW (`.cr3`, `.cr2`, `.arw`, `.nef`, `.raf`, `.orf`, `.rw2`, `.pef`, `.dng`, `.srw`) e i TIFF (`.tif`, `.tiff`). Con `--mode q025`/`q050`/`q100` su una cartella mista i RAW vengono quantizzati e i TIFF archiviati in lossless, con un AVVISO.

Il codec predefinito è `openzl` (dalla 1.1.0; nelle versioni 1.0.x era `licmt`, l'unico disponibile). Per la compressione massima: `--codec licmt`.

Per ogni file stampa dimensione prima e dopo, tempo e, nelle modalità `q`, l'errore aggiunto in unità di σ: la media e, accanto, la fascia di luminosità peggiore (es. `errore aggiunto 0.144σ (fascia peggiore 1-9 DN: 0.152σ)`; contano solo le fasce con almeno lo 0,5% dei pixel). Il dettaglio per fascia è nel manifesto (`lossy.error_by_band`). Ogni archivio viene **decompresso e verificato automaticamente** prima di essere scritto con il nome definitivo: in caso di errore resta solo un `.rawa.partial`, da cancellare.

- `--thumbs`: accanto a ogni archivio scrive `NOME.rawa.jpg` (1024 px, ruotata, con data di scatto, fotocamera e riferimento all'archivio negli EXIF). Permette di sfogliare l'archivio con qualunque programma di foto senza ripristinare nulla.
- `--delete-originals`: dopo che l'archivio di un file è stato verificato, **elimina definitivamente** il RAW originale (`os.remove`, niente Cestino: funziona anche su SSD, HDD secondari e condivisioni di rete dove il Cestino non sarebbe disponibile). Non si può usare con `--no-verify`. La cancellazione è irreversibile: l'archivio verificato è l'unica copia.
- **Archivi già presenti** (dalla 1.3.1): un archivio esistente non viene mai sostituito. Se `NOME.rawa` contiene già lo stesso file archiviato con le stesse impostazioni (versione del formato, codec, modalità, dithering), il file viene saltato: rilanciare il comando riprende un lavoro interrotto. Con impostazioni diverse il nuovo archivio prende un nome che le riporta, `NOME_<ozl|licmt>_<ll|q025|q050|q100>[_nodither].rawa` (es. `IMG_0001_ozl_q050.rawa`), e `NOME.rawa` resta com'è. `--skip-existing` è accettato ma per `archive` non serve più.
- Se due file di origine produrrebbero lo stesso archivio (es. `IMG_0001.CR3` e `IMG_0001.ARW` nella stessa cartella di destinazione), il comando si ferma prima di iniziare.

#### Ripristinare (RAW in DNG, TIFF in TIFF)

```bash
python3 rawarch.py restore /archivio/matrimonio_rossi -o /lavoro/da_rieditare
python3 rawarch.py restore /archivio/2026-06-14 -o /lavoro/2026-06-14 --keep-tree
python3 rawarch.py restore /archivio/2026-06-14/IMG_0001.rawa -o .
```

Il DNG prende il nome dell'originale (`IMG_0001.dng`) e la sua data di modifica. Un TIFF torna con il nome dell'originale (`scansione_01.tif`) e la sua data di modifica. Il codec giusto viene scelto in automatico in base all'archivio. Un archivio con le impostazioni nel nome dà un file con lo stesso nome (`IMG_0001_ozl_q050.rawa` → `IMG_0001_ozl_q050.dng`). Anche qui valgono `--keep-tree` e `--skip-existing` (salta i file già ripristinati).

Un file esistente non viene mai sovrascritto: se il nome di destinazione esiste già, per esempio ripristinando nella cartella degli originali, il file ripristinato si chiama `NOME_d` (`IMG_0001_d.dng`, `scansione_01_d.tif`); se esiste già anche quello si passa a `NOME_d2`, `NOME_d3`, ecc. Con `--skip-existing`, un originale con un ripristino `_d` già presente viene saltato.

#### Verificare un archivio (senza ripristinarlo)

```bash
python3 rawarch.py verify /archivio            # ricorsivo
```

Conviene eseguirlo dopo ogni copia su un nuovo disco o supporto, e periodicamente (per esempio una volta l'anno).

#### Ispezionare

```bash
python3 rawarch.py info IMG_0001.rawa          # manifesto: modalità, codec, impronte, parametri di rumore, EXIF
```

#### Opzioni comuni

- `-j N` / **Parallel jobs** nella GUI: con **OpenZL** sono i file elaborati in parallelo (zli lavora su un file alla volta e usa un solo core, quindi con `-j 16` vengono compressi 16 file insieme); con **licmt** sono i thread interni usati per ogni file (licmt è già multi-thread). Predefinito: tutti i core. Abbassalo se la RAM non basta (ogni file aperto in parallelo occupa memoria in proporzione ai pixel) o se il collo di bottiglia è la velocità della condivisione di rete. `restore`/`verify` con OpenZL restano sequenziali.
- `--no-recursive`: non entra nelle sottocartelle.
- `--no-verify`: salta la verifica e dimezza il tempo. **Sconsigliato** per un archivio.
- `--progress json`: un evento JSON per riga su stdout; sullo stdin accetta `stop` (finisce il file in corso e si ferma) e `cancel` (interrompe subito, codice di uscita 3). È l'interfaccia usata dalla GUI.

Codici di uscita: 0 tutto bene, 1 alcuni file non riusciti, 2 errore che impedisce di iniziare (programma mancante, nomi in conflitto), 3 annullato.

## Codec e modalità

Ci sono due compressori (`--codec`), da scegliere in base al tempo a disposizione:

| Codec | Velocità | Compressione | Programma necessario |
|---|---|---|---|
| `openzl` (predefinito) | **pochi secondi** per foto | buona | `zli` (OpenZL, Meta) |
| `licmt` | **minuti** per foto (lavori notturni) | massima; sperimentale | `licmt` (progetto affiancato) |

Quattro modalità (`--mode`), utilizzabili con entrambi i codec:

| Modalità | Cosa conserva | Uso consigliato |
|---|---|---|
| `lossless` | i pixel raw **identici bit per bit** a quelli dell'originale | tutto ciò che non vuoi toccare nemmeno di un bit |
| `q025` | pixel quantizzati con passo 0,25 σ del rumore (rumore totale +0,5%; dithering predefinito) | archivio con riduzione forte, differenza non percepibile |
| `q050` | pixel quantizzati con passo 0,5 σ del rumore (rumore totale +1,9%; dithering predefinito) | archivio con riduzione massima |
| `q100` | pixel quantizzati con passo 1,0 σ del rumore (dithering predefinito; errore RMS ≈ 0,289σ) | riduzione ancora maggiore, per consultazione; limite 0,32σ |

Le modalità `q025`, `q050` e `q100` sono **con perdita**: ciò che scartano non si recupera più. Il dithering sottrattivo
è attivo per difetto in tutte e tre; `--no-dither` lo disattiva (per confronti e misure).

## Risultati misurati

Misure sui file di prova (anteprime incorporate rimosse, metadati conservati):

| File | Originale | licmt lossless | licmt q050 | openzl lossless | openzl q025 | openzl q050 |
|---|---|---|---|---|---|---|
| Sony ARW (33 MP, ISO 100) | 44,4 MB | 27,8 MB (−37%) | 16,5 MB (−63%) | 33,4 MB (−25%) | 25,1 MB (−43%) | 21,4 MB (−52%) |
| Canon R5 CR3 (45 MP, ISO 4000) | 58,1 MB | 50,1 MB (−14%) | **19,0 MB (−67%)** | 54,2 MB (−7%) | 29,6 MB (−49%) | 22,8 MB (−61%) |
| Fujifilm X-T5 RAF compresso (40 MP, ISO 125) | 39,3 MB | 36,0 MB (−8%) | 22,0 MB (−44%) | 34,4 MB (−12%) | 31,4 MB (−20%) | 30,3 MB (−23%) |
| DJI DNG (100 MP, ISO 100) | 121,2 MB | 107,3 MB (−11%) | 40,6 MB (−66%) | 112,9 MB (−7%) | 67,6 MB (−44%) | 54,9 MB (−55%) |

Misure della versione 1.1.0 (formato RAW invariato in 1.2.0; ombre corrette, passo minimo di 1 DN). Le misure su NEF e RAF X-T1 e il confronto con la 1.0.2 sono nel [CHANGELOG](CHANGELOG.md).

Nella 1.3.0 (dithering predefinito, OpenZL, stessi due file ARW da 33 MP): `q050` passa da 18,38 a 19,29 MB (Sony `DSC09167.ARW`) e da 17,47 a 17,56 MB (`_DSC0499.ARW`), con errore per fascia invariato (≤ 0,19σ); `q100` dà 13,91 e 14,39 MB con errore massimo per fascia 0,30σ (limite 0,32σ, teoria 0,289σ). Tabelle complete nel CHANGELOG.

Tempi con 8 core, verifica inclusa: openzl circa 6 s per foto (22 s il DNG DJI da 121 MB, misure su Windows); licmt 92 s per l'ARW (Linux). `q025` con licmt sul CR3: 24,7 MB, il 49% del lossless.

Il guadagno dipende molto da fotocamera e ISO:

- **Sony**: la compressione lossless interna è semplice, quindi c'è molto margine.
- **Canon**: comprime già vicino al limite teorico, quindi in lossless il guadagno viene quasi solo dalle anteprime rimosse.
- **ISO alti**: il rumore fotonico domina e il lossless guadagna poco. Le modalità `q` restano efficaci, perché lavorano proprio sul rumore.

### Benchmark 1.3.1

Il report completo è in [`docs/bench/report.md`](docs/bench/report.md). Copre 6 file (Canon CR3, Fujifilm RAF X-Trans, Sony ARW, DJI DNG e due Nikon D750 NEF) su un Intel Core Ultra 7 355 a 8 thread. Per ogni file ci sono riduzione, tempi di archiviazione, codifica e decodifica, errore aggiunto per fascia di luminosità e mappe del rumore aggiunto. C'è anche il confronto a colori tra originale e ripristinato al 100%, su un ritaglio con dettaglio e uno in ombra. I dati grezzi sono in `results.json` e `results.csv`.

| codec | modalità | riduzione totale | errore aggiunto |
|---|---|---:|---:|
| openzl | lossless | 11,5% | 0 |
| openzl | q025 | 42,3% | ~0,07–0,08σ |
| openzl | q050 | 51,7% | ~0,14–0,15σ |
| openzl | q100 | 61,1% | ~0,29σ |
| licmt | q100 | 71,6% | ~0,29σ |

![riduzione per file](docs/bench/img/reduction.png)

![originale e ripristinato, Nikon D750 ISO 1600](docs/bench/img/compare_DSC1.png)

Per rifare le misure sui tuoi file usa `tools/rawarch_bench.py CARTELLA -o OUT`, che richiede matplotlib. Con `--images-only` genera solo mappe e confronti, senza archiviare. Le opzioni sono descritte con `--help`.

## Formati supportati e limiti

### RAW

- **Supportati e testati**: Canon R5 CR3, Sony 33 MP ARW, DNG DJI, Nikon D3S e D4 NEF, Fujifilm X-T1 (RAF non compresso) e X-T5 (RAF compresso X-Trans). Per ogni nuovo modello di fotocamera, archivia e ripristina qualche file di prova e controllalo in Lightroom prima di fidarti.
- **Fujifilm X-Trans** (dalla 1.1.0): supportato in tutte le modalità. Da verificare i **colori in Lightroom** del DNG X-Trans ripristinato: prova qualche file prima di cancellare gli originali.
- **Canon Dual Pixel RAW**: viene archiviata **solo l'immagine principale**. Il secondo sotto-fotogramma, usato per il micro-aggiustamento della messa a fuoco, va perso.
- **Canon C-RAW e Sony "compressed" (con perdita)**: funzionano. Vengono archiviati i valori già decodificati.
- **Non supportati** (danno errore): Sigma Foveon, sensori monocromatici, CFA a 4 colori, Fujifilm SuperCCD/EXR, Sony pixel-shift (ARQ), Canon sRAW/mRAW.
- Fotocamere uscite dopo la versione di LibRaw installata: aggiorna `rawpy`.

### TIFF

- **Solo lossless, solo OpenZL.** Le modalità `q` si basano sul modello di rumore di un sensore raw lineare. Un TIFF sviluppato (con gamma, demosaicizzato, magari ripulito dal rumore) non lo segue. Se chiedi `q025`/`q050`/`q100` il TIFF viene archiviato in lossless e il manifesto lo registra (`fallback`). Con `--codec licmt` i TIFF usano comunque openzl.
- **Cosa si accetta:** un'immagine per file, in scala di grigi o RGB, a 8, 16, 32 o 64 bit, interi (con o senza segno) o float, con qualunque compressione leggibile (nessuna, LZW, ZIP, JPEG...), a strisce o a riquadri, BigTIFF compresi.
- **Cosa si rifiuta**, con un errore e senza toccare niente: TIFF con più pagine o immagini ridotte, livelli Photoshop (salva il file appiattito), canali alfa o maschere, CMYK, Lab, a palette. Niente viene scartato in silenzio.
- **Cosa torna:** un TIFF con lo stesso nome, gli stessi pixel (verificati con l'impronta SHA-256, bit per bit anche nei float) e gli stessi tag: EXIF, GPS, profilo ICC, XMP, IPTC, risorse Photoshop, risoluzione, orientamento. Il file però è **non compresso** e con un'altra disposizione interna, quindi è più grande dell'originale se questo era compresso. Se serve, ricomprimilo con un qualunque programma lossless.
- **TIFF JPEG.** I pixel archiviati sono quelli decodificati da `imagecodecs`, che vengono ripristinati come RGB non compresso. Il JPEG originale non si riottiene, e un altro decodificatore JPEG potrebbe dare valori leggermente diversi.
- **MakerNote con offset assoluti** (raro nei TIFF): viene copiata byte per byte e potrebbe non essere più leggibile dai programmi. La sua versione decodificata resta in `metadata.json`.
- **Quanto si guadagna.** Su immagini sintetiche realistiche: export RGB a 16 bit 68% dell'originale non compresso (TIFF ZIP con predittore: 79%), RGB a 8 bit 33% (ZIP: 39%), scansione B/N a 16 bit con grana 81%; stack astronomici float32 circa 70%. Su TIFF già compressi il guadagno è minore. Misura sui tuoi file prima di cancellare gli originali.
- **Miniature** (`--thumbs`): fatte dai pixel. I dati lineari scuri (stack astronomici) vengono stirati in automatico, come la STF di PixInsight, altrimenti sarebbero neri.

## Cosa contiene un archivio `.rawa`

È un normale file ZIP (non compresso), apribile con qualunque programma:

| Elemento | Contenuto |
|---|---|
| `manifest.json` | modalità, impronta SHA-256 del file originale, impronta SHA-256 dei pixel, geometria del sensore, livelli di nero e bianco, matrice colore, bilanciamento del bianco, parametri di rumore, versioni del software |
| `metadata.json` | tutti i metadati leggibili dell'originale (EXIF, GPS, maker notes), in JSON |
| `metadata_blobs/` | i blocchi di metadati originali copiati byte per byte: per i CR3 CMT1-4; per i RAF Fujifilm l'intestazione del file, il blocco di intestazione CFA e l'EXIF del JPEG incorporato |
| `dng_tags.json` | solo se l'originale è un DNG (es. DJI): profilo colore, esposizione di base, profilo di rumore e correzioni dell'obiettivo originali, reinseriti nel DNG ripristinato |
| `raw.lict` oppure `raw.zl` | i pixel compressi con `licmt` oppure con OpenZL |
| `LEGGIMI_rawarch.md` | questo documento, così ogni archivio si autodescrive |

Gli archivi di TIFF contengono invece `image.zl` (i pixel compressi con OpenZL) e `tiff_tags.json` (i tag del TIFF copiati byte per byte, compresi EXIF, GPS, profilo ICC e XMP), senza `metadata_blobs/` né `dng_tags.json`.

Il manifesto registra il codec usato e la sua versione. Il formato completo è descritto in [`docs/ARCHIVE_FORMAT.md`](docs/ARCHIVE_FORMAT.md). La miniatura `NOME.rawa.jpg` (con `--thumbs`) sta fuori dall'archivio: si può cancellare senza perdere nulla.

**Cosa viene conservato:** i pixel raw (inclusi i bordi mascherati del sensore), tutti i metadati, il nome e la data del file.

**Cosa NON viene conservato:** le anteprime JPEG incorporate e la struttura binaria del file originale. Non si riottiene il `.CR3` o `.ARW` originale, ma un DNG con gli stessi pixel (in lossless) e gli stessi metadati.

## Prestazioni

**openzl:** circa 6 s per foto da 33-45 MP (lettura, compressione e verifica), 10-15 s nelle modalità `q`; un matrimonio da 3000 foto richiede circa 5 ore. I file vengono elaborati uno alla volta (la parte Python usa 1-1,5 GB su file da 45 MP).

**licmt:** misure su **un solo core**, comprensive di compressione e verifica:

| File | Tempo (1 core) | Stima 8 core | Stima 16 core |
|---|---|---|---|
| ARW 33 MP | ~480 s | ~60 s | ~30 s |
| CR3 45 MP | ~600 s | ~75 s | ~40 s |

Il ripristino richiede circa metà di quei tempi.

**Attenzione ai volumi.** Un matrimonio da 3000 ARW su 8 core richiede circa 50 ore. È un lavoro da far girare di notte o nel fine settimana, non in tempo reale.

**RAM:** circa 135 MB per processo di `licmt`, più 1-1,5 GB per Python su file da 45 MP. Su 16 core servono circa 3,5 GB. Se la RAM non basta, usa `-j` con un valore più basso.

## Avvertenze importanti

### Riproducibilità della compilazione di licmt

`licmt` usa calcoli in virgola mobile. Sono identici su tutte le CPU moderne **solo se** il compilatore non riordina né fonde le operazioni.

- Compila **sempre** con il `Makefile` fornito, che usa `-O2 -ffp-contract=off -fno-fast-math`.
- **Mai** `-ffast-math`, mai x87 a 32 bit. Il codice si rifiuta di compilare in questi casi.
- Esempio reale verificato durante lo sviluppo: compilando con `-O3 -march=native` **senza** `-ffp-contract=off`, `licmt` funziona perfettamente con sé stesso, ma produce un flusso diverso. Un archivio creato con quella versione non si leggerebbe con la versione standard, e viceversa. Il self-test di licmt (`make test`) intercetta proprio questo caso.
- Testato su x86-64 Linux con gcc e su Windows x86-64 (build MinGW-w64, test superati). **Prima di affidarti a un Mac Apple Silicon o ARM**, esegui `make test` di licmt e prova a ripristinare su quella macchina un archivio creato su un'altra.

**OpenZL.** Il programma `zli` dichiara di **non garantire la stabilità tra versioni**. Ogni archivio registra la versione di `zli` e del formato dei dati OpenZL. Prima di aggiornare `zli`, esegui `verify` su qualche archivio esistente con la nuova versione; se non li legge, conserva la versione vecchia (per esempio in `../dist/`) insieme agli archivi. Verificato: archivi openzl creati su Windows letti su Linux e viceversa, con `zli` 0.3.0.

### Non si riottiene il file originale

Il ripristino produce un **DNG**, non il CR3 o ARW. In modalità lossless i pixel sono garantiti identici: l'impronta SHA-256 dei pixel decodificati viene confrontata con quella dell'originale a ogni verifica e ripristino. Il file però è diverso.

- **Colori.** Il DNG usa la matrice colore di LibRaw (derivata da quella Adobe, un solo illuminante D65). Lightroom potrebbe mostrare colori leggermente diversi da quelli dell'import del CR3 o ARW, e potrebbe non offrire i profili "Camera Standard/Faithful…". Prova su un file campione prima di cancellare gli originali.
- **Correzione obiettivo.** Il DNG contiene il modello dell'obiettivo, ma il riconoscimento automatico del profilo in Lightroom non è garantito. Verifica su un campione.
- **Esposizione di base.** Adobe applica a ogni modello di fotocamera una "BaselineExposure" propria; nel DNG è 0. Lo stesso file potrebbe apparire leggermente più chiaro o più scuro (tipicamente meno di mezzo stop).
- **Originali già in DNG (DJI e simili).** Il DNG ripristinato riceve gli stessi tag dell'originale: matrici colore e profilo incorporato (mappe di tinta e saturazione, curva tonale), BaselineExposure, NoiseProfile, bilanciamento del bianco, nome univoco della fotocamera, ritagli predefiniti e **OpcodeList** (correzione di distorsione e vignettatura dell'obiettivo). I tag legati alla geometria vengono copiati solo se l'area utile ripristinata coincide con quella originale; in caso contrario `restore` stampa un AVVISO. **Gli archivi DJI creati con la prima versione di rawarch (senza `dng_tags.json`) non contengono questi dati**: se hai ancora gli originali, ricreali.
- I DNG ripristinati sono **non compressi** (circa 2 byte per pixel: ~90 MB per un R5). Se li tieni, Adobe DNG Converter li può ricomprimere.

### Le modifiche non sono nell'archivio

Rawarch archivia il raw e i metadati della fotocamera. Ritocchi, ritagli, preset, valutazioni e parole chiave di Lightroom stanno nel **catalogo** o nei file **XMP**, non nell'archivio. Un DNG ripristinato viene visto da Lightroom come una foto nuova.

Per conservare le modifiche: archivia anche il catalogo di Lightroom, oppure esporta i file XMP (Metadati → Salva metadati su file) e conservali accanto agli archivi.

### Metadati

- **Nell'archivio** ci sono tutti: in `metadata.json`, e per CR3 e RAF anche i blocchi originali byte per byte. Nei RAF Fujifilm gli EXIF vengono letti dal JPEG incorporato; le maker notes Fujifilm restano nel blocco `EXIF.tiff`.
- **Dentro il DNG**, tutti i metadati originali sono incorporati nel campo `DNGPrivateData`, ma i programmi ne leggono solo una parte.
- **Visibili in Lightroom** sono solo: fotocamera, numero di serie, data e ora di scatto, tempo, diaframma, ISO, focale, obiettivo, autore e copyright. **Il GPS non viene scritto in forma leggibile nel DNG** (resta in `metadata.json`).

### Modalità con perdita (`q025`, `q050`, `q100`)

- Sono **irreversibili**. L'archivio indica sempre la modalità usata (`info`), e lo stesso vale per il campo ImageDescription del DNG.
- **Dithering sottrattivo** (dalla 1.3.0, formato 4, attivo per difetto in tutte le modalità `q`): prima di arrotondare, a ogni pixel viene aggiunto un valore pseudo-casuale in (−0,5, 0,5) di passo, derivato da SplitMix64 dal seme (i primi 8 byte dello SHA-256 del file originale) e dall'indice del pixel nel sensore; in decodifica lo stesso valore viene sottratto. L'errore di quantizzazione resta entro ±k/2 ma diventa uniforme e indipendente dall'immagine, senza bias né bande nelle zone sfumate; è ciò che rende utilizzabile il passo più grosso di `q100` (1 σ, errore RMS teorico 0,289σ). Il generatore è specificato in [`docs/ARCHIVE_FORMAT.md`](docs/ARCHIVE_FORMAT.md) con valori di test; lo stesso file archiviato due volte con le stesse versioni dà archivi identici byte per byte. `--no-dither` disattiva il dithering. Nelle ombre profonde, dove il passo è 1 DN, l'arrotondamento agli interi domina comunque (atteso, non un difetto).
- Nelle modalità `q`, anche i pixel fuori dall'immagine (bordi mascherati, padding dei Sony) vengono quantizzati e possono cambiare: non sono immagine e non finiscono nel DNG ripristinato. L'errore aggiunto riportato si riferisce solo all'area visibile.
- **Ombre profonde negli archivi creati prima della 1.1.0.** Fino alla 1.0.2 la trasformazione usava un offset che entrava anche nel modello di rumore: vicino al nero il passo era molto più grande del previsto. Misurato su un Nikon D3S a ISO 3200 in `q050`: 1,28σ al nero o sotto e 0,74σ tra 1 e 9 DN sopra il nero, invece di circa 0,15σ; l'errore medio riportato (0,52σ su quel file) lo nascondeva solo in parte. Le scene scure (astrofotografia, notturni) sono le più colpite. Dalla 1.1.0 il passo è k·σ a ogni livello (≤ 0,20σ in `q050` e ≤ 0,11σ in `q025` in ogni fascia; ≤ 0,32σ in `q100` dalla 1.3.0) e i file `q` sono più grandi, soprattutto quelli scuri (vedi CHANGELOG). Gli archivi vecchi si leggono esattamente come prima e non vengono riscritti: se hai ancora gli originali di foto scure archiviate in `q025`/`q050`, ricreali.
- Il modello di rumore viene stimato automaticamente su ogni file, escludendo i blocchi con pixel saturi (anche quando la saturazione reale di una fase CFA è sotto il `white_level` dichiarato, come il verde del Nikon D90), e l'errore aggiunto viene misurato fascia per fascia. Se la stima fallisce (immagini senza zone uniformi, file anomali) o se una fascia con almeno lo 0,5% dei pixel supera il limite (0,11σ in `q025`, 0,20σ in `q050`, 0,32σ in `q100`), rawarch ripiega sulla modalità meno lossy successiva: `q100` → `q050` → `q025` → `lossless` (`q050` → `q025` → `lossless`, `q025` → `lossless`). Il file viene archiviato con la prima modalità che rispetta il limite, con un AVVISO e la riga `OK` che termina con "in q050 invece di q100" (o "in lossless invece di q025/q050/q100"); solo se nessuna modalità passa si arriva al lossless. Nessun archivio lossy esce dai limiti; il manifesto registra la modalità richiesta, il motivo e l'elenco dei passi scartati (`fallback`).
- I pixel saturi restano esattamente saturi, così la ricostruzione delle alte luci in Lightroom si comporta come sull'originale.
- Per astrofotografia scientifica (fotometria, calibrazione con dark e flat) usa `lossless`. Per panoramiche e immagini estetiche, `q025` è indistinguibile.
- Il rumore aggiunto è proporzionale a quello già presente, quindi resta invisibile anche con stretch e sviluppi molto spinti. Misurato sui file di prova sviluppati con +4 e +7 EV: rumore nelle ombre aumentato al massimo dello 0,4% in `q025` e dell'1,5% in `q050` (fino al 6,7% con la 1.0.2); le differenze dall'originale sono grana fine e uniforme, senza bande né macchie. Fai comunque una prova con il tuo flusso di lavoro (denoise AI incluso) prima di convertire un intero archivio.
- Dove il passo calcolato sarebbe sotto 1 DN (sensori con rumore di lettura molto basso, soprattutto in `q025`) il passo resta di 1 DN: quei pixel, i più scuri, vengono conservati esattamente e l'arrotondamento agli interi domina comunque l'errore (con o senza dithering).
- **DNG DJI.** I pixel di questi DNG sono già elaborati nel drone (valori a passi di 3 DN, rumore correlato tra pixel vicini): la stima del rumore legge meno rumore di quello reale, quindi il passo è più fine del previsto e i file `q` un po' più grandi, mai peggiori. Alcuni pixel superano il livello di bianco dichiarato (65535 contro 62400): nelle modalità `q` diventano esattamente il bianco, che è comunque il valore a cui ogni programma li taglia.

### Integrità e backup

Rawarch **non sostituisce un backup**. Un singolo byte corrotto in un `.rawa` rende illeggibile almeno un riquadro dell'immagine, e la verifica segnala il file come danneggiato.

- Mantieni almeno due copie su supporti diversi, una delle quali fuori sede.
- Esegui `verify` dopo ogni copia e periodicamente.
- Facoltativo ma utile: aggiungi dati di recupero PAR2 per cartella (`par2 create -r10 recupero.par2 *.rawa`). Permettono di riparare file parzialmente corrotti.

### Procedura consigliata prima di cancellare gli originali

1. `make test` nel progetto licmt (se usi licmt): deve passare.
2. Archivia una cartella di prova.
3. `restore` di 3-5 file di prova, poi aprili in Lightroom accanto agli originali e controlla colori, profilo dell'obiettivo ed esposizione.
4. Archivia tutto. Il riepilogo finale non deve mostrare righe `ERRORE`.
5. Copia gli archivi sui supporti definitivi ed esegui `verify` **sulle copie**.
6. Conserva insieme agli archivi: le cartelle `rawarch` e `licmt` (sorgenti inclusi), il programma `zli` usato, il catalogo o gli XMP di Lightroom e, per i primi tempi, qualche file originale come controllo.
7. Solo a questo punto, cancella gli originali.

`--delete-originals` (nella GUI "Delete originals after compressing") **elimina definitivamente** ogni originale subito dopo la verifica del suo archivio (niente Cestino): è comodo, ma salta i passi 3-6. Usalo solo dopo aver fatto almeno una volta questa procedura con la stessa fotocamera; la cancellazione è irreversibile, quindi assicurati che gli archivi siano copiati anche altrove.

## Leggibilità nel lungo periodo

- Il formato è volutamente semplice: ZIP, JSON e un flusso compresso (documentato in `licmt.c`, oppure un frame OpenZL; la trasformazione è descritta in [`docs/ARCHIVE_FORMAT.md`](docs/ARCHIVE_FORMAT.md)).
- Per **ripristinare** servono solo Python, `numpy` e `licmt` o `zli` (`pidng` è incluso; il TIFF lo scrive rawarch stesso). `rawpy`, `tifffile` e `imagecodecs` servono solo per archiviare.
- Conserva le cartelle `rawarch` e `licmt` (sorgenti inclusi) e il programma `zli` usato insieme agli archivi, oppure annota le versioni usate: ogni archivio le registra nel manifesto. `licmt.c` è C standard, tra i linguaggi con più probabilità di essere ancora compilabili fra 10-20 anni. OpenZL è un progetto open source di Meta (licenza BSD): conserva anche i sorgenti della versione usata (tag `v0.3.0`).
- Il campo `format_version` nel manifesto permette di riconoscere le versioni del formato: 1 = rawarch 1.0.x (solo licmt, trasformazione lossy `offset_v1`), 2 = rawarch 1.1.0–1.2.0 (codec, disposizione dei pixel e trasformazione lossy `anscombe_c1` registrati nel manifesto), 3 = TIFF (rawarch ≥ 1.2.0), 4 = RAW di rawarch ≥ 1.3.0 (dithering sottrattivo e `required_features`). Rawarch 1.3.0 legge tutti e quattro e scrive i RAW in formato 4 e i TIFF in formato 3; le versioni 1.0.x rifiutano i formati 2–4, le 1.1.x i formati 3–4, le 1.2.x il formato 4.

## Come funziona

1. **Lettura.** LibRaw (tramite `rawpy`) decodifica il mosaico completo (Bayer 2×2 o X-Trans 6×6); i metadati vengono letti direttamente dal file.
2. **Solo per `q025`, `q050` e `q100`.** Il rumore del file viene stimato confrontando coppie di pixel vicini dello stesso colore (orizzontali, verticali o diagonali; nel Bayer i due verdi di ogni quadrato 2×2) nelle zone uniformi, secondo il modello σ² = g·S + r. Ogni pixel viene poi trasformato in modo che il suo rumore valga 1 (trasformazione di Anscombe generalizzata; sotto il nero prosegue come retta con la stessa pendenza) e arrotondato con un passo di 0,25, 0,5 o 1,0, con dithering sottrattivo (predefinito). Il passo resta sempre una frazione fissa del rumore del pixel stesso, anche nelle ombre più profonde, ma non scende mai sotto 1 DN: i valori raw sono interi, e un passo più fine costerebbe bit senza conservare nulla in più.
3. **Compressione (`licmt`).** Il mosaico viene diviso in riquadri da 512×512, ciascuno compresso in modo indipendente su un core diverso. In ogni riquadro, separazione nei quattro piani colore, previsione di ogni pixel tramite una decina di predittori combinati (minimi quadrati adattivi), modelli di probabilità contestuali e codifica aritmetica. Per X-Trans licmt usa la stessa modalità a 2×2: misurata, è la più efficace anche su quel mosaico.
   **Compressione (`openzl`).** I piani di fase del mosaico (4 per il Bayer, 36 per X-Trans) vengono messi uno sotto l'altro; ogni riga viene sostituita dalla differenza con la riga precedente, e le differenze vengono codificate in zigzag (numeri piccoli, positivi o negativi, diventano numeri piccoli). Tutto è esattamente invertibile. Il risultato passa a OpenZL al livello massimo (22), con il profilo per numeri a 16 bit.
4. **Verifica.** Decompressione completa e confronto dell'impronta SHA-256 dei pixel.
5. **Ripristino.** Decompressione, verifica dell'impronta, scrittura di un DNG 1.4 con la geometria e i parametri colore della fotocamera.

Perché non si può comprimere di più in lossless: la maggior parte dei bit di un raw è rumore fotonico, cioè informazione realmente casuale. Per il teorema di codifica di sorgente di Shannon non si può rappresentare con meno bit della sua entropia. Su questi file `licmt` arriva a pochi punti percentuali da quel limite.

## Sviluppo e test

I test si trovano in `tests/`:

```bash
python3 tests/test_end_to_end.py       # test completo su DNG sintetici, qualche minuto
python3 tests/test_compat.py           # compatibilità con archivi creati da versioni precedenti
python3 -m pytest tests/test_gui.py    # GUI fuori schermo (richiede PySide6 e pytest-qt)
```

Le build per gli eseguibili singoli (Windows, Linux e `Rawarch.app` su macOS) sono descritte in [`packaging/README.md`](packaging/README.md). Il codice di rawarch è vibe-coded: fidati dei test, non dell'autore.
