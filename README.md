# Netwatch

Lagani agent za praćenje mreže: **ICMP ping** prema konfiguriranim ciljevima, **SQLite** za povijest, detekcija **ispada** (outage start/end), opcijski **FastAPI** za čitanje podataka i **Streamlit** nadzornu ploču s grafovima.

---

## Što je uključeno

| Dio | Opis |
|-----|------|
| **Agent** (`main.py`) | Petlja pingova, zapis uzoraka, outage detektor, rotirajući `netwatch.log`. Radi s **stdlib** — nije nužno `pip install` za sam agent. |
| **Konfiguracija** (`config.py`) | Lista ciljeva `TARGETS` (`name` + `ip` ili FQDN), `POLL_INTERVAL` (s). |
| **Monitor** (`monitor.py`) | Sistemski `ping` (Linux iputils / Windows), do **3 pokušaja** po cilju s kratkom pauzom pri neuspjehu. |
| **Pohrana** (`storage.py`) | SQLite: `ping_samples` (svaki krug), `events` (`OUTAGE_START` / `OUTAGE_END`). |
| **API** (`api.py`) | `GET /events`, `GET /status` — FastAPI + uvicorn. |
| **Dashboard** (`dashboard.py`) | Uptime, tablica outagea, **ping tijek** (linijski graf), **downtime** stubičasti graf (matplotlib). **Live osvježavanje** (`st.fragment`, Streamlit ≥ 1.33). |
| **Email** (`email_notify.py`) | SMTP (stdlib): obavijesti na **OUTAGE_START/END** i opcijski **periodični digest** (okolina). |
| **Stack** (`run_stack.py`) | Jedan terminal: **agent + Streamlit** kao podprocesi (praktično na Windowsu). |
| **Reset baze** (`reset_db.py`) | Brisanje cijele povijesti (`ping_samples` + `events`). |
| **systemd** (`deploy/netwatch.service`) | Predložak za Ubuntu headless. |

---

## Zahtjevi

- **Python** 3.10 ili noviji  
- **`ping`** u `PATH`u — na Ubuntu paket **`iputils-ping`**  
- Za **API / dashboard**: ovisnosti iz `requirements.txt` (FastAPI, uvicorn, Streamlit ≥ **1.33**, pandas, matplotlib)  
- Na Windowsu uobičajeno postoji `ping.exe`

---

## Brzi start

### Linux / macOS

```bash
cd netwatch
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt    # za API i dashboard; agent može i bez ovoga
python3 main.py
```

### Windows (PowerShell)

