# TUYA-RPI

Lokalny panel webowy do sterowania urządzeniami Tuya (gniazdka/wyłączniki Wi‑Fi) bez chmury — na Raspberry Pi, w czystym Pythonie 3 (stdlib, bez pip) i czystym HTML/CSS/JS (bez budowania i bibliotek). Obsługuje protokoły lokalne Tuya **3.3, 3.4 i 3.5** (AES‑128‑ECB oraz AES‑GCM), odkrywanie urządzeń w LAN oraz historię pomiarów z wykresami.

Projekt towarzyszy dokumentowi `../procedura-rpi-cloudcutter.html` (pełna procedura: Plan A — cloudcutter/flash, Plan B — sterowanie lokalne bez flashowania).

## Funkcje

- **Ekrany i moduły:** panel składa się z ekranów (każdy ma własny adres, np. `/kontrola`), a ekran z kafelków modułów: urządzenie Tuya, monitoring Tuya, monitoring IP, zegar, ogrzewanie, status monitoringu, zdjęcie, podgląd kamery. Nowe moduły nie trafiają same na żaden ekran — przypisuje się je w Ustawienia → Ekrany.
- **Sterowanie:** przycisk na kafelku pokazuje stan (WŁĄCZONE / WYŁĄCZONE); podwójne kliknięcie w ciągu 1 s przełącza urządzenie.
- **Pomiary i wykresy:** moc (W), napięcie (V), prąd (A), energia (kWh). „Szczegóły" pokazują wykresy z 1 h / 6 h / 24 h / 7 dni i 24-godzinny wykres włączony/wyłączony. Próbkowanie co 60 s (do zmiany w Ustawieniach), retencja 7 dni.
- **Licznik kWh:** liczony z mocy i zapisywany w `data/energy.json`, więc nie zależy od 7-dniowej historii. Zerowanie: „Szczegóły" → „Wyzeruj licznik kWh".
- **Akcje:** wyzwalane czasem albo stanem modułu. Akcja stanowa uruchamia się w chwili, gdy warunek zaczyna być spełniony; nie uruchamia się przy starcie panelu, po zapisaniu akcji ani wtedy, gdy stan urządzenia jest nieznany (offline).
- **Monitoring:** ping lub TCP oraz kontrola odczytu danych; dostępność i czas odpowiedzi z 24 h. Liczba problemów jest widoczna w nagłówku.
- **Zmiana IP:** gdy urządzenie zmieni adres, panel sam go odnajduje i aktualizuje, a na kafelku pokazuje `⚠` do czasu potwierdzenia kliknięciem.
- **Ogrzewanie:** odczyt `/var/www/html/temp.json` (serwis `5w.py`): temperatura, progi, korekta, wykresy temperatury i grzania, przycisk „Panel ogrzewania" (`/tmp.html` na porcie 80).
- **Swobodny układ kafelków:** przeciąganie za uchwyt `⋮⋮`/nagłówek i zmiana rozmiaru (prawy dolny róg), siatka i odstęp 10 px, bez nakładania. Układ każdego ekranu jest zapisywany w `localStorage` przeglądarki (`tuyaScreenLayout_v1:<id ekranu>`). Przyciski „Widok listy / Widok kafelków" i „Reset układu".
- **Wygląd:** nazwa panelu edytowalna w nagłówku (max 25 znaków), motywy ciemny/jasny/kremowy, kolor akcentu, zegar cyfrowy/analogowy, obrazek tła (max 3 MB, automatyczna kompresja), przezroczystość kart (0–100%).
- **Wyszukiwanie urządzeń:** UDP 6666/6667/7000 (w tym broadcast `REQ_DEVINFO` dla 3.5) + sweep TCP 6668 + ARP. Przy zmianie IP/wersji przycisk „Zaktualizuj" poprawia istniejący wpis, zachowując local key i ustawienia monitoringu.
- **Ochrona konfiguracji:** Device ID, IP, local key, wersję protokołu i DP zapisanego urządzenia można zmienić dopiero po zaznaczeniu „Edytuj wszystkie pola".
- **Import:** `devices.json` z `tinytuya wizard` (wklejenie lub wybór pliku).
- **Obsługiwane modele:** m.in. T34 Smart Plug+ (`productKey keyjnuy4s3kre7m7`): DP1 przekaźnik, DP9 timer, DP20 energia (Wh), DP21 prąd (mA), DP22 moc (W×10), DP23 napięcie (V×10), DP24 test, DP29 błąd, DP38 stan po starcie, DP42/43 harmonogramy. Dla klasycznych gniazdek metering: DP17 energia, DP18 prąd, DP19 moc (W×10), DP20 napięcie (V×10).

