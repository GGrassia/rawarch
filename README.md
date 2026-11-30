# rawarch — archiviazione compatta di file RAW

`rawarch` comprime file RAW (testato su Canon CR3 e Sony ARW) in archivi `.rawa` molto più piccoli e li ripristina come **DNG** pronti da sviluppare in Lightroom, Capture One, darktable, RawTherapee, ecc.

Ci sono tre modalità:

| Modalità | Cosa conserva | Uso consigliato |
|---|---|---|
| `lossless` | i pixel raw **identici bit per bit** a quelli dell'originale | tutto ciò che non vuoi toccare nemmeno di un bit |
| `q025` | pixel quantizzati con passo 0,25 σ del rumore (rumore totale +0,5%) | archivio con riduzione forte, differenza non percepibile |
| `q050` | pixel quantizzati con passo 0,5 σ del rumore (rumore totale +1,9%) | archivio con riduzione massima |

Le modalità `q025` e `q050` sono **con perdita**: ciò che scartano non si recupera più.

---

## 1. Risultati misurati

Misure sui due file di prova (anteprime incorporate rimosse, metadati conservati):

| File | Originale | lossless | q050 |
|---|---|---|---|
| Sony ARW (33 MP, ISO basso) | 44,4 MB | 27,8 MB (−37%) | — |
| Canon R5 CR3 (45 MP, ISO 4000) | 58,1 MB | ~50,4 MB (−13%) | **17,2 MB (−70%)** |

Stime da ritagli per la modalità `q025` sul CR3: circa il 48% del lossless.

Il guadagno dipende molto da fotocamera e ISO:
- **Sony**: la compressione lossless interna è semplice, quindi c'è molto margine.
- **Canon**: comprime già vicino al limite teorico, quindi in lossless il guadagno viene quasi solo dalle anteprime rimosse.
- **ISO alti**: il rumore fotonico domina e il lossless guadagna poco. Le modalità `q` restano efficaci, perché lavorano proprio sul rumore.

---

## 2. Installazione

rawarch usa il compressore **licmt**, che è un progetto separato (cartella `../licmt`). Va compilato e testato per primo.

Requisiti: Python ≥ 3.9, un compilatore C (gcc o clang), sistema a 64 bit: Linux, macOS o **Windows** (nativo, vedi sotto).

```bash
cd licmt
make && make test                      # compila licmt; entrambi i test devono passare
cd ../rawarch
pip install -r requirements.txt        # oppure: pip install .   (installa anche il comando "rawarch")
python3 tests/test_end_to_end.py       # test completo su un DNG sintetico, meno di un minuto
python3 rawarch.py --version
```

**Windows nativo:** compila licmt con `build-windows.bat` (serve gcc MinGW-w64, per esempio da MSYS2 o WinLibs) oppure usa un `licmt.exe` già compilato, poi esegui `python tests\selftest.py` e `python tests\run_vectors.py` nella cartella licmt: **devono passare entrambi prima di usare gli archivi su quella macchina**. Il resto è identico: `pip install -r requirements.txt` e `python rawarch.py ...`.

rawarch cerca `licmt` in quest'ordine: variabile `RAWARCH_LICMT`, accanto a `rawarch.py`, nel progetto affiancato `../licmt/licmt`, nel `PATH`. All'avvio controlla la versione del bitstream di licmt, e ogni archivio registra le versioni di rawarch e licmt usate.

**Esegui `make test` di licmt su ogni macchina e dopo ogni ricompilazione.** Controlla che questa compilazione produca esattamente gli stessi bit della versione di riferimento: è la garanzia che gli archivi creati su un computer si leggono su un altro (vedi §6.1).

## 3. Uso

### Archiviare

```bash
# un file
python3 rawarch.py archive IMG_0001.CR3 -o /archivio/matrimonio_rossi

# una cartella intera (ricorsiva), mantenendo le sottocartelle
python3 rawarch.py archive /foto/2026-06-14_matrimonio -o /archivio/2026-06-14 --keep-tree

# modalità con perdita
python3 rawarch.py archive /foto/panoramica_via_lattea -o /archivio/pano --mode q025
```

Per ogni file stampa dimensione prima e dopo, tempo e, nelle modalità `q`, l'errore aggiunto in unità di σ. Ogni archivio viene **decompresso e verificato automaticamente** prima di essere scritto con il nome definitivo: un file `.rawa` presente è un file già verificato. In caso di errore resta solo un `.rawa.partial`, da cancellare.

