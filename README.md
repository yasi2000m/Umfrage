# Streamlit-Umfrage-App

Moderne Umfrageplattform mit öffentlicher Benutzeransicht und passwortgeschütztem Adminbereich.

## Funktionen

- Einfachauswahl, Mehrfachauswahl und freie Textantworten
- Umfragen erstellen, bearbeiten, aktivieren, pausieren und löschen
- Auswertung mit Diagrammen, Tabellen und einer Liste geschriebener Antworten
- responsive Benutzeroberfläche

## Lokal starten

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

Das voreingestellte Admin-Passwort ist `7777`. Für die Veröffentlichung sollte es über Streamlit Secrets geändert werden.

## Dauerhafte Speicherung auf Streamlit Community Cloud

Eine SQLite-Datei im App-Ordner ist auf Streamlit Community Cloud nicht dauerhaft. Nach einer Ruhephase, einem Neustart oder einem neuen Deployment kann das Dateisystem zurückgesetzt werden. Deshalb unterstützt die App jetzt eine externe PostgreSQL-Datenbank.

1. Bei einem PostgreSQL-Anbieter eine Datenbank erstellen, zum Beispiel bei Neon oder Supabase.
2. Die PostgreSQL-Verbindungsadresse kopieren.
3. In Streamlit Community Cloud die App öffnen und unter **Settings → Secrets** Folgendes eintragen:

```toml
ADMIN_PASSWORD = "dein-sicheres-passwort"
DATABASE_URL = "postgresql://BENUTZER:PASSWORT@HOST/DATENBANK?sslmode=require"
```

4. Die App neu starten.

Die benötigten Tabellen werden beim ersten Start automatisch angelegt. Danach bleiben Umfragen und Antworten auch nach App-Neustarts und neuen Deployments erhalten, bis sie im Adminbereich bewusst gelöscht werden. Die Zugangsdaten dürfen nur in den Streamlit-Secrets stehen und gehören niemals in GitHub.

Ohne `DATABASE_URL` verwendet die App weiterhin `data/surveys.db`. Das ist für die lokale Nutzung praktisch und bleibt bei normalen lokalen Neustarts erhalten. Der Adminbereich zeigt an, welcher Speichertyp aktiv ist.

Vor der Umstellung wurde die vorhandene lokale Datenbank zusätzlich unter `data/backups/` gesichert. Dieser Ordner wird nicht zu Git hochgeladen.