## Pliki

```
app.py                     start: pętle w tle (próbkowanie, zapis, monitoring, akcje) i serwer HTTP
tuya_proto.py              protokoły Tuya 3.3/3.4/3.5 (AES‑ECB, AES‑GCM), odkrywanie, mapowanie energii
panel/                     config (ścieżki, zmienne), storage (pliki JSON), history (próbki, licznik kWh),
                           devices (odczyt i sterowanie), monitoring, modules (moduły, ekrany), rules (akcje),
                           http_api (trasy API i pliki statyczne)
web/index.html, app.css    strona i style
web/js/                    common, charts, images, layout (układ), details (okna), screens (kafelki),
                           admin_* (ustawienia), appearance (wygląd), main (start)
tests/                     testy (z symulowanym urządzeniem Tuya)
deploy/tuya-panel.service  unit systemd
```

Testy: `python3 -B -m unittest discover -s tests -t .`

## Instalacja na Raspberry Pi

```bash
sudo mkdir -p /opt/TUYA-RPI/data
sudo cp app.py tuya_proto.py /opt/TUYA-RPI/
sudo cp -r panel web /opt/TUYA-RPI/
sudo useradd --system --no-create-home --shell /usr/sbin/nologin tuya-panel
sudo chown -R tuya-panel:tuya-panel /opt/TUYA-RPI
sudo cp deploy/tuya-panel.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tuya-panel
```

Panel: `http://<IP-RPi>:8090/`. Dane urządzeń: `/opt/TUYA-RPI/data/devices.json`. Historia jest zapisywana append-only do dziennych plików `data/history/<id>-RRRRMMDD.jsonl` (bufor w RAM zrzucany co 15 min lub 8 KB, rotacja dzienna, retencja 7 dni) — minimalizuje zużycie karty SD. Starszy plik `history/<id>.json` jest migrowany automatycznie przy starcie.

Aktualizacja: skopiuj ponownie `app.py`, `tuya_proto.py`, `panel/` i `web/`, popraw właściciela (`chown` jak wyżej) i wykonaj `sudo systemctl restart tuya-panel`. Przy przejściu z 0.6.x licznik kWh jest przeliczany z `energy_offsets.json` i zachowanej historii; energii sprzed retencji (7 dni) nie da się odtworzyć.

### Bezpieczeństwo

Panel **nie ma logowania**: każdy w sieci lokalnej może sterować urządzeniami i odczytać local key. Nie wystawiaj portu 8090 do internetu. API nie wysyła nagłówków CORS i odrzuca (403) żądania wysłane przez przeglądarkę z obcych stron.

### Zmienne środowiskowe

| Zmienna | Domyślnie | Opis |
|---|---|---|
| `TUYA_PANEL_HOST` | `0.0.0.0` | adres nasłuchu |
| `TUYA_PANEL_PORT` | `8090` | port HTTP |
| `TUYA_DATA_DIR` | `<katalog app>/data` | katalog danych (`devices.json`, `modules.json`, `screens.json`, `history/`, `energy.json` i inne) |
| `TUYA_SAMPLE_SECONDS` | `60` | domyślny interwał próbkowania historii (min. 5 s); można zmienić w panelu Ustawienia (`data/settings.json`) |
| `TUYA_FLUSH_SECONDS` | `900` | co ile sekund zrzucać bufor próbek na kartę SD (min. 10 s) |
| `TUYA_FLUSH_BYTES` | `8192` | zrzut bufora po przekroczeniu tylu bajtów |
| `TUYA_HISTORY_DAYS` | `7` | retencja historii w dniach |
| `TUYA_HEATING_FILE` | `/var/www/html/temp.json` | plik z danymi ogrzewania (odczyt przez `/api/heating`) |