### Ripristinare in DNG

```bash
python3 rawarch.py restore /archivio/matrimonio_rossi -o /lavoro/da_rieditare
python3 rawarch.py restore /archivio/2026-06-14/IMG_0001.rawa -o .
```

Il DNG prende il nome dell'originale (`IMG_0001.dng`) e la sua data di modifica.

### Verificare un archivio (senza ripristinarlo)

```bash
python3 rawarch.py verify /archivio            # ricorsivo
```

Conviene eseguirlo dopo ogni copia su un nuovo disco o supporto, e periodicamente (per esempio una volta l'anno).

### Ispezionare

```bash
python3 rawarch.py info IMG_0001.rawa          # manifesto: modalità, impronte, parametri di rumore, EXIF principali
```

### Opzioni comuni

- `-j N`: numero di processi paralleli (predefinito: tutti i core). Abbassalo se la RAM non basta (§5).
- `--no-verify`: salta la verifica e dimezza il tempo. **Sconsigliato** per un archivio.

---

## 4. Cosa contiene un archivio `.rawa`

È un normale file ZIP (non compresso), apribile con qualunque programma:

| Elemento | Contenuto |
|---|---|
| `manifest.json` | modalità, impronta SHA-256 del file originale, impronta SHA-256 dei pixel, geometria del sensore, livelli di nero e bianco, matrice colore, bilanciamento del bianco, parametri di rumore, versioni del software |
| `metadata.json` | tutti i metadati leggibili dell'originale (EXIF, GPS, maker notes), in JSON |
| `metadata_blobs/` | per i CR3, i blocchi di metadati originali copiati byte per byte (CMT1-4) |
| `dng_tags.json` | solo se l'originale è un DNG (es. DJI): profilo colore, esposizione di base, profilo di rumore e correzioni dell'obiettivo originali, reinseriti nel DNG ripristinato |
| `raw.lict` | i pixel compressi con `licmt` |
| `LEGGIMI_rawarch.md` | questo documento, così ogni archivio si autodescrive |

**Cosa viene conservato:** i pixel raw (inclusi i bordi mascherati del sensore), tutti i metadati, il nome e la data del file.

**Cosa NON viene conservato:** le anteprime JPEG incorporate e la struttura binaria del file originale. Non si riottiene il `.CR3` o `.ARW` originale, ma un DNG con gli stessi pixel (in lossless) e gli stessi metadati.

---

## 5. Prestazioni

Misure su **un solo core**, comprensive di compressione e verifica:

| File | Tempo (1 core) | Stima 8 core | Stima 16 core |
|---|---|---|---|
| ARW 33 MP | ~480 s | ~60 s | ~30 s |
| CR3 45 MP | ~600 s | ~75 s | ~40 s |

Il ripristino richiede circa metà di quei tempi.

**Attenzione ai volumi.** Un matrimonio da 3000 ARW su 8 core richiede circa 50 ore. È un lavoro da far girare di notte o nel fine settimana, non in tempo reale.

**RAM:** circa 135 MB per processo di `licmt`, più 1-1,5 GB per Python su file da 45 MP. Su 16 core servono circa 3,5 GB. Se la RAM non basta, usa `-j` con un valore più basso.

---

## 6. Avvertenze importanti (gotcha)

### 6.1 Riproducibilità della compilazione: la più importante

`licmt` usa calcoli in virgola mobile. Sono identici su tutte le CPU moderne **solo se** il compilatore non riordina né fonde le operazioni.

- Compila **sempre** con il `Makefile` fornito, che usa `-O2 -ffp-contract=off -fno-fast-math`.
- **Mai** `-ffast-math`, mai x87 a 32 bit. Il codice si rifiuta di compilare in questi casi.
- Esempio reale, verificato durante lo sviluppo: compilando con `-O3 -march=native` **senza** `-ffp-contract=off`, `licmt` funziona perfettamente con sé stesso, ma produce un flusso diverso. Un archivio creato con quella versione non si leggerebbe con la versione standard, e viceversa. il self-test di licmt (`make test`) intercetta proprio questo caso.
- Testato su x86-64 Linux con gcc; la build Windows (MinGW-w64) compila ma va verificata con i test sulla macchina Windows. **Prima di affidarti a un Mac Apple Silicon o ARM**, esegui `make test` di licmt e prova a ripristinare su quella macchina un archivio creato su un'altra.

### 6.2 Non si riottiene il file originale

Il ripristino produce un **DNG**, non il CR3 o ARW. In modalità lossless i pixel sono garantiti identici: l'impronta SHA-256 dei pixel decodificati viene confrontata con quella dell'originale a ogni verifica e ripristino. Il file però è diverso.

- **Colori.** Il DNG usa la matrice colore di LibRaw (derivata da quella Adobe, un solo illuminante D65). Lightroom potrebbe mostrare colori leggermente diversi da quelli dell'import del CR3 o ARW, e potrebbe non offrire i profili "Camera Standard/Faithful…". Prova su un file campione prima di cancellare gli originali.
- **Correzione obiettivo.** Il DNG contiene il modello dell'obiettivo, ma il riconoscimento automatico del profilo in Lightroom non è garantito. Verifica su un campione.
- **Esposizione di base.** Adobe applica a ogni modello di fotocamera una "BaselineExposure" propria; nel DNG è 0. Lo stesso file potrebbe apparire leggermente più chiaro o più scuro (tipicamente meno di mezzo stop).
- **Originali già in DNG (DJI e simili).** Il DNG ripristinato riceve gli stessi tag dell'originale: matrici colore e profilo incorporato (mappe di tinta e saturazione, curva tonale), BaselineExposure, NoiseProfile, bilanciamento del bianco, nome univoco della fotocamera, ritagli predefiniti e **OpcodeList** (correzione di distorsione e vignettatura dell'obiettivo). I tag legati alla geometria vengono copiati solo se l'area utile ripristinata coincide con quella originale; in caso contrario `restore` stampa un AVVISO.
  **Gli archivi DJI creati con la prima versione di rawarch (senza `dng_tags.json`) non contengono questi dati**: se hai ancora gli originali, ricreali.
