# Veröffentlichung

Interne Anleitung für die Betreiber. Sie erscheint nicht im Store.

## Stand

Die automatischen Tests laufen gegen einen Nachbau, der die veröffentlichte Schnittstellenbeschreibung (Design Search API 1.1.0) und deren Abfragesprache prüft.

Am 29.12.2026 in der EUIPO-Sandbox bestätigt:

- Teilwörter werden gefunden, Groß- und Kleinschreibung spielt keine Rolle.
- Inhabersuche mit Namensteilen, Abruf nach Nummern, Blättern bis Treffer 5.000 und Vorschaubilder funktionieren.
- Die Suche mit deutschen Begriffen findet Treffer. Bei einzelnen Designs fehlt im Suchergebnis der Produktname. Das Tool holt ihn dann aus dem Detaileintrag.
- Alle vier Modi liefen auf Apify durch. Die Überwachung meldete beim zweiten Lauf keine schon bekannten Designs.
- Hauptklassen wie `26` lehnt die Schnittstelle ab. Das Tool fragt deshalb alle Unterklassen ab.
- Einzelne Datensätze liefern dauerhaft Fehler 500 (zum Beispiel `099044001-0003`). Das Tool nutzt dann die Daten aus der Suche.
- In der Sandbox fehlen viele Vorschaubilder (4 von 10 geprüften Designs hatten eins). Das Feld bleibt dann leer. Im Echtbetrieb prüfen.
- Das Anfragelimit liegt bei 35.000, der Zeitraum ist nicht angegeben.

Der Echtbetrieb ist noch nicht getestet.

Der private Actor ist in Apify angelegt und gebaut: Titel, Kurzbeschreibung, Bild, SEO-Texte und eingeschränkte Berechtigungen sind gesetzt.

## Zugangsdaten eintragen

Client ID und Secret gehören nur in die Umgebungsvariablen des Actors: Apify Console, Actor öffnen, **Source**, **Environment variables**.

| Name | Wert | Secret |
| --- | --- | --- |
| `EUIPO_CLIENT_ID` | Client ID aus dem EUIPO-Portal | ja |
| `EUIPO_CLIENT_SECRET` | Client Secret aus dem EUIPO-Portal | ja |
| `EUIPO_ENVIRONMENT` | zuerst `sandbox`, später `production` | nein |
| `EUIPO_SELF_CHECK` | `true` nur für den Sandbox-Test | nein |

Alle Werte sind für die Sandbox eingetragen, der Selbsttest ist ausgeschaltet. Sandbox und Echtbetrieb haben getrennte Zugangsdaten. Änderungen wirken erst nach einem neuen Build.

## Reihenfolge

1. Erledigt: Sandbox-Zugang, Selbsttest (Bericht im Key-Value-Store unter `SELF_CHECK`).
2. Erledigt: alle vier Modi in der Sandbox.
3. Zugang für den Echtbetrieb eintragen, `EUIPO_ENVIRONMENT` auf `production` stellen und wieder jeden Modus testen.
4. Unter **Publishing** das öffentliche Profil und die Zahlungsdaten hinterlegen, danach die Preise einrichten (unten).
5. Nach dem Merge unter **Source** den Branch auf `main` umstellen und neu bauen.
6. Beschreibung gegen das echte Verhalten prüfen und veröffentlichen.

## Preise (Pay per event)

| Ereignis | Preis | Hinweis |
| --- | --- | --- |
| `apify-actor-start` | 0,005 $ | rechnet Apify selbst ab |
| `design-result` | 0,009 $ | Hauptereignis |
| `watch-change` | 0,02 $ | |
| `thumbnail` | 0,002 $ | |

`apify-default-dataset-item` muss entfernt werden, sonst zahlen Kunden jede Zeile doppelt.

## Entwicklung

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/mypy
```