### Ustawienia (`data/settings.json`)

| Pole | Domyślnie | Opis |
|---|---|---|
| `sample_seconds` | `60` | interwał próbkowania historii (5–3600 s) |
| `theme` | `dark` | motyw: `dark`, `light`, `cream` |
| `accent` | `#2dd4bf` | kolor przycisków (`#rrggbb`) |
| `title` | `TUYA-RPI` | nazwa w nagłówku (1–25 znaków) |
| `panel_alpha` | `100` | przezroczystość kart i paneli (0–100%) |
| `clock_type` | `digital` | zegar: `digital`, `analog` |
| `background` | `""` | typ MIME zapisanego tła (`image/jpeg`, `image/png`, `image/webp`, `image/gif`) lub pusty |

### Format `devices.json`

```json
[
  {
    "name": "Smart Plug",
    "id": "bf0c04812bf29ab3a2yexm",
    "key": "16-znakowy-local-key",
    "ip": "10.168.34.30",
    "version": "3.5",
    "dp": "1"
  }
]
```

## Wersjonowanie

Wersja aplikacji jest w `panel/__init__.py` (`VERSION`) i jest zwracana przez `GET /api/health` oraz pokazywana w nagłówku panelu (`v0.x.y`).

- Format: `MAJOR.MINOR.PATCH` (SemVer).
- Przy każdym commicie zwiększany jest `PATCH` (np. `0.1.0` → `0.1.1`); `MINOR` przy większej funkcji w ramach `0.x`.
- `MAJOR` (np. `1.0.0`) i pełne wydania tylko po zgodzie właściciela.

## API

| Metoda | Ścieżka | Opis |
|---|---|---|
| GET | `/`, `/<ekran>` | panel WWW |
| GET | `/api/health` | status usługi |
| GET | `/api/devices` | lista zapisanych urządzeń |
| POST | `/api/devices` | dodaj / zaktualizuj urządzenie |
| DELETE | `/api/devices/<id>` | usuń urządzenie |
| POST | `/api/devices/import` | import JSON (`{"text": "..."}`) |
| GET | `/api/settings` | ustawienia (próbkowanie, wygląd) |
| POST | `/api/settings` | zmiana ustawień (`{"sample_seconds": 60}`, `theme`, `accent`, `title`, `panel_alpha`, `clock_type`) |
| GET | `/api/background` | obrazek tła (lub 404) |
| POST | `/api/background` | ustawienie tła (`{"data": "data:image/..."}`, max 3 MB) |
| DELETE | `/api/background` | usunięcie tła |
| GET | `/api/status` | stan wszystkich urządzeń (offline, on, energia, dps) |
| GET | `/api/heating` | dane ogrzewania z `temp.json` (online, temperatura, progi, korekta, tablice 1440 próbek) |
| GET | `/api/discover?seconds=5&sweep=1` | skan sieci (z rozpoznaniem istniejących urządzeń: `configured`, `existing_id`, `existing_ip`, `ip_changed`) |
| POST | `/api/devices/<id>/on` / `off` / `toggle` | sterowanie przekaźnikiem |
| GET | `/api/devices/<id>/history?hours=24` | próbki + podsumowanie godzinowe 24 h + energia |
| POST | `/api/devices/<id>/reset-energy` | reset lokalnego licznika kWh |
| POST | `/api/devices/<id>/ack-ip` | potwierdzenie ostrzeżenia o zmianie IP |
| POST | `/api/devices/<id>/monitor-enabled` | monitoring urządzenia (`{"enabled": true}`) |
| GET | `/api/monitor` | wyniki monitoringu z 24 h |
| GET | `/api/problems` | bieżące problemy |
| GET / POST | `/api/monitors` | monitory IP: lista / zapis (`name`, `ip`, `method`, `port`) |
| POST | `/api/monitors/<id>/enabled` | włącz / wyłącz monitor |
| DELETE | `/api/monitors/<id>` | usuń monitor |
| GET / POST | `/api/modules` | moduły: lista (`?state=0` bez stanu) / zapis (`type`, `name`, `config`) |
| POST | `/api/modules/<id>/enabled` | włącz / wyłącz moduł |
| DELETE | `/api/modules/<id>` | usuń moduł |
| GET / POST | `/api/actions` | akcje: lista / zapis (`name`, `trigger`, `actions`, `delay_seconds`) |
| DELETE | `/api/actions/<id>` | usuń akcję |
| GET / POST | `/api/screens` | ekrany: lista / zapis (`name`, `modules`) |
| DELETE | `/api/screens/<id>` | usuń ekran |
| POST | `/api/photos` | zapis zdjęcia (`{"data": "data:image/..."}`, max 3 MB), zwraca `photo` |
| GET | `/api/photos/<nazwa>` | zdjęcie |

