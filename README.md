# Mutje.Hokej.Data

Rozpis a výsledky extraligy z [ceskyhokej.cz](https://zapasy.ceskyhokej.cz) (CSV, windows-1250).

- `seasons/RRRR-RRRR.csv` – jedna sezona = jeden soubor; dohrané sezony se už nemění
- `seasons/index.json` – seznam sezon a která je aktuální
- `last_updated.txt` – čas poslední změny dat
- `export_ceskyhokej_all.csv` – původní umístění sezony 2025/2026, neaktualizuje se; lze smazat, až bude nasazený frontend, který čte `seasons/`

Workflow *Update CSV* stahuje aktuální sezonu. Nová sezona se založí sama (přepíná se 1. srpna).
