# Student Feedback Classifier

A complaint and grievance application with a FastAPI/SQLite backend and a React/Vite frontend. It supports student submissions, staff/HOD dashboards, per-grievance status tracking, and LLM-assisted complaint classification.

## Requirements and verified versions

The versions below were read from the project virtual environment and installed toolchain used to run the tests and frontend build on 2026-12-08:

| Tool/package | Verified version |
| --- | --- |
| Python | 3.12.10 |
| Node.js | 26.0.0 |
| npm | 11.12.1 |
| pandas | 3.1.2 |
| openai | 3.66.0 |
| groq | 1.7.0 |
| python-dotenv | 1.2.4 |
| fastapi | 0.165.2 |
| uvicorn | 0.56.0 |
| pydantic | 2.14.4 |
| pytest | 9.2.0 |

`requirements-lock.txt` pins the complete Python environment captured from the verified project virtual environment. `frontend/package-lock.json` pins the frontend dependency tree; use `npm ci` rather than `npm install` to reproduce it. `requirements.txt` remains the looser, minimum-version dependency declaration.

## Setup

Clone the repository, then run these commands from its root. Use Python 3.12.10 and Node.js 26.0.0/npm 11.12.1 to match the verified setup.

### Windows PowerShell

```powershell
git clone https://github.com/lohithadiver123-cloud/student_feedback_classifier.git
Set-Location student_feedback_classifier
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-lock.txt
Set-Location frontend
npm ci
Set-Location ..
```

### macOS/Linux

```sh
git clone https://github.com/lohithadiver123-cloud/student_feedback_classifier.git
cd student_feedback_classifier
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-lock.txt
cd frontend
npm ci
cd ..
```

## Configure and run

The backend and frontend run in separate terminals, both started from the repository root (the frontend commands run from `frontend`).

1. Create a root-level `.env` file and add a key for the LLM provider you intend to use. Supported key names include `GROQ_API_KEY`, `GROK_API_KEY`, `XAI_API_KEY`, and `OPENAI_API_KEY`. Optional model selection uses `LLM_MODEL` or `OPENAI_MODEL`. Do not commit `.env` or share provider keys.
2. In terminal 1, start the API:

   ```sh
   python -m uvicorn api:app --reload --port 8000
   ```

3. In terminal 2, start the web app:

   ```sh
   cd frontend
   npm run dev
   ```

4. Open <http://localhost:5173>. Vite proxies `/api` requests to the backend at `http://127.0.0.1:8000`.
5. To create a staff or HOD account, run `python create_user.py` from the repository root and follow its prompts. Students can register through the app.

LLM-backed classification/submission requires a valid provider key. Keep local databases and real complaint data private; the application creates SQLite data locally and `.gitignore` excludes its usual database and secret files.

## Verify

From the repository root:

```sh
python -m pytest -q
```

From `frontend`:

```sh
npm run build
```

## Batch classification

From the repository root, run the default demo CSV or pass another CSV path:

```sh
python main.py
python main.py demo_faculty_complaints.csv
```

The pipeline uses SQLite for persisted complaint data. `--reset` resets the complaints database before processing; use it only when deleting existing local records is intended.

## Notes for maintainers and coding agents

- `api.py` defines the HTTP API and startup initialization; `db.py` owns SQLite schema, migrations, queries, and status updates.
- `auth.py` handles staff authentication; `student_auth.py` handles student accounts and sessions.
- `classifier.py` and `llm_pass.py` implement classification and LLM provider calls; `data_clean.py` handles input cleanup.
- `frontend/src` contains the React application and dashboards. `frontend/src/api.js` is the frontend API helper.
- `tests/` contains backend access-control and grievance-status tests. Keep test databases isolated; do not use production complaint data in tests.
- Individual complaints/reports are grievances with their own status. A category's status is an aggregate of its grievances, so update a grievance rather than attempting to set a category-wide status.
- Preserve access-control checks in the API when changing UI behavior; frontend visibility is not an authorization boundary.