## Plan B — sterowanie lokalne BEZ flashowania (tinytuya)

Dla firmware załatanego (np. LEDLUX 4352, BK7231N) exploit cloudcuttera nie działa. Plan B zostawia oryginalny firmware Tuya, ale steruje gniazdkiem całkowicie lokalnie (TCP 6668, szyfrowane AES) — chmura służy tylko raz do pobrania `local key`. Pełny opis w `../procedura-rpi-cloudcutter.html` (sekcja „Plan B”).

### B.1. Jednorazowo sparuj gniazdko z Smart Life (konto „na śmieci”)

1. Zainstaluj Smart Life, zarejestruj na osobny e‑mail; region **Poland/Europa** (zapamiętaj — projekt na iot.tuya.com musi być w tym samym Data Center, Central Europe).
2. Tryb parowania: włącz do prądu, przytrzymaj przycisk ~5 s (albo 6× off/on) → dioda szybko miga (EZ/AP).
3. Dodaj urządzenie w apce, podaj SSID 2,4 GHz + hasło, poczekaj ~30 s.
4. Zapisz **Device ID** (apka → urządzenie → ołówek → Device Information → Device ID; zwykle 22 znaki = „Virtual ID”) oraz wersję firmware (Device Update → Main Module).
5. Zapisz **IP** z routera (MAC zaczyna się zwykle `E4:AE:E4…`); ustaw rezerwację DHCP.

### B.2. Projekt na iot.tuya.com + połączenie konta apki

1. Zaloguj się na `https://iot.tuya.com` (Account Type → „Skip this step…” / Developer).
2. Cloud → Development / Project Management → **Create Cloud Project** (nazwa dowolna).
3. Industry/Development Method: **Smart Home** (lub Custom/Standard/Develop by yourself; nie SaaS/OEM/Service Provider/Manufacturer).
4. Data Center: **Central Europe**.
5. Kreator konfiguracji możesz pominąć; otwórz projekt → **Overview**.
6. Skopiuj **Access ID / Client ID** oraz **Access Secret / Client Secret**.
7. **Service API:** upewnij się, że zasubskrybowane są **IoT Core** i **Authorization** (Go to Authorize → Subscribe; wyłącz blokadę popupów).
8. **Devices → Link Tuya App Account → Add App Account** → Automatic + Read Only Status → zeskanuj QR w Smart Life (Me → ikona QR). Urządzenie pojawi się w Devices.
9. Brak urządzenia po QR → zwykle złe **Data Center** (zmień centrum / utwórz nowy projekt).
10. **IoT Core to trial (~1 miesiąc).** Po wygaśnięciu lokalne sterowanie (tinytuya, TCP 6668) i Smart Life działają dalej; trial dotyczy tylko API deweloperskiego (wizard nie pobierze kluczy dla nowych/ponownie sparowanych urządzeń). Odnowienie: Cloud → Project Management → Upgrade IoT Core Plan → Trial edition → Buy Now / Extend trial period.

### B.3. tinytuya wizard — pobierz Device ID + local key + IP

Na komputerze w tej samej sieci co gniazdko:

```bash
python3 -m pip install tinytuya
python3 -m tinytuya wizard
```