- I DNG ripristinati sono **non compressi** (circa 2 byte per pixel: ~90 MB per un R5). Se li tieni, Adobe DNG Converter li può ricomprimere.

### 6.3 Le tue modifiche NON sono nell'archivio

`rawarch` archivia il raw e i metadati della fotocamera. Ritocchi, ritagli, preset, valutazioni e parole chiave di Lightroom stanno nel **catalogo** o nei file **XMP**, non nell'archivio. Un DNG ripristinato viene visto da Lightroom come una foto nuova.

Per conservare le modifiche: archivia anche il catalogo di Lightroom, oppure esporta i file XMP (Metadati → Salva metadati su file) e conservali accanto agli archivi.

### 6.4 Metadati

- **Nell'archivio** ci sono tutti: in `metadata.json`, e per i CR3 anche i blocchi originali byte per byte.
- **Dentro il DNG**, tutti i metadati originali sono incorporati nel campo `DNGPrivateData`, ma i programmi ne leggono solo una parte.
- **Visibili in Lightroom** sono solo: fotocamera, numero di serie, data e ora di scatto, tempo, diaframma, ISO, focale, obiettivo, autore e copyright. **Il GPS non viene scritto in forma leggibile nel DNG** (resta in `metadata.json`).

### 6.5 Modalità con perdita (`q025`, `q050`)

- Sono **irreversibili**. L'archivio indica sempre la modalità usata (`info`), e lo stesso vale per il campo ImageDescription del DNG.
- Nelle modalità `q`, anche i pixel fuori dall'immagine (bordi mascherati, padding dei Sony) vengono quantizzati e possono cambiare: non sono immagine e non finiscono nel DNG ripristinato. L'errore aggiunto riportato si riferisce solo all'area visibile.
- Il modello di rumore viene stimato automaticamente su ogni file. Se la stima fallisce (immagini senza zone uniformi, file anomali), quel file dà errore: archivialo in `lossless`.
- I pixel saturi restano esattamente saturi, così la ricostruzione delle alte luci in Lightroom si comporta come sull'originale.
- Per astrofotografia scientifica (fotometria, calibrazione con dark e flat) usa `lossless`. Per panoramiche e immagini estetiche, `q025` è indistinguibile.
- Il rumore aggiunto è proporzionale a quello già presente, quindi resta invisibile anche con stretch e sviluppi molto spinti. Fai comunque una prova con il tuo flusso di lavoro (denoise AI incluso) prima di convertire un intero archivio.