```powershell
cd C:\putanja\do\netwatch
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

Ako aktivacija ne radi, koristi punu putanju:

```powershell
.\venv\Scripts\python.exe main.py
.\venv\Scripts\streamlit.exe run dashboard.py
```

Ako PowerShell blokira skripte:

```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
```

### Dva procesa za puni prikaz (agent + dashboard)

1. **Agent** (punjenje baze):

   ```bash
   python main.py
   ```

2. **Dashboard** (u drugom terminalu):

   ```bash
   streamlit run dashboard.py
   ```

   Otvori se preglednik na **http://localhost:8501**. Podaci se osvježavaju automatski (interval ≈ `POLL_INTERVAL`, min. 1 s).

### Jedan terminal: agent + dashboard (`run_stack.py`)

Na Windowsu (ili bilo gdje) možeš pokrenuti oba procesa odjednom:

```bash
python run_stack.py
```

Pokreće **`main.py`** i **`streamlit run dashboard.py`** kao podprocese; **Ctrl+C** gasi oba. Za stroj bez lokalnog preglednika (npr. Ubuntu):

```bash
export NETWATCH_STREAMLIT_HEADLESS=1
python3 run_stack.py
```

| Varijabla | Značenje |
|-----------|----------|
| `NETWATCH_STREAMLIT_ADDRESS` | Zadano `0.0.0.0` |
| `NETWATCH_STREAMLIT_PORT` | Zadano `8501` |
| `NETWATCH_STREAMLIT_HEADLESS` | `1` / `true` — `--server.headless true` |

### Email izvještaji (SMTP)

Uključuje se postavljanjem **`NETWATCH_SMTP_HOST`** i adresa primatelja (vidi tablicu ispod). Agent šalje mail na **OUTAGE_START** i **OUTAGE_END** ako je `NETWATCH_EMAIL_OUTAGE=1` (zadano). **Digest** (tekstualni sažetak stanja i zadnjih događaja): postavi npr. `NETWATCH_EMAIL_DIGEST_HOURS=24`; `0` ili prazno = isključeno.

Primjer (Gmail): generiraj **app password**, port **587** + STARTTLS ili **465** + `NETWATCH_SMTP_SSL=1`.

```bash
export NETWATCH_SMTP_HOST=smtp.gmail.com
export NETWATCH_SMTP_PORT=587
export NETWATCH_SMTP_USER=tvoj@gmail.com
export NETWATCH_SMTP_PASSWORD=app-password
export NETWATCH_EMAIL_FROM=tvoj@gmail.com
export NETWATCH_EMAIL_TO=alarm@tvoja-domena.com
```

Na Windowsu (PowerShell) koristi `$env:NETWATCH_SMTP_HOST="..."` umjesto `export`.

Gasenje maila iako je okolina postavljena: **`python main.py --no-email`**.

### API (opcija)

```bash
uvicorn api:app --host 127.0.0.1 --port 8765
```

Na headless serveru sami podesi `--server.address` / firewall za Streamlit i API.

---

## Konfiguracija (`config.py`)

### `TARGETS`

Lista rječnika:

- **`name`** — kratko ime (npr. `router`, `dns_google`).
- **`ip`** — **IP adresa ili FQDN** (npr. `192.168.1.1`, `google.com`). Za DNS dijagnostiku FQDN forsira DNS lookup prije ICMP-a.
- Opcionalno **`"enabled": false`** — cilj ostaje u listi, ali se ne pinga.

Primjer: cilj `dns` (1.1.1.1), `dns_google` (`google.com`), itd.

### `POLL_INTERVAL`

Interval u **sekundama** između krugova pingova (zadano 2).

### Okolina (override)

| Varijabla | Značenje |
|-----------|----------|
| `NETWATCH_INTERVAL` | Interval ping krugova (s) |
| `NETWATCH_DB` | Putanja do `.db` datoteke |
| `NETWATCH_DATA_DIR` | Postojeći direktorij — u njega ide `netwatch.db` |
| `NETWATCH_LOG` | Putanja do rotirajućeg `netwatch.log` |
| `NETWATCH_NO_OPTIONAL_DNS` | `1` / `true` / `yes` — gasi cilj imena **`dns`** (1.1.1.1) |
| `NETWATCH_SMTP_HOST` | SMTP poslužitelj; ako je prazno, email je isključen |
| `NETWATCH_SMTP_PORT` | Zadano `587` (STARTTLS); s `NETWATCH_SMTP_SSL=1` često `465` |
| `NETWATCH_SMTP_USER` / `NETWATCH_SMTP_PASSWORD` | Prijava na SMTP |
| `NETWATCH_EMAIL_FROM` | Pošiljatelj (ako je prazno, koristi se `NETWATCH_SMTP_USER`) |
| `NETWATCH_EMAIL_TO` | Primatelji, **zarezom** odvojeni |
| `NETWATCH_SMTP_SSL` | `1` / `true` — `SMTP_SSL` (npr. port 465) |
| `NETWATCH_EMAIL_OUTAGE` | `1` (zadano) — mail na početak/kraj ispada |
| `NETWATCH_EMAIL_DIGEST_HOURS` | Broj sati između digest poruka; `0` = bez digesta |

### CLI agenta

```text
python main.py --help
```

- `--interval`, `--db`, `--no-optional-dns`, `--no-email`, `-v` (verbose)

---

## SQLite

| Tablica | Sadržaj |
|---------|---------|
| **ping_samples** | Svaki uzorak: `ts`, `target_name`, `host`, `ok`, `latency_ms`, `detail` |
| **events** | `OUTAGE_START` / `OUTAGE_END`, `timestamp`, opcionalno `duration_seconds` na kraju ispada |

Zadana datoteka: **`netwatch.db`** u istoj mapi kao `main.py` (ili prema `NETWATCH_DB` / `NETWATCH_DATA_DIR`).

---

## Logovi i stabilnost

- **`logging_setup.py`**: rotirajući log (**~10 MB**, nekoliko arhiva), UTF-8; zadano **`netwatch.log`** pokraj baze ili **`NETWATCH_LOG`**.
- Agent: pri greškama u ciklusu **backoff**, petlja **ne puca**; `save_event` i SQLite greške se bilježe i proces nastavlja.
- Nakon izmjene **`config.py`** (novi ciljevi) **restartaj agenta** da se u bazu upisuju novi `target_name` redovi.

---

## Reset baze (čišćenje povijesti)

**Zaustavi agenta** (i po želji dashboard), zatim:

```bash
python reset_db.py --yes
```

Bez `--yes` skripta traži potvrdu. Opcija **`--db putanja/do.db`** koristi drugu bazu. Briše sve iz **`ping_samples`** i **`events`**, zatim **`VACUUM`**.

---

## Ubuntu — produkcija (systemd)

Uobičajeni raspored: **`/opt/netwatch`**, korisnik **`netwatch`**, venv **`/opt/netwatch/venv`**.

### 1. Paketi

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip iputils-ping
```

