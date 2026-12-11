# SafeRoute.AI

SafeRoute.AI compares candidate road routes using travel time and evidence such as road-risk indicators and accident history. The project also includes route simulation and driving-assistance UI components.

Live synthetic demo: https://saferoute.thegreenmoment.life/

The live demo is hosted from a personal PC through a tunnel and may be offline when that PC, the app server, or the tunnel is stopped. It uses synthetic route, risk, accident, and weather data; it is not real-time safety information and does not guarantee a route is safe.

## Run the synthetic demo locally

Requirements: Python 3.10 or newer.

1. Create and activate a virtual environment, then install dependencies.

   Windows PowerShell:

   ```powershell
   py -3 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

   Ubuntu/WSL/macOS:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```

2. Start the synthetic public-demo mode.

   Windows PowerShell:

   ```powershell
   $env:SAFEROUTE_PUBLIC_DEMO = "1"
   $env:SAFEROUTE_DEMO = "1"
   python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
   ```

   Ubuntu/WSL/macOS:

   ```bash
   SAFEROUTE_PUBLIC_DEMO=1 SAFEROUTE_DEMO=1 python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
   ```

   On Windows, with the virtual environment activated, `SafeRoute 공개데모.bat` runs the same local synthetic mode.

3. Open http://127.0.0.1:8001/ . The status endpoint at `/api/status` should report `mode=demo` and `publicDemo=true`.

Public-demo mode ignores `.env`, removes inherited provider/test-login credentials from that process, and does not call the key-based TMAP, public-data, TAAS, or Azure APIs. The synthetic sample CSV files are generated locally when needed and are ignored by Git. Background map tiles may be served by an external tile provider; follow that provider's attribution and usage rules.

## Optional real-data mode

Real-data mode is not required to run the synthetic demo. To use it locally, copy `.env.example` to `.env` and provide your own provider credentials there. Never commit or share `.env`, API keys, passwords, or test credentials. The repository intentionally contains no credentials or raw data files.

The real-data workflow also needs locally downloaded road-accident and milepost CSVs in `data/`:

- [Korea Expressway Corporation — highway accident details](https://www.data.go.kr/data/15145192/fileData.do)
- [Korea Expressway Corporation — road centerline milepost coordinates](https://www.data.go.kr/data/15045608/fileData.do)

The CSVs are not included here. Review each provider's access terms, usage quotas, and current charges before enabling live API calls. The accident and milepost files must be refreshed manually; API-backed values are requested at runtime. `.gitignore` excludes `data/` and `.env` to prevent accidental publication.

## Tests

```bash
python -m pytest -q
```

The application demo itself runs without any `data/` files. Three data-backed tests use optional local metadata that is intentionally not committed: `data/asos_stations.csv` and `data/taas_highway_sections.json`. To run the full suite, generate them locally:

- `python -m scripts.fetch_taas_highways` (no API key required)
- `python -m scripts.fetch_asos_stations` (`KMA_AUTH_KEY` must be set in your private `.env`)

Those generated files remain ignored by Git. Without them, the demo still runs, but these data-dependent tests fail at file loading.

## Third-party assets and license

The project's original source code is licensed under the MIT License in `LICENSE`. The 3D vehicle models in `static/models/` are Kenney Car Kit assets under CC0-1.0; their original notice is retained in `static/models/LICENSE-kenney-car-kit.txt`. The project license does not grant rights to external APIs, map tiles, or datasets.