### 6.6 File non supportati, o supportati in parte

- **Non supportati** (danno errore): Fujifilm X-Trans, Sigma Foveon, sensori monocromatici, Sony pixel-shift (ARQ), Canon sRAW/mRAW.
- **Canon Dual Pixel RAW**: viene archiviata **solo l'immagine principale**. Il secondo sotto-fotogramma, usato per il micro-aggiustamento della messa a fuoco, va perso.
- **Canon C-RAW e Sony "compressed" (con perdita)**: funzionano. Vengono archiviati i valori già decodificati.
- Fotocamere uscite dopo la versione di LibRaw installata: aggiorna `rawpy`.
- **Testato su due soli file** (Canon R5 e Sony 33 MP). Per ogni nuovo modello di fotocamera, archivia e ripristina qualche file di prova e controllalo in Lightroom.

### 6.7 Integrità e backup

`rawarch` **non sostituisce un backup**. Un singolo byte corrotto in un `.rawa` rende illeggibile almeno un riquadro dell'immagine, e la verifica segnala il file come danneggiato.

- Mantieni almeno due copie su supporti diversi, una delle quali fuori sede.
- Esegui `verify` dopo ogni copia e periodicamente.
- Facoltativo ma utile: aggiungi dati di recupero PAR2 per cartella (`par2 create -r10 recupero.par2 *.rawa`). Permettono di riparare file parzialmente corrotti.

---

## 7. Procedura consigliata prima di cancellare gli originali

1. `make test` nel progetto licmt: deve passare.
2. Archivia una cartella di prova.
3. `restore` di 3-5 file di prova, poi aprili in Lightroom accanto agli originali e controlla colori, profilo dell'obiettivo ed esposizione.
4. Archivia tutto. Il riepilogo finale non deve mostrare righe `ERRORE`.
5. Copia gli archivi sui supporti definitivi ed esegui `verify` **sulle copie**.
6. Conserva insieme agli archivi: le cartelle `rawarch` e `licmt` (sorgenti inclusi), il catalogo o gli XMP di Lightroom e, per i primi tempi, qualche file originale come controllo.
7. Solo a questo punto, cancella gli originali.

---

## 8. Come funziona

1. **Lettura.** LibRaw (tramite `rawpy`) decodifica il mosaico Bayer completo; i metadati vengono letti direttamente dal file.
2. **Solo per `q025` e `q050`.** Il rumore del file viene stimato confrontando i due pixel verdi di ogni quadrato 2×2 nelle zone uniformi, secondo il modello σ² = g·S + r. Ogni pixel viene poi trasformato in modo che il suo rumore valga 1 (trasformazione di Anscombe generalizzata) e arrotondato con un passo di 0,25 o 0,5. Il passo resta sempre una frazione fissa del rumore del pixel stesso.
3. **Compressione (`licmt`).** Il mosaico viene diviso in riquadri da 512×512, ciascuno compresso in modo indipendente su un core diverso. In ogni riquadro, separazione nei quattro piani colore, previsione di ogni pixel tramite una decina di predittori combinati (minimi quadrati adattivi), modelli di probabilità contestuali e codifica aritmetica.
4. **Verifica.** Decompressione completa e confronto dell'impronta SHA-256 dei pixel.
5. **Ripristino.** Decompressione, verifica dell'impronta, scrittura di un DNG 1.4 con la geometria e i parametri colore della fotocamera.

Perché non si può comprimere di più in lossless: la maggior parte dei bit di un raw è rumore fotonico, cioè informazione realmente casuale. Per il teorema di codifica di sorgente di Shannon non si può rappresentare con meno bit della sua entropia. Su questi file `licmt` arriva a pochi punti percentuali da quel limite.

---

## 9. Leggibilità nel lungo periodo

- Il formato è volutamente semplice: ZIP, JSON e un flusso compresso documentato in `licmt.c`.
- Per **ripristinare** servono solo Python, `numpy`, `pidng` e `licmt`. `rawpy` serve solo per archiviare.
- Conserva entrambe le cartelle (`rawarch` e `licmt`, sorgenti inclusi) insieme agli archivi, oppure annota le versioni usate: ogni archivio le registra nel manifesto. `licmt.c` è C standard, tra i linguaggi con più probabilità di essere ancora compilabili fra 10-20 anni.
- Il campo `format_version` nel manifesto permette di riconoscere future versioni del formato.
