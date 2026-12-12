# Changelog

Alle større endringer og oppdateringer for dette prosjektet vil bli dokumentert her.

## [Unreleased]

### Feilrettinger
* Sonos kunne stå uten lyd mens appen viste «Spiller av». Appen sjekker nå at Sonos faktisk henter strømmen, og forklarer brannmur- og nettverksproblemer hvis ikke.
* PC-ens IP-adresse velges ut fra nettverket som når den valgte høyttaleren, ikke ruten til internett. Det løser problemer med VPN, Hyper-V og WSL-nettverkskort.
* Tilgangsnøkkelen ligger nå i URL-stien i stedet for en `?token=`-parameter, slik at Sonos får en vanlig `.wav`-adresse.
* Høye lydnivåer klippes i stedet for å «rulle rundt» og gi smell og knitring.
* Var port 5000 opptatt, krasjet appen. Nå velges en ledig port.
* Avspilling på grupperte høyttalere sendes til gruppekoordinatoren.

### Stabilitet
* Lydopptaket kjører i én tråd som deler lyden med alle tilkoblinger, og starter på nytt automatisk ved feil eller bytte av lydenhet.
* Sonos får stillhet i stedet for brudd når opptaket henger, slik at strømmen ikke faller ut.
* Vakthund som oppdager at Sonos stopper, pauses eller tas over av en annen kilde, og kobler til på nytt ved uventet stopp.
* Vakthunden merker også når Sonos slutter å ta imot lyd uten å si fra (typisk etter et kort Wi-Fi-brudd), og kobler til på nytt etter 5 sekunder. Korte brudd i kontakten med høyttaleren tåles i inntil ett minutt.
* Alle kall til Sonos skjer i bakgrunnen, så vinduet fryser ikke. Volumendringer samles opp i stedet for å sendes ved hvert steg.
* Sonos stoppes når appen lukkes.

### Nytt
* Støtte for Linux (PulseAudio/PipeWire) og macOS (BlackHole).
* Legg til høyttaler via IP, og nettverksskann når UPnP-søket ikke finner noe.
* Husker sist brukte høyttaler, volum og manuelle IP-adresser.
* Loggfil og menyvalgene «Feilsøking» og «Åpne loggmappe».
* Advarsel når appen startes i WSL.
* `DesktopSoundBridge.spec` ligger nå i repoet, og GitHub Actions bygger `.exe`-en.
* Testene kjøres på Windows, Linux og macOS.

### Forbedringer
* Feil ved oppdagelse av loopback-enhet eller lydopptak vises nå i GUI-et, og kontrollene tilbakestilles slik at brukeren kan prøve igjen.
* GitHub Actions kjører automatiske tester på Windows ved push og pull request.
* Avhengigheter og byggverktøy administreres med Poetry og låses i `poetry.lock`.
* Poetry oppretter utviklingsmiljøet lokalt i prosjektets `.venv`-mappe.

## [0.1.0-beta.1] - 2026-10-30

Første testrelease. Funksjonene er ikke validert på alle Windows- og Sonos-oppsett.

### Forbedringer
* Strømmeserveren lytter bare på den valgte lokale nettverksadressen og krever en tilfeldig sesjonstoken.
* Feil ved oppstart og Sonos-kontroll vises i grensesnittet. Feil fra selve lydopptaket ble i denne versjonen bare skrevet til konsollen.
* Sonos-søk skjer i bakgrunnen slik at vinduet forblir responsivt.
* La til automatiske tester for WAV-header og tilgangskontroll på lydstrømmen.