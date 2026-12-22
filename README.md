<<<<<<< HEAD
# FinSync – Smart Unified UPI and Bank Transaction Tracker (v2)

**Tagline:** *All Your Finances. One Place.*  
**Course Project:** First-Year Information Technology Engineering — Python Programming

---

## 1. Abstract

**FinSync** is a modular, privacy-first web application built with Python and Flask that unifies personal transaction tracking across UPI platforms (Google Pay, PhonePe, Paytm, BHIM UPI), bank transfers, debit/credit cards, and cash in one analytical dashboard. Unlike payment processing apps, FinSync never requests bank passwords, UPI PINs, OTPs, or full account numbers.

The upgraded platform includes **Smart Import** (EasyOCR + OpenCV screenshot/receipt scanning, `pdfplumber` bank PDF parsing, Pandas/openpyxl Excel & CSV import), **RapidFuzz Intelligent Duplicate Detection**, a **Local AI Financial Assistant**, **Predictive Analytics** (`LinearRegression` forecasting + `IsolationForest` anomaly detection), **Savings Goals**, **Subscription Tracker**, **Split Expenses**, and an interactive **FullCalendar.js Transaction Calendar**.

*(Note: Automatic Android SMS integration has been postponed to the second year of engineering; reusable SMS parsing logic in `backend/sms_parser.py` is preserved for future development.)*

---

## 2. Technology Stack & Libraries

| Layer | Technologies |
| :--- | :--- |
| Primary Language | Python 3 |
| Web Framework | Flask 3, Jinja2 |
| Database & ORM | Flask-SQLAlchemy (SQLite local `instance/finsync.db`, PostgreSQL production path) |
| Authentication & Security | Flask-Login, Flask-WTF (CSRF), Werkzeug password hashing, login rate limiting |
| Smart Import & OCR | EasyOCR, OpenCV (`opencv-python-headless`), Pillow, `pdfplumber`, `openpyxl`, Pandas |
| Duplicate Detection | RapidFuzz (`fuzz.token_sort_ratio`), SHA-256 deduplication keys |
| Analytics & ML | Pandas, NumPy, Scikit-learn (`MultinomialNB`, `LinearRegression`, `IsolationForest`) |
| Frontend & Charts | HTML5, CSS3, JavaScript, Chart.js, FullCalendar.js, Lucide Icons |
| Reporting & Testing | ReportLab (PDF), `csv`, Pytest |

---

## 3. System Architecture & Modules

- `app.py`, `config.py`, `database.py`, `migrations/migrate_v2.py`: App factory, SQLAlchemy models, integer-paise math, non-destructive schema migrations.
- `backend/auth.py`: Registration, login rate limiting, password hashing, profile & dark mode, API tokens, account deletion.
- `backend/accounts.py`: Multi-bank account tracking (masked last-4 digits only).
- `backend/transactions.py`: Transaction CRUD, search/filter/sort, transfer double-count prevention, UPI Tracker (`/upi`).
- `backend/importer.py`: **Smart Import** (`/smart-import`, `/import-csv`) for UPI screenshots, shopping receipts, bank PDFs, CSV, and Excel files.
- `backend/duplicate_detector.py`: Cross-source duplicate confidence scoring (`0–100%`) using reference, amount, date, type, account, and RapidFuzz merchant similarity.
- `backend/categorizer.py`: Keyword-rule + optional `MultinomialNB` expense categorizer across 14 categories.
- `backend/analytics.py`: Pandas analytics across daily, weekly, monthly, yearly, merchant, account, and recurring dimensions.
- `backend/budgets.py`: Monthly overall and category budgets with threshold notifications.
- `backend/savings.py`: **Savings Goals** (`/savings`) with targets, deadlines, progress bars, and contribution history.
- `backend/subscriptions.py`: **Subscription Tracker** (`/subscriptions`) confirming detected recurring bills with renewal reminders and monthly/annual cost totals.
- `backend/splits.py`: **Split Expenses** (`/splits`) with equal/unequal splitting, greedy net settlement suggestions, and manual repayment history.
- `backend/calendar_view.py`: **Transaction Calendar** (`/calendar`, `/calendar/events`) powered by FullCalendar.js.
- `backend/insights.py`: **Predictive Analytics** (`/insights`) combining `LinearRegression` forecasting and `IsolationForest` anomaly detection.
- `backend/assistant.py`: **Local AI Financial Assistant** (`POST /assistant/ask`) answering queries strictly from the user's SQLAlchemy records.
- `backend/reports.py`: Branded PDF & CSV exports across 7 report types.
- `backend/sms_parser.py`: Preserved regex SMS parser for planned Year-2 Android integration.

---

## 4. Key Algorithms Explained

1. **Smart Import OCR Pipeline (`backend/importer.py`)**  
   Uploaded PNG/JPG screenshots and receipts are converted to grayscale with OpenCV, upscaled if narrow (`< 1000px`), contrast-enhanced via CLAHE, read with EasyOCR, parsed for amount/date/merchant/UTR/payment method, and shown in an editable preview table before saving.
2. **Intelligent Duplicate Scoring (`backend/duplicate_detector.py`)**  
   Evaluates reference match (`+45`), exact amount (`+20`), transaction type (`+10`), date proximity (`+20` same day / `+12` within 2 days), RapidFuzz merchant similarity (`+25` for `>= 88%`, `+15` for `>= 68%`), and bank account (`+10`). A guardrail ensures matching amounts alone never exceed `30%`, preventing false deletion of legitimate recurring payments.
3. **Predictive Analytics (`backend/insights.py`)**  
   - *Linear Regression:* Fits monthly debit totals when `>= 2` distinct months exist and clearly discloses low/moderate confidence and limitations.
   - *Isolation Forest:* Fits `[amount_paise, day_of_week, hour, category_frequency]` when `>= 8` completed debits exist to surface unusual expenses.
4. **Greedy Split Settlement (`backend/splits.py`)**  
   Computes each participant's net balance (`paid - owed + repayments`) and pairs largest debtors with largest creditors to minimize the number of manual repayments needed.

---

## 5. Installation & Running Locally

```bash
cd ~/Downloads/cp
source .venv/bin/activate
python -m pip install -r requirements.txt
python migrations/migrate_v2.py
python app.py
```

Open **http://127.0.0.1:5001** in your browser.  
Run tests anytime with:
```bash
pytest -v
```

---

## 6. Implemented Features vs. Limitations & Future Scope

- **Implemented:** Full transaction CRUD, Smart Import (OCR screenshots/receipts, PDFs, CSV, Excel), RapidFuzz duplicate review, local AI assistant, `LinearRegression` + `IsolationForest` insights, Savings Goals, Subscription Tracker, Split Expenses, Transaction Calendar, Budgets, Analytics, and PDF/CSV Reports.
- **Limitations:** Scanned image-only PDFs without selectable text are not supported via `pdfplumber`; PDF parsing targets standard Indian bank layouts rather than claiming universal compatibility across every custom statement format; ML models require minimum history (`>= 2` months for forecasting, `>= 8` debits for Isolation Forest).
- **Future Scope (Year 2):** Permission-based Android `NotificationListenerService` companion for automatic SMS/UPI sync, OCR table tuning, and cloud deployment with PostgreSQL + HTTPS.

*(See [docs/CLASS_PRESENTATION_SCRIPT.md](docs/CLASS_PRESENTATION_SCRIPT.md) for the updated class demonstration script and viva Q&A.)*
=======
# finsync
>>>>>>> 63920605eb250dbd945e6916a957abc6137a6441


