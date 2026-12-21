# FinSync — Class Presentation Script & Viva Q&A (v2)

Open **http://127.0.0.1:5001** in your browser before starting.

---

## 1. Introduction (Home Page `/`) — *30 sec*
> "Good morning everyone. My Python course project is **FinSync — All Your Finances. One Place.**  
> Students often split payments across Google Pay, PhonePe, Paytm, cards, and bank accounts, making it hard to track total spending, budgets, or shared hostel/trip bills.  
> FinSync unifies personal tracking, smart document imports, ML analytics, savings goals, subscriptions, and split expenses in one Python and Flask web app—without ever collecting UPI PINs, OTPs, or banking passwords."

---

## 2. Dashboard Overview (`/dashboard`) — *45 sec*
> "After logging in with salted Werkzeug password hashing and CSRF protection, we land on the **Financial Overview**.  
> The 6 summary cards sit in a balanced 3×2 grid and calculate everything dynamically in **integer paise** to avoid floating-point rounding errors. Notice internal transfers between your own accounts don't double-count income or expenses.  
> Below our 6 interactive **Chart.js** graphs, dynamic widgets show **Upcoming Subscriptions**, **Savings Goal Progress**, **Predicted Monthly Expenses**, **Unusual Spending Alerts**, **Top Merchants**, and **Pending Split Expenses**."

---

## 3. Smart Import & RapidFuzz Duplicate Review (`/smart-import`) — *45 sec*
> "Because automatic Android SMS reading requires mobile app permissions planned for Year 2, our primary import hub is **Smart Import**.  
> Users can upload **UPI payment screenshots** or **shopping receipts** (processed locally using **OpenCV**, **Pillow**, and **EasyOCR**), **bank statement PDFs** (**pdfplumber**), **CSV files**, or **Excel workbooks** (**openpyxl + Pandas**).  
> Every row runs through **RapidFuzz** duplicate scoring—checking reference number, amount, date, account, and fuzzy merchant similarity—so suspicious duplicates are flagged for review in an editable table without ever auto-deleting legitimate expenses."

---

## 4. Savings, Subscriptions, Splits & Calendar (`/savings`, `/subscriptions`, `/splits`, `/calendar`) — *60 sec*
> "Next, FinSync helps students manage day-to-day finances:
> - **Transaction Calendar** uses **FullCalendar.js** to visualize daily income, expenses, and transfers cleanly.
> - **Savings Goals** tracks target amounts, deadlines, progress bars, and contribution history.
> - **Subscription Tracker** detects recurring payments so users can confirm subscriptions and track monthly/annual costs and renewal reminders.
> - **Split Expenses** supports group creation, equal or unequal splits, and calculates simplified repayments without processing real money."

---

## 5. Predictive Analytics & Local AI Assistant (`/insights` + Bottom-Right Bot) — *45 sec*
> "Under **Smart Insights**, Scikit-learn **Linear Regression** forecasts next month's spending (only when at least 2 months of data exist) and **Isolation Forest** flags unusual transactions (when at least 8 debits exist).  
> Finally, our floating **FinSync AI Assistant** in the bottom-right corner answers questions about spending, categories, budgets, and splits using **only local SQLAlchemy queries**—never sending private financial data to external AI APIs. Thank you!"

---

## Viva Questions & Answers

1. **Why did you postpone live Android SMS integration to Year 2?**  
   Web browsers cannot read an Android SMS inbox directly, and Google Play restricts `READ_SMS`. Keeping Year 1 focused on **Smart Import** (screenshots, receipts, PDFs, CSV, Excel) delivers immediate real-world usability while preserving `backend/sms_parser.py` for a Year-2 Android companion.
2. **How does Intelligent Duplicate Detection work without deleting valid transactions?**  
   `backend/duplicate_detector.py` combines reference match, amount, date proximity, account, and RapidFuzz merchant similarity (`fuzz.token_sort_ratio`). Matching amount alone is capped at 30 points so legitimate recurring bills are never flagged as duplicates, and uncertain matches (`55–79%`) are surfaced for manual review.
3. **Which ML models are used in Predictive Analytics?**  
   `MultinomialNB` (optional categorization fallback), `LinearRegression` (monthly expense forecasting with explicit confidence/limitation notes), and `IsolationForest` (unsupervised anomaly detection across amount, day-of-week, hour, and category frequency).
4. **Does the AI Financial Assistant send user data to OpenAI/cloud APIs?**  
   No. `backend/assistant.py` runs 100% locally in Python against the authenticated user's SQLite/PostgreSQL records.
5. **How did you upgrade the database without losing existing user data?**  
   We backed up `instance/finsync.db` first and added new tables non-destructively via `migrations/migrate_v2.py` and `db.create_all()`.