### 2. Kopiranje koda

```bash
sudo mkdir -p /opt/netwatch
sudo rsync -a --delete ./netwatch/ /opt/netwatch/
# ili: sudo git clone <url> /opt/netwatch
```

### 3. Korisnik i vlasništvo

```bash
sudo useradd --system --home /opt/netwatch --shell /usr/sbin/nologin netwatch || true
sudo chown -R netwatch:netwatch /opt/netwatch
```

### 4. venv i pip

```bash
sudo -u netwatch bash -c 'cd /opt/netwatch && python3 -m venv venv && ./venv/bin/pip install --upgrade pip && ./venv/bin/pip install -r requirements.txt'
```

Za **samo agenta** možeš preskočiti `pip install` (stdlib).

### 5. Opcija: `/etc/default/netwatch`

```bash
sudo tee /etc/default/netwatch >/dev/null <<'EOF'
# NETWATCH_DB=/var/lib/netwatch/netwatch.db
# NETWATCH_LOG=/var/log/netwatch/netwatch.log
EOF
sudo mkdir -p /var/lib/netwatch /var/log/netwatch
sudo chown netwatch:netwatch /var/lib/netwatch /var/log/netwatch
```

Jedinica koristi **`EnvironmentFile=-/etc/default/netwatch`** (minus = datoteka nije obavezna).

### 6. systemd servis

```bash
sudo cp /opt/netwatch/deploy/netwatch.service /etc/systemd/system/netwatch.service
sudo systemctl daemon-reload
sudo systemctl enable netwatch.service
sudo systemctl start netwatch.service
journalctl -u netwatch.service -f
```

### 7. Zasebni API servis (opcija)

Druga jedinica, npr. `ExecStart=/opt/netwatch/venv/bin/uvicorn api:app --host 127.0.0.1 --port 8765`, `WorkingDirectory=/opt/netwatch`, `User=netwatch`.

### 8. Dashboard na serveru

```bash
sudo -u netwatch bash -c 'cd /opt/netwatch && ./venv/bin/streamlit run dashboard.py --server.address 0.0.0.0 --server.port 8501'
```

Za trajno pokretanje dodaj ** vlastitu** `systemd` jedinicu ili `screen`/`tmux`.

---

## Rješavanje problema

| Problem | Što provjeriti |
|---------|----------------|
| **venv na Windowsu** (`activate` ne radi) | Koristi `.\venv\Scripts\Activate.ps1` ili `.\venv\Scripts\python.exe` |
| **Greška pri `python -m venv`** (kopiranje u `venv`) | Zatvori procese koji drže `venv`, obriši mapu `venv`, ponovi |
| **Cilj DOWN, „Last sample: —”** | Agent nije radio nakon izmjene `config.py`, ili druga `NETWATCH_DB` |
| **Dashboard bez live podataka** | `pip install -U "streamlit>=1.33"`; agent mora raditi |
| **Stubičasti graf** | Koristi se **matplotlib** (u `requirements.txt`); `pip install matplotlib` |

---

## Struktura datoteka

| Datoteka | Uloga |
|----------|-------|
| `main.py` | Glavna petlja agenta |
| `config.py` | `TARGETS`, `POLL_INTERVAL`, `Settings` |
| `monitor.py` | Ping, retry, `OutageDetector` |
| `storage.py` | SQLite, CRUD, grafovi / API upiti |
| `logging_setup.py` | Datotečni + konzolni logging |
| `api.py` | FastAPI |
| `dashboard.py` | Streamlit |
| `reset_db.py` | Reset povijesti |
| `deploy/netwatch.service` | systemd predložak |
| `requirements.txt` | Python ovisnosti |

---

## Licenca

Koristi i prilagodi prema potrebi vlastitog okruženja.
