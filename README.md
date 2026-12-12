# Desktop Sound Bridge 🎵🖥️

En desktop-app skrevet i Python som fanger opp systemlyden fra PC-en og strømmer den i sanntid til Sonos-høyttalere på det lokale nettverket.

## Funksjoner
* **Sanntidsopptak:** Fanger opp all systemlyd (Spotify, YouTube, nettleser osv.) fra standard avspillingsenhet.
* **Plattformuavhengig:** Windows (WASAPI loopback), Linux (PulseAudio/PipeWire monitor) og macOS (via BlackHole).
* **Automatisk enhetssøk:** Finner Sonos-høyttalere med UPnP, og faller tilbake til et nettverksskann hvis multicast blokkeres. Høyttalere kan også legges til med IP-adresse.
* **Selvreparerende strøm:** Lydopptaket starter på nytt hvis lydenheten forsvinner eller byttes, og Sonos får stillhet i stedet for brudd. Stopper Sonos uventet, kobles den til på nytt automatisk.
* **Tydelige feilmeldinger:** Når Sonos ikke når PC-en (typisk brannmuren), sier appen det, i stedet for å late som den spiller.
* **Husker innstillinger:** Sist brukte høyttaler, volum og manuelt lagte IP-adresser.
* **Loggfil:** Alt som skjer, skrives til en loggfil (Hjelp → Åpne loggmappe).

## Plattformer

| Plattform | Lydkilde | Merknad |
|-----------|----------|---------|
| Windows 10/11 | WASAPI loopback | Fungerer uten ekstra programvare. |
| Linux | PulseAudio/PipeWire monitor | Krever `libpulse` (følger med PipeWire-pulse). Trenger `python3-tk`. |
| macOS | BlackHole | macOS kan ikke ta opp systemlyd direkte. Installer [BlackHole](https://existential.audio/blackhole/) og send lyden dit. |
| WSL | – | Ikke støttet for å *kjøre* appen: WSL har ikke tilgang til Windows-lyden. Bruk WSL til utvikling og kjør appen i Windows. |

---

## Installasjon

Installer Python 3.13 og [Poetry](https://python-poetry.org/). Prosjektet bruker et lokalt virtuelt miljø i `.venv`. Kjør fra prosjektmappen:

```powershell
poetry sync
```

## Kjøre programmet

```powershell
poetry run python sonos_gui.py
```

Velg Sonos-høyttaleren i nedtrekksmenyen og trykk **Start strømming**.

## Utvikle i WSL, kjøre i Windows

Koden kan skrives og testes i WSL. Testene bruker falske lydkort og høyttalere, så de trenger verken Windows-lyd eller skjerm. Selve appen må kjøres i Windows:

* Kjør den fra PowerShell i Windows med `poetry run python sonos_gui.py` (bruk et eget Windows-miljø, ikke `.venv` fra WSL).
* Eller la GitHub Actions bygge `.exe`-en: kjør workflowen **Tests** manuelt («Run workflow»), eller push en tag `v*`. Last ned `DesktopSoundBridge-windows` under *Artifacts*.

## Tester

```bash
poetry run python -m unittest discover -s tests
```

GitHub Actions kjører testene på Windows, Linux og macOS ved push og pull request mot `main`.

## Bygge Windows-programmet

```powershell
poetry run pyinstaller --noconfirm DesktopSoundBridge.spec
```

Den kjørbare filen havner i `dist`.

## Feilsøking: ingen lyd fra Sonos

Appen varsler hvis Sonos ikke henter lyden innen noen sekunder. Det skyldes nesten alltid nettverket:

1. **Brannmuren.** Første gang en ny `.exe` lytter på nettverket, spør Windows om tilgang. Har du trykket «Avbryt», eller er nettverket satt til «Offentlig», blokkeres Sonos. Tillat appen under *Windows Sikkerhet → Brannmur → Tillat en app gjennom brannmuren* for **private** nettverk. Som administrator kan du også kjøre:

   ```powershell
   New-NetFirewallRule -DisplayName "Desktop Sound Bridge" -Direction Inbound -Program "C:\sti\til\DesktopSoundBridge.exe" -Action Allow -Profile Private
   ```
2. **Nettverksprofil.** Sett Wi-Fi/Ethernet til «Privat» i Windows-innstillingene.
3. **Samme nettverk.** PC-en og Sonos må være på samme nettverk. Ikke bruk gjestenett, og slå av VPN.
4. **Finner ikke høyttaleren?** Bruk *Fil → Legg til høyttaler via IP*. IP-adressen står i Sonos-appen under *Innstillinger → System → Om*.

Loggfilen ligger i `%APPDATA%\DesktopSoundBridge` (Windows), `~/.config/DesktopSoundBridge` (Linux) eller `~/Library/Application Support/DesktopSoundBridge` (macOS).

## Prosjektstruktur

* `sonos_gui.py` – grafisk grensesnitt (Tkinter), oppstart og vakthund for avspillingen.
* `audio_capture.py` – opptak av systemlyd i én tråd, med automatisk gjenoppretting.
* `stream_server.py` – HTTP-server som leverer lyden som en WAV-strøm til Sonos.
* `sonos_control.py` – søk etter og styring av Sonos-høyttalere.
* `app_support.py` – loggfil, innstillinger og filstier.
* `DesktopSoundBridge.spec` – PyInstaller-oppsett for Windows-bygget.
* `sonos_stream.py`, `sonos_kontroll.py` – tidlige prototyper, brukes ikke av appen.
