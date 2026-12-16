# Gruppeneinteilung (CP-SAT)

Start:
```bash
pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000
```
Dann http://localhost:8000 öffnen. Beispieldaten: `python make_sample.py 150 > sample_data.yaml`.

## Eingabe-YAML
Liste von Personen (oder Objekt mit Schlüssel `personen`):
```yaml
- email: a@example.org      # eindeutig
  name: Anna                # optional
  prio1: PM
  prio2: BC
  prio3: WR
  gleichwertig: true        # prio1 und prio2 gleich bewertet
  partner1: b@example.org   # nur gültig, wenn gegenseitig
  partner2: ~
  kunst: Musik              # genau zwei verschiedene Werte
```
## Modell (Kurzfassung)
- Mögliche Gruppen ("Slots"): je Schwerpunkt bis zu N einzelne, je erlaubtem Paar bis zu N gemischte.
- Grösse 18–22; gemischte Gruppen: je Schwerpunkt ≥ 8 Personen; je Schwerpunkt max. 3 Gruppen (inkl. gemischter); Pflicht-Schwerpunkte: ≥ 1 Gruppe.
- Durchschnittliche Gruppengrösse (Standard 20): Abweichung von Personen/Gruppen zum Ziel wird bestraft (steuert v.a. die Gruppenanzahl).
- Solver: 1–250 Threads, Standard 8.
- Kosten: Prio 1/2/3/keine, Strafe je gemischter Gruppe, Kunst-Minderheit je Gruppe (nur bei Schwerpunkten mit ≥ 2 Gruppen; plus Zusatzstrafe, wenn eine Kunst-Option in einer Gruppe nur 1–2 Personen hat), Belohnung je erfüllter Partnerwahl.
- Partner: nur gegenseitige Wahlen; Netze mit > 3 Personen werden ignoriert; ungültige werden angezeigt.
- Ausgabe: YAML mit Parametern, Statistik, Gruppen/Mitgliedern, Hinweisen.