| Wizard pyta o… | Co wpisać | Skąd wziąć |
|---|---|---|
| API Key (Access ID / Client ID) | string z projektu | iot.tuya.com → Cloud → Project Management → projekt → Overview |
| API Secret (Access Secret / Client Secret) | string z projektu | to samo miejsce (ikona oka) |
| Region | `eu` dla Central Europe (`eu-w`, `us`, `us-e`, `cn`, `in`, `sg` dla innych) | Data Center wybrane w B.2 |
| Device ID (próbka) | Device ID gniazdka lub `scan` | Devices w projekcie albo `python3 -m tinytuya scan` |
| Poll all devices? | `yes` | — |

Powstają: `tinytuya.json` (zapamiętane API Key/Secret/Region), `devices.json` (`id`, `key` = local key, `ip`, `version` 3.3/3.4/3.5), `tuya-raw.json`, `snapshot.json`.

- Brak IP → wpisz ręcznie z routera i sprawdź `version`.
- Błąd `permission deny` / brak urządzeń → nie zasubskrybowane IoT Core/Authorization albo złe Data Center.

### B.4. Sterowanie lokalne (TCP 6668, AES)

```python
import tinytuya

d = tinytuya.OutletDevice(dev_id='DEVICE_ID', address='192.168.1.XX', local_key='LOCAL_KEY', version=3.5)
print(d.status())   # dps: 1 = przekaźnik, 20-23 = energia/prąd/moc/napięcie
d.turn_on(); d.turn_off()
```

**Ten projekt (TUYA-RPI)** robi to samo bez pip na RPi: po instalacji wejdź w **Ustawienia**, wybierz `devices.json` z wizarda (albo wklej dane), a urządzenie od razu pojawi się z przyciskiem stanu i wykresami. Alternatywnie na PC działa prostszy mostek `../serwer-tuya.py` (stdlib + tinytuya, port 8088, endpointy `/state`, `/on`, `/off`, `/toggle`, CORS `*`).

Uwagi o `pip` / PEP 668: na Mint/Ubuntu użyj venv (`python3 -m venv ~/tuya-venv && source ~/tuya-venv/bin/activate`) lub `--break-system-packages`; tinytuya 1.22 wymaga Pythona ≥ 3.10 (dlatego panel na RPi z Py 3.4 ma własną implementację protokołu).

### B.5. Odetnij chmurę (żeby było w pełni lokalnie)

1. **Router:** reguła Block Internet/WAN dla IP gniazdka (LAN zostaje — TCP 6668 działa).
2. **Alternatywnie Pi‑hole/AdGuard/dnsmasq:** blackhole domen `(\.|^)(tuya\.com|tuyacn\.com|tuyaus\.com|tuyaeu\.com|tuyain\.com|smartlife\.com)$`.
3. **Weryfikacja:** Smart Life pokaże offline; TUYA-RPI/tinytuya nadal czyta stan i przełącza.
4. Po blokadzie **nie resetuj gniazdka** (6× off/on = utrata konfiguracji i nowy local key). Apkę można odinstalować.

**Ograniczenia i uwagi:**

- Local key zmienia się po każdym ponownym sparowaniu (reset → znowu apka + wizard); firmware zostaje Tuya (chmura tylko zablokowana); nie aktualizuj firmware w apce.
- **Zanik zasilania:** konfiguracja przeżywa (WiFi i klucze w flash); po powrocie prądu lokalne TCP 6668 działa dalej. Przed odinstalowaniem apki ustaw **stan po powrocie zasilania** (DP38: `memory`/on/off) i rezerwację DHCP. Harmonogramy z apki (DP42/43) są w chmurze — po blokadzie nie zadziałają.
- **Zmiana sieci WiFi:** gniazdko pamięta jedno SSID → przeparuj (reset 6× off/on → Smart Life → zmiana sieci), **local key się zmienia** → ponowny wizard i aktualizacja `devices.json`, potem ponownie zablokuj chmurę.
- Jeśli cloudcutter (Plan A) zadziałał: Device ID i local key są w `configured-devices/`, pomijasz B.1–B.3 i przechodzisz od razu do B.4.
